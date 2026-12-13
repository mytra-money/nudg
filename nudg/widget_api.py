# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import get_datetime, now_datetime

# Per-IP ceilings sized for 120 visitors sharing one connection, with room for
# reconnects and catch-ups. Live updates arrive over the realtime socket, so a visitor makes
# a read only on load, on opening the widget and after a lost connection. Each request still
# validates its widget inbox and, where required, its signed visitor session.
WIDGET_STARTS_PER_MINUTE = 180
WIDGET_READS_PER_MINUTE = 3600
WIDGET_SENDS_PER_MINUTE = 180


def _request_origin() -> str | None:
	req = getattr(frappe.local, "request", None)
	if not req:
		return None
	headers = getattr(req, "headers", None) or {}
	return headers.get("Origin") or headers.get("Referer")


def _is_widget_service_origin(origin: str) -> bool:
	try:
		host = urlsplit(origin)
	except ValueError:
		return False
	request = frappe.local.request
	return host.scheme == request.scheme and host.netloc.lower() == request.host.lower()


def _get_active_widget_inbox(website_token: str):
	token = (website_token or "").strip()
	if not token:
		frappe.throw(_("Missing website token."), frappe.PermissionError)

	from nudg.security import cache_get, cache_set

	cache_key = f"nudg:widget:token:{token}"
	name = cache_get(cache_key)
	if not name:
		name = frappe.db.get_value(
			"Nudg Inbox",
			{"website_token": token, "status": "Active"},
			"name",
		)
		if name:
			cache_set(cache_key, name, 120)
	if not name:
		frappe.throw(_("Invalid or inactive widget token."), frappe.PermissionError)
	inbox = frappe.get_cached_doc("Nudg Inbox", name)
	if getattr(inbox, "status", None) != "Active":
		frappe.throw(_("Invalid or inactive widget token."), frappe.PermissionError)
	origin = _request_origin()
	if origin and not _is_widget_service_origin(origin) and not inbox.allows_origin(origin):
		frappe.throw(_("Origin is not allowed for this widget."), frappe.PermissionError)
	return inbox


def _signing_key(inbox) -> bytes:
	secret = ""
	try:
		secret = inbox.get_password("hmac_secret") or ""
	except Exception:
		secret = ""
	if not secret:
		frappe.throw(_("Widget signing credentials are unavailable."), frappe.AuthenticationError)
	return secret.encode("utf-8")


def _sign_session(inbox, source_id: str, *, verified: bool = False) -> str:
	claims = {"i": inbox.name, "s": source_id}
	if verified:
		claims["v"] = True
	payload = json.dumps(claims, separators=(",", ":"), sort_keys=True)
	b64 = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
	sig = hmac.new(_signing_key(inbox), b64.encode("ascii"), hashlib.sha256).hexdigest()
	return f"{b64}.{sig}"


def _verify_session(inbox, session_token: str | None) -> str | None:
	if not session_token or "." not in session_token:
		return None
	b64, sig = session_token.split(".", 1)
	expected = hmac.new(_signing_key(inbox), b64.encode("ascii"), hashlib.sha256).hexdigest()
	if not hmac.compare_digest(sig, expected):
		return None
	try:
		data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
	except Exception:
		return None
	if not isinstance(data, dict) or data.get("i") != inbox.name:
		return None
	source_id = data.get("s")
	if not isinstance(source_id, str) or not source_id:
		return None
	if not source_id.startswith("vis_") and data.get("v") is not True:
		return None
	return source_id


def _sanitize_message(row: dict[str, Any]) -> dict[str, Any]:
	direction = row.get("direction")
	sent_or_received = row.get("sent_or_received") or ("Received" if direction == "Incoming" else "Sent")
	return {
		"name": row.get("name"),
		"content": row.get("body") if "body" in row else (row.get("content") or ""),
		"sent_or_received": sent_or_received,
		"sender_full_name": row.get("sender_name") or row.get("sender_full_name") or "",
		"content_type": row.get("content_type") or row.get("nudg_content_type") or "text",
		"creation": str(row.get("creation") or ""),
	}


def _find_or_create_contact(
	inbox_name: str,
	source_id: str,
	name: str | None = None,
	email: str | None = None,
	phone: str | None = None,
) -> str:
	email = (email or "").strip() or None
	phone = (phone or "").strip() or None
	clean_name = (name or "").strip() or None
	identity = json.dumps([inbox_name, source_id], separators=(",", ":"))
	identifier = f"widget:{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"
	existing = frappe.db.get_value("Contact", {"nudg_identifier": identifier}, "name")

	if existing:
		contact = frappe.get_doc("Contact", existing)
		changed = False
		if clean_name and (not contact.first_name or contact.first_name.startswith("Visitor ")):
			contact.first_name = clean_name
			changed = True
		if email and not any(r.email_id == email for r in (contact.email_ids or [])):
			contact.append("email_ids", {"email_id": email, "is_primary": 0 if contact.email_id else 1})
			changed = True
		if phone and not any(r.phone == phone for r in (contact.phone_nos or [])):
			contact.append("phone_nos", {"phone": phone, "is_primary_mobile_no": 0 if contact.mobile_no else 1})
			changed = True
		if changed:
			contact.save(ignore_permissions=True)
		return contact.name

	first_name = clean_name or email or phone or f"Visitor {source_id.removeprefix('vis_')[:12]}"
	contact = frappe.new_doc("Contact")
	contact.first_name = first_name
	contact.nudg_identifier = identifier
	if email:
		contact.append("email_ids", {"email_id": email, "is_primary": 1})
	if phone:
		contact.append("phone_nos", {"phone": phone, "is_primary_mobile_no": 1})
	contact.insert(ignore_permissions=True)
	return contact.name


def _active_conversation(inbox_name: str, source_id: str):
	name = frappe.db.get_value(
		"Nudg Conversation",
		{"inbox": inbox_name, "source_id": source_id},
		"name",
		order_by="modified desc",
	)
	return frappe.get_doc("Nudg Conversation", name) if name else None


def _inbox_recipients(inbox) -> list[str]:
	"""Desk users who may see this inbox live: its members and its owner, nobody else."""
	recipients = [row.user for row in (inbox.members or []) if row.user]
	if inbox.owner and inbox.owner not in recipients:
		recipients.append(inbox.owner)
	return recipients


def _publish_inbox_update(inbox, conv, msg_dict: dict[str, Any]) -> None:
	recipients = _inbox_recipients(inbox)
	payload = {
		"channel": "web_widget",
		"conversation": conv.name,
		"inbox": inbox.name,
		"status": conv.status,
		"message": _sanitize_message(msg_dict),
	}
	for user in recipients:
		try:
			frappe.publish_realtime("nudg_inbox", payload, user=user, after_commit=True)
		except Exception:
			pass


def _publish_unread_reset(conv) -> None:
	"""Tell the inbox's own users a thread was read. Never a site-wide broadcast."""
	inbox = frappe.get_cached_doc("Nudg Inbox", conv.inbox)
	payload = {"channel": "web_widget", "conversation": conv.name, "unread_count": 0}
	for user in _inbox_recipients(inbox):
		try:
			frappe.publish_realtime("nudg_inbox", payload, user=user, after_commit=True)
		except Exception:
			pass


def _visitor_room(conv) -> str | None:
	"""The realtime room only this conversation's visitor knows how to join.

	It is named after the conversation's secret ``pubsub_token``, which is handed to the visitor
	by the signed-session endpoints and to nobody else.
	"""
	token = getattr(conv, "pubsub_token", None)
	if not token:
		return None
	from frappe.realtime import get_task_progress_room

	return get_task_progress_room(token)


def _publish_to_visitor(conv, payload: dict[str, Any]) -> None:
	"""Push an event to the visitor's open widget(s). Public data only, never private notes."""
	room = _visitor_room(conv)
	if not room:
		return
	try:
		frappe.publish_realtime("nudg_widget", payload, room=room, after_commit=True)
	except Exception:
		pass


def _publish_visitor_message(conv, msg_dict: dict[str, Any]) -> None:
	_publish_to_visitor(conv, {"type": "message", "message": msg_dict})


def _publish_visitor_status(conv, status: str | None = None) -> None:
	_publish_to_visitor(
		conv,
		{
			"type": "status",
			"status": status or conv.status,
			"csat_rating": conv.csat_rating,
		},
	)


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=WIDGET_STARTS_PER_MINUTE, seconds=60)
def init_widget(website_token: str) -> dict[str, Any]:
	inbox = _get_active_widget_inbox(website_token)
	return inbox.to_public_config()


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=WIDGET_STARTS_PER_MINUTE, seconds=60)
def create_or_resume_session(website_token: str, session_token: str | None = None) -> dict[str, Any]:
	inbox = _get_active_widget_inbox(website_token)
	source_id = _verify_session(inbox, session_token)
	if not source_id:
		source_id = f"vis_{secrets.token_urlsafe(16)}"
		session_token = _sign_session(inbox, source_id)
	conv = _active_conversation(inbox.name, source_id)
	return {
		"session_token": session_token,
		"pubsub_token": conv.pubsub_token if conv else None,
		"status": conv.status if conv else None,
	}


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=WIDGET_STARTS_PER_MINUTE, seconds=60)
def set_user(
	website_token: str,
	session_token: str,
	identifier: str,
	identifier_hash: str | None = None,
	name: str | None = None,
	email: str | None = None,
	phone: str | None = None,
) -> dict[str, Any]:
	inbox = _get_active_widget_inbox(website_token)
	source_id = _verify_session(inbox, session_token)
	if not source_id:
		frappe.throw(_("Invalid widget session."), frappe.PermissionError)

	if not identifier or identifier.startswith("vis_"):
		frappe.throw(_("Invalid widget identity."), frappe.PermissionError)

	if identifier_hash:
		expected = hmac.new(
			_signing_key(inbox),
			str(identifier).encode("utf-8"),
			hashlib.sha256,
		).hexdigest()
		if not hmac.compare_digest(str(identifier_hash), expected):
			frappe.throw(_("Invalid HMAC identity signature."), frappe.PermissionError)
	elif frappe.session.user == "Guest" or identifier != frappe.session.user:
		frappe.throw(_("Verify this widget identity before setting it."), frappe.PermissionError)

	conv = _active_conversation(inbox.name, identifier)
	contact_name = conv.contact if conv else _find_or_create_contact(
		inbox_name=inbox.name,
		source_id=identifier,
		name=name,
		email=email,
		phone=phone,
	)
	new_token = _sign_session(inbox, identifier, verified=True)
	if conv and not conv.hmac_verified:
		conv.db_set("hmac_verified", 1)
	return {
		"session_token": new_token,
		"contact": contact_name,
		"hmac_verified": True,
		"pubsub_token": conv.pubsub_token if conv else None,
	}


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=WIDGET_READS_PER_MINUTE, seconds=60)
def get_messages(
	website_token: str,
	session_token: str,
	limit: int = 50,
	after: str | None = None,
) -> dict[str, Any]:
	inbox = _get_active_widget_inbox(website_token)
	source_id = _verify_session(inbox, session_token)
	if not source_id:
		frappe.throw(_("Invalid widget session."), frappe.PermissionError)

	conv = _active_conversation(inbox.name, source_id)
	if not conv:
		identified = not source_id.startswith("vis_")
		return {"messages": [], "status": None, "pubsub_token": None, "identified": identified}

	filters: dict[str, Any] = {"conversation": conv.name, "is_private": 0}
	if after:
		filters["creation"] = [">", after]

	page_size = min(max(int(limit or 50), 1), 200)
	rows = frappe.get_all(
		"Nudg Message",
		filters=filters,
		fields=["name", "body", "direction", "sender_name", "content_type", "creation"],
		# A fresh load wants the latest messages; a catch-up wants everything after its cursor.
		order_by="creation asc" if after else "creation desc",
		limit_page_length=page_size,
	)
	if not after:
		rows.reverse()
	contact_email = frappe.db.get_value("Contact", conv.contact, "email_id")
	return {
		"messages": [_sanitize_message(r) for r in rows],
		"status": conv.status,
		"pubsub_token": conv.pubsub_token,
		"csat_rating": conv.csat_rating,
		"identified": bool(conv.hmac_verified or contact_email or not source_id.startswith("vis_")),
	}


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=WIDGET_SENDS_PER_MINUTE, seconds=60)
def send_message(
	website_token: str,
	session_token: str,
	body: str,
	pre_chat: str | dict | None = None,
) -> dict[str, Any]:
	inbox = _get_active_widget_inbox(website_token)
	source_id = _verify_session(inbox, session_token)
	if not source_id:
		frappe.throw(_("Invalid widget session."), frappe.PermissionError)

	text = (body or "").strip()
	if not text:
		frappe.throw(_("Message cannot be empty."), frappe.ValidationError)

	if isinstance(pre_chat, str):
		try:
			pre_chat = json.loads(pre_chat)
		except Exception:
			pre_chat = {}
	pre_chat = pre_chat if isinstance(pre_chat, dict) else {}

	conv = _active_conversation(inbox.name, source_id)
	now = now_datetime()
	is_new_conv = not conv
	if not conv:
		contact_name = _find_or_create_contact(
			inbox_name=inbox.name,
			source_id=source_id,
			name=pre_chat.get("name"),
			email=pre_chat.get("email"),
			phone=pre_chat.get("phone"),
		)
		conv = frappe.get_doc({
			"doctype": "Nudg Conversation",
			"inbox": inbox.name,
			"contact": contact_name,
			"source_id": source_id,
			"status": "Open",
			"last_incoming_at": now,
			"last_message_at": now,
			"unread_count": 1,
		})
		conv.insert(ignore_permissions=True)

	sender_name = frappe.db.get_value("Contact", conv.contact, "first_name") or "Visitor"
	msg_doc = frappe.get_doc({
		"doctype": "Nudg Message",
		"conversation": conv.name,
		"inbox": inbox.name,
		"direction": "Incoming",
		"content_type": "text",
		"sender_type": "Contact",
		"sender_name": sender_name,
		"delivery_status": "Sent",
		"is_private": 0,
		"body": text,
	})
	msg_doc.insert(ignore_permissions=True)

	conv_updates: dict[str, Any] = {
		"last_message_details": json.dumps({"body": text[:120], "direction": "Incoming", "sender": sender_name}),
	}
	if not is_new_conv:
		conv_updates["last_incoming_at"] = now
		conv_updates["last_message_at"] = now
		conv_updates["unread_count"] = int(conv.unread_count or 0) + 1
		if conv.status in ("Resolved", "Snoozed"):
			conv_updates["status"] = "Open"
			conv.status = "Open"
	frappe.db.set_value("Nudg Conversation", conv.name, conv_updates, update_modified=False)

	msg_dict = _sanitize_message(msg_doc.as_dict())
	_publish_inbox_update(inbox, conv, msg_dict)
	_publish_visitor_message(conv, msg_dict)
	if conv_updates.get("status"):
		_publish_visitor_status(conv)

	return {"message": msg_dict, "pubsub_token": conv.pubsub_token, "status": conv.status}


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=10, seconds=60)
def submit_csat(
	website_token: str,
	session_token: str,
	rating: int,
	feedback: str | None = None,
) -> dict[str, Any]:
	inbox = _get_active_widget_inbox(website_token)
	source_id = _verify_session(inbox, session_token)
	if not source_id:
		frappe.throw(_("Invalid widget session."), frappe.PermissionError)
	conv = _active_conversation(inbox.name, source_id)
	if not conv or conv.status != "Resolved":
		frappe.throw(_("CSAT is only available for resolved conversations."), frappe.ValidationError)
	score = int(rating)
	if score < 1 or score > 5:
		frappe.throw(_("Rating must be between 1 and 5."), frappe.ValidationError)
	conv.db_set({"csat_rating": score, "csat_feedback": (feedback or "").strip()[:1000]})
	_publish_visitor_status(conv)
	return {"ok": True, "csat_rating": score}


@frappe.whitelist(allow_guest=True)
def get_site_auto_embed_token() -> dict[str, str | None]:
	token = frappe.db.get_value(
		"Nudg Inbox",
		{"status": "Active", "auto_embed_on_site": 1},
		"website_token",
	)
	return {"website_token": token}


def run_bot_reply(inbox_name: str, conversation_name: str, message_text: str) -> None:
	"""Acknowledge queued jobs from older widget versions."""


# -----------------------------------------------------------------------------
# Desk Agent APIs (Permission-Checked via frappe.get_list)
# -----------------------------------------------------------------------------


def _require_login() -> None:
	if frappe.session.user == "Guest":
		frappe.throw(_("Log in to access Nudg."), frappe.PermissionError)


@frappe.whitelist()
def list_widget_inboxes() -> list[dict[str, Any]]:
	_require_login()
	if not frappe.db.exists("DocType", "Nudg Inbox"):
		return []
	return frappe.get_list(
		"Nudg Inbox",
		fields=[
			"name",
			"inbox_name",
			"status",
			"website_token",
			"widget_color",
			"welcome_title",
			"welcome_tagline",
			"allowed_domains",
			"pre_chat_enabled",
			"whatsapp_fallback_account",
			"external_site",
			"auto_embed_on_site",
			"modified",
		],
		order_by="modified desc",
	)


@frappe.whitelist()
def list_widget_whatsapp_accounts(inbox: str | None = None) -> list[dict[str, str]]:
	from nudg.security import default_user_company
	from nudg.services.widget_handoff import selectable_accounts

	frappe.only_for(("WhatsApp Manager", "System Manager"))
	if inbox:
		doc = frappe.get_doc("Nudg Inbox", inbox)
		doc.check_permission("write")
		company = doc.get("nudg_company")
	else:
		company = default_user_company()
	return selectable_accounts(company)


@frappe.whitelist(methods=["POST"])
def save_widget_inbox(
	inbox_name: str,
	name: str | None = None,
	widget_color: str = "#16a34a",
	welcome_title: str | None = None,
	welcome_tagline: str | None = None,
	allowed_domains: str | None = None,
	pre_chat_enabled: int = 1,
	whatsapp_fallback_account: str | None = None,
	external_site: str | None = None,
	auto_embed_on_site: int = 0,
	status: str = "Active",
) -> dict[str, Any]:
	from nudg.security import bind_company_on_create

	_require_login()
	if name:
		doc = frappe.get_doc("Nudg Inbox", name)
		doc.check_permission("write")
	else:
		doc = frappe.new_doc("Nudg Inbox")
		bind_company_on_create(doc)
	doc.inbox_name = inbox_name
	doc.widget_color = widget_color
	doc.welcome_title = welcome_title or inbox_name
	doc.welcome_tagline = welcome_tagline
	doc.allowed_domains = allowed_domains
	doc.pre_chat_enabled = int(bool(pre_chat_enabled))
	if whatsapp_fallback_account is not None:
		doc.whatsapp_fallback_account = whatsapp_fallback_account or None
	if external_site is not None:
		if external_site:
			site = frappe.get_doc("Nudg External Site", external_site)
			site.check_permission("write")
			if (site.get("nudg_company") or None) != (doc.get("nudg_company") or None):
				frappe.throw(_("Choose an external site from the same company."), frappe.PermissionError)
		doc.external_site = external_site or None
	doc.auto_embed_on_site = int(bool(auto_embed_on_site))
	doc.status = status
	doc.save()
	return {"name": doc.name, "website_token": doc.website_token, "inbox_name": doc.inbox_name}


@frappe.whitelist()
def get_widget_hmac_secret(inbox: str) -> dict[str, str]:
	_require_login()
	doc = frappe.get_doc("Nudg Inbox", inbox)
	doc.check_permission("write")
	return {"hmac_secret": doc.get_password("hmac_secret") or ""}


@frappe.whitelist()
def list_widget_conversations(
	status: str | None = None, inbox: str | None = None, start: int = 0, limit: int = 50
) -> list[dict[str, Any]]:
	_require_login()
	if not frappe.db.exists("DocType", "Nudg Conversation"):
		return []
	filters: dict[str, Any] = {}
	if status and status != "all":
		filters["status"] = status
	if inbox:
		filters["inbox"] = inbox
	rows = frappe.get_list(
		"Nudg Conversation",
		filters=filters,
		fields=[
			"name",
			"inbox",
			"contact",
			"status",
			"last_message_at",
			"last_message_details",
			"unread_count",
			"csat_rating",
		],
		order_by="last_message_at desc, name desc",
		limit_start=max(0, start),
		limit_page_length=max(1, min(limit, 100)),
	)
	for row in rows:
		c = frappe.db.get_value(
			"Contact",
			row["contact"],
			["full_name", "first_name", "email_id", "mobile_no"],
			as_dict=True,
		) or {}
		row["contact_name"] = c.get("full_name") or c.get("first_name") or c.get("email_id") or c.get("mobile_no") or row["contact"]
		row["contact_email"] = c.get("email_id")
		row["contact_phone"] = c.get("mobile_no")
		row["inbox_name"] = frappe.db.get_value("Nudg Inbox", row["inbox"], "inbox_name")
		details = row.get("last_message_details")
		if isinstance(details, str):
			try:
				details = json.loads(details)
			except Exception:
				details = {}
		if isinstance(details, dict) and details.get("body"):
			row["last_message_preview"] = str(details.get("body") or "")[:120]
			row["last_message_direction"] = details.get("direction") or "Incoming"
		else:
			last_msg = frappe.db.get_value(
				"Nudg Message",
				{"conversation": row["name"], "is_private": 0},
				["body", "direction"],
				order_by="creation desc",
				as_dict=True,
			) or {}
			row["last_message_preview"] = (last_msg.get("body") or "")[:120]
			row["last_message_direction"] = last_msg.get("direction") or "Incoming"
	return rows


@frappe.whitelist()
def get_widget_thread(conversation: str) -> dict[str, Any]:
	_require_login()
	conv = frappe.get_doc("Nudg Conversation", conversation)
	conv.check_permission("read")
	if conv.unread_count:
		conv.db_set("unread_count", 0)
		if not getattr(getattr(frappe.local, "flags", None), "in_test", False):
			frappe.db.commit()
		_publish_unread_reset(conv)
	messages = frappe.get_list(
		"Nudg Message",
		filters={"conversation": conv.name},
		fields=["name", "body", "direction", "sender_name", "content_type", "is_private", "creation"],
		order_by="creation asc",
		limit_page_length=200,
	)
	notes = frappe.get_all(
		"Comment",
		filters={"reference_doctype": "Nudg Conversation", "reference_name": conv.name, "comment_type": "Comment"},
		fields=["name", "content", "comment_by", "creation"],
		order_by="creation asc",
	)
	contact = frappe.db.get_value(
		"Contact",
		conv.contact,
		["first_name", "email_id", "mobile_no", "nudg_identifier"],
		as_dict=True,
	) or {}
	from nudg.services.channel_addons import resolve_site

	try:
		site, actions = resolve_site("Nudg Inbox", conv.inbox)
		if not site:
			actions = tuple(target for target in ("Lead", "Issue")
			                if frappe.db.exists("DocType", target) and frappe.has_permission(target, "create"))
		elif site.status != "Connected":
			actions = ()
	except (frappe.PermissionError, frappe.ValidationError):
		actions = ()

	return {
		"record_actions": list(actions),
		"conversation": {
			"name": conv.name,
			"inbox": conv.inbox,
			"inbox_name": frappe.db.get_value("Nudg Inbox", conv.inbox, "inbox_name"),
			"status": conv.status,
			"csat_rating": conv.csat_rating,
			"csat_feedback": conv.csat_feedback,
			"linked_doctype": conv.linked_doctype,
			"linked_document": conv.linked_document,
		},
		"contact": contact,
		"messages": [_sanitize_message(m) for m in messages],
		"notes": notes,
	}


@frappe.whitelist()
def send_widget_reply(conversation: str, body: str) -> dict[str, Any]:
	_require_login()
	conv = frappe.get_doc("Nudg Conversation", conversation)
	conv.check_permission("write")
	text = (body or "").strip()
	if not text:
		frappe.throw(_("Reply cannot be empty."), frappe.ValidationError)
	inbox = frappe.get_doc("Nudg Inbox", conv.inbox)
	sender_name = frappe.utils.get_fullname(frappe.session.user) or frappe.session.user
	msg_doc = frappe.get_doc({
		"doctype": "Nudg Message",
		"conversation": conv.name,
		"inbox": inbox.name,
		"direction": "Outgoing",
		"content_type": "text",
		"sender_type": "User",
		"sender_name": sender_name,
		"delivery_status": "Sent",
		"is_private": 0,
		"body": text,
	})
	msg_doc.insert(ignore_permissions=True)
	conv.db_set({
		"last_message_at": get_datetime(msg_doc.creation),
		"last_message_details": json.dumps({"body": text[:120], "direction": "Outgoing", "sender": sender_name}),
		"unread_count": 0,
	})

	msg_dict = _sanitize_message(msg_doc.as_dict())
	_publish_inbox_update(inbox, conv, msg_dict)
	_publish_visitor_message(conv, msg_dict)
	return {"message": msg_dict}


@frappe.whitelist()
def update_widget_conversation_status(conversation: str, status: str) -> dict[str, Any]:
	_require_login()
	if status not in ("Open", "Pending", "Snoozed", "Resolved"):
		frappe.throw(_("Invalid status."), frappe.ValidationError)
	conv = frappe.get_doc("Nudg Conversation", conversation)
	conv.check_permission("write")
	conv.db_set("status", status)
	conv.status = status
	_publish_visitor_status(conv, status)
	return {"name": conv.name, "status": status}


@frappe.whitelist(methods=["POST"])
def create_linked_record(
	conversation: str,
	target_doctype: str,
	subject: str | None = None,
) -> dict[str, Any]:
	_require_login()
	if target_doctype not in ("Lead", "Issue"):
		frappe.throw(_("Only Lead or Issue can be created from a conversation."), frappe.ValidationError)

	conv = frappe.get_doc("Nudg Conversation", conversation)
	conv.check_permission("write")
	inbox = frappe.get_doc("Nudg Inbox", conv.inbox)
	contact = frappe.get_doc("Contact", conv.contact)
	last_msg = frappe.db.get_value(
		"Nudg Message",
		{"conversation": conv.name, "is_private": 0},
		"body",
		order_by="creation desc",
	) or ""
	title = (subject or "").strip() or (last_msg[:80] if last_msg else f"Website Chat ({contact.first_name})")

	if target_doctype == "Lead":
		payload = {
			"doctype": "Lead",
			"first_name": contact.first_name or "Website Visitor",
			"lead_name": contact.first_name or contact.email_id or "Website Visitor",
			"email_id": contact.email_id,
			"mobile_no": contact.mobile_no,
			"source": "Website",
		}
	else:
		payload = {
			"doctype": "Issue",
			"subject": title,
			"raised_by": contact.email_id,
			"description": last_msg or title,
		}

	from nudg.services.channel_addons import create_remote_record, resolve_site

	site, actions = resolve_site("Nudg Inbox", inbox.name)
	doc_name = None
	if site:
		if target_doctype not in actions:
			frappe.throw(_("This record type is not enabled for this channel."), frappe.PermissionError)
		doc_name = create_remote_record(site, target_doctype, payload)

	if not doc_name:
		if not frappe.db.exists("DocType", target_doctype):
			frappe.throw(
				_("{0} DocType is not installed locally and no connected External Site is linked to this inbox.").format(
					target_doctype
				),
				frappe.ValidationError,
			)
		local_doc = frappe.get_doc(payload)
		local_doc.insert()
		doc_name = local_doc.name

	conv.db_set({"linked_doctype": target_doctype, "linked_document": doc_name})
	return {"linked_doctype": target_doctype, "linked_document": doc_name}


@frappe.whitelist()
def list_external_sites() -> list[dict[str, Any]]:
	frappe.only_for(("WhatsApp Manager", "System Manager"))
	if not frappe.db.exists("DocType", "Nudg External Site"):
		return []
	from nudg.security import get_user_nudg_inboxes, get_user_wa_accounts

	allowed = {("Nudg Inbox", name) for name in get_user_nudg_inboxes()}
	allowed.update(("WA Account", name) for name in get_user_wa_accounts())
	sites = frappe.get_list(
		"Nudg External Site",
		fields=["name", "site_name", "site_url", "status", "nudg_company"],
		order_by="modified desc",
		limit_page_length=0,
	)
	for row in sites:
		doc = frappe.get_doc("Nudg External Site", row["name"])
		row["has_api_key"] = bool(doc.api_key)
		channels = doc.get("channels") or []
		row["channels"] = [
			{"channel_doctype": link.channel_doctype, "channel_name": link.channel_name,
			 "record_action": link.get("record_action") or "Lead and Issue"}
			for link in channels if (link.channel_doctype, link.channel_name) in allowed
		]
		row["has_hidden_channels"] = len(channels) != len(row["channels"])
	return sites


@frappe.whitelist(methods=["POST"])
def save_external_site(
	site_name: str,
	site_url: str,
	status: str = "Pending",
	api_key: str | None = None,
	api_secret: str | None = None,
	channels: str | list | None = None,
	name: str | None = None,
) -> dict[str, Any]:
	frappe.only_for(("WhatsApp Manager", "System Manager"))
	from nudg.services.channel_addons import verify_site_credentials

	if not frappe.db.has_column("Nudg External Site Channel", "record_action"):
		frappe.throw(_("Update the Nudg site schema before editing external site links."), frappe.ValidationError)

	if name:
		doc = frappe.get_doc("Nudg External Site", name)
		doc.check_permission("write")
		if any(not frappe.has_permission(link.channel_doctype, "write", link.channel_name)
		       for link in doc.get("channels") or []):
			frappe.throw(_("You must be able to manage all linked channels to edit this connection."), frappe.PermissionError)
		if doc.site_url.rstrip("/") != site_url.strip().rstrip("/") and doc.api_secret and not (api_key and api_secret):
			frappe.throw(_("Enter fresh API credentials when changing the site URL."))
	else:
		doc = frappe.new_doc("Nudg External Site")
		doc.site_name = site_name

	verify = doc.is_new() or doc.status != "Connected" or bool(api_key or api_secret)
	doc.site_url = site_url
	doc.status = status
	if api_key is not None:
		doc.api_key = api_key
	if api_secret:
		doc.api_secret = api_secret

	if isinstance(channels, str):
		try:
			channels = json.loads(channels)
		except ValueError:
			frappe.throw(_("Invalid linked channels."), frappe.ValidationError)
	if channels is not None:
		if not isinstance(channels, list) or not channels or any(not isinstance(row, dict) for row in channels):
			frappe.throw(_("Choose at least one channel."), frappe.ValidationError)
		doc.set("channels", [])
		for row in channels:
			doc.append("channels", {
				"channel_doctype": row.get("channel_doctype"),
				"channel_name": row.get("channel_name"),
				"record_action": row.get("record_action") or "Lead and Issue",
			})

	doc.save()
	if verify and doc.status == "Connected":
		verify_site_credentials(doc)
	return {"name": doc.name, "site_name": doc.site_name, "status": doc.status}


@frappe.whitelist(methods=["POST"])
def delete_external_site(name: str) -> dict[str, bool]:
	frappe.only_for(("WhatsApp Manager", "System Manager"))
	doc = frappe.get_doc("Nudg External Site", name)
	doc.check_permission("delete")
	if any(not frappe.has_permission(link.channel_doctype, "write", link.channel_name)
	       for link in doc.get("channels") or []):
		frappe.throw(_("You must be able to manage all linked channels to delete this connection."), frappe.PermissionError)
	doc.delete()
	return {"ok": True}

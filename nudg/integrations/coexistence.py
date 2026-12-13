# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""WhatsApp Business app coexistence.

A number that stays on the Business app is not registered again. After connect,
Meta sends contacts, up to six months of 1:1 history, and later echoes of
messages the business sends from the phone. Those copies are stored as chat
history and do not run the chatbot.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import frappe

HISTORY_DECLINED = 2593109
PLACEHOLDER = "[Media]"
_SMB_PLATFORMS = {"SMB", "SMB_CLOUD_API"}
_STATUS = {
	"sent": "Sent",
	"delivered": "Delivered",
	"read": "Read",
	"played": "Read",
	"pending": "Pending",
	"error": "Failed",
	"failed": "Failed",
}


def on_business_app(is_on_biz_app: Any, platform_type: str | None, signup_event: bool = False) -> bool:
	"""True when this number should stay on the Business app and skip Cloud API registration."""
	if signup_event:
		return True
	if is_on_biz_app in (True, 1, "1", "true", "True"):
		return True
	return str(platform_type or "").upper() in _SMB_PLATFORMS


def parse_history(value: dict) -> dict:
	"""Threads and a later media follow-up from one history webhook."""
	declined = False
	progress = None
	messages: list[dict] = []
	business = _digits(((value or {}).get("metadata") or {}).get("display_phone_number"))
	for block in (value or {}).get("history") or []:
		if not isinstance(block, dict):
			continue
		for error in block.get("errors") or []:
			if isinstance(error, dict) and _code(error.get("code")) == HISTORY_DECLINED:
				declined = True
		meta = block.get("metadata") or {}
		if meta.get("progress") is not None:
			progress = _code(meta.get("progress"))
		for thread in block.get("threads") or []:
			if not isinstance(thread, dict):
				continue
			customer = str(thread.get("id") or "")
			for msg in thread.get("messages") or []:
				if isinstance(msg, dict):
					messages.append(_message_row(msg, customer, follow_up=False))
	for msg in (value or {}).get("messages") or []:
		if isinstance(msg, dict):
			messages.append(_message_row(msg, str(msg.get("from") or ""), follow_up=True))
	return {"declined": declined, "progress": progress, "business": business, "messages": messages}


def parse_echoes(value: dict) -> list[dict]:
	"""Messages the business sent from the phone after onboarding."""
	rows = []
	for msg in (value or {}).get("message_echoes") or []:
		if not isinstance(msg, dict) or not msg.get("id"):
			continue
		rows.append(_message_row(msg, str(msg.get("to") or ""), follow_up=False, outgoing=True))
	return rows


def parse_contacts(value: dict) -> list[dict]:
	rows = []
	for item in (value or {}).get("state_sync") or []:
		if not isinstance(item, dict) or item.get("type") != "contact":
			continue
		contact = item.get("contact") or {}
		phone = str(contact.get("phone_number") or "")
		if not phone:
			continue
		rows.append({
			"action": item.get("action") or "add",
			"phone": phone,
			"name": contact.get("full_name") or contact.get("first_name") or phone,
		})
	return rows


def pace(account: str) -> None:
	"""Coexistence numbers are fixed at 20 messages a second."""
	if not account or not _flag(account, "coexistence"):
		return
	now = time.monotonic()
	key = f"nudg:coexistence:mps:{account}"
	try:
		stamps = [float(item) for item in (frappe.cache().get_value(key) or [])]
	except Exception:
		return
	stamps = [item for item in stamps if now - item < 1]
	if len(stamps) >= 20:
		time.sleep(max(0.0, 1 - (now - stamps[0])))
		now = time.monotonic()
		stamps = [item for item in stamps if now - item < 1]
	stamps.append(now)
	try:
		frappe.cache().set_value(key, stamps, expires_in_sec=2)
	except Exception:
		return


def start_sync(phone_number_id: str, token: str, version: str, account: str) -> list[str]:
	"""Ask Meta for contacts, then history. Each call can be made only once."""
	from nudg.integrations.embedded_signup import EmbeddedSignupError, _graph

	warnings: list[str] = []
	for sync_type in ("smb_app_state_sync", "history"):
		try:
			_graph(
				"POST",
				f"https://graph.facebook.com/{version}/{phone_number_id}/smb_app_data",
				token=token,
				payload={"messaging_product": "whatsapp", "sync_type": sync_type},
			)
		except EmbeddedSignupError as exc:
			warnings.append(str(exc))
	if warnings:
		_set_sync(account, "Error", " ".join(warnings))
	else:
		_set_sync(account, "Syncing", "")
	return warnings


def consume(payload: dict | None) -> None:
	"""Store Business-app webhooks. Unknown fields are left for the message handler."""
	if not isinstance(payload, dict):
		return
	for entry in payload.get("entry") or []:
		if not isinstance(entry, dict):
			continue
		for change in entry.get("changes") or []:
			if isinstance(change, dict):
				_consume_change(str(entry.get("id") or ""), change)


def _consume_change(waba_id: str, change: dict) -> None:
	field = change.get("field")
	value = change.get("value") or {}
	if field == "account_update":
		_disconnect(waba_id, value)
		return
	if field not in ("history", "smb_app_state_sync", "smb_message_echoes"):
		return
	from nudg.integrations.site_store import account_for_phone

	phone_id = ((value.get("metadata") or {}).get("phone_number_id"))
	account = account_for_phone(phone_id)
	if not account:
		return
	if field == "history":
		_take_history(account, value)
	elif field == "smb_app_state_sync":
		_take_contacts(account, value)
	else:
		for row in parse_echoes(value):
			save_message(account, row)


def _take_history(account: str, value: dict) -> None:
	parsed = parse_history(value)
	if parsed["declined"]:
		_set_sync(account, "Declined", "The business did not share WhatsApp Business app history.")
		return
	for row in parsed["messages"]:
		save_message(account, row)
	progress = parsed["progress"]
	if progress is None:
		return
	_set_progress(account, progress)
	if progress >= 100 and _sync_status(account) != "Declined":
		_set_sync(account, "Synced", "")


def _take_contacts(account: str, value: dict) -> None:
	for row in parse_contacts(value):
		if row["action"] == "remove":
			continue
		_ensure_profile(account, row["phone"], row["name"])


def save_message(account: str, row: dict) -> None:
	"""Write one mirrored message on the account's site, or here if that site is down."""
	if not row.get("message_id") or not row.get("customer"):
		return
	from nudg.integrations.site_store import _client_delivery

	if _client_delivery(account) and _save_remote(account, row):
		return
	_save_local(account, row, pending=_client_delivery(account))


def _save_remote(account: str, row: dict) -> bool:
	from nudg.integrations.site_store import RemoteStore

	try:
		return RemoteStore.for_delivery(account).save_mirror(row)
	except Exception:
		frappe.log_error(title="WhatsApp Business app remote copy")
		return False


def _save_local(account: str, row: dict, pending: bool) -> None:
	message_id = str(row["message_id"])
	try:
		existing = frappe.db.get_value(
			"WA Message", {"message_id": message_id, "whatsapp_account": account}, ["name", "message"],
			as_dict=True,
		)
	except Exception:
		existing = None
	if isinstance(existing, dict) and existing.get("name"):
		if _should_fill(existing.get("message"), row.get("content")):
			updates: dict[str, Any] = {"message": row.get("content") or ""}
			for field in ("media_id", "mime_type", "media_url"):
				if row.get(field):
					updates[field] = row[field]
			frappe.db.set_value(
				"WA Message",
				existing["name"],
				updates,
				update_modified=False,
			)
		return
	profile = _ensure_profile(account, row["customer"], row["customer"])
	if not profile:
		return
	doc_data: dict[str, Any] = {
		"doctype": "WA Message",
		"to": profile,
		"from": row["customer"] if row.get("direction") == "Incoming" else "",
		"message": row.get("content") or "",
		"whatsapp_account": account,
		"direction": row.get("direction") or "Incoming",
		"status": row.get("status") or "Sent",
		"message_id": message_id,
		"timestamp": _timestamp(row.get("timestamp")),
	}
	if row.get("is_template"):
		wa_template, rendered = _resolve_template(account, row)
		doc_data["is_template"] = 1
		if wa_template:
			doc_data["whatsapp_template"] = wa_template
		if rendered:
			doc_data["message"] = rendered
		if row.get("template_body_parameters"):
			doc_data["template_body_parameters"] = row["template_body_parameters"]
		if row.get("template_header_parameters"):
			doc_data["template_header_parameters"] = row["template_header_parameters"]
	for field in ("media_id", "mime_type", "media_url", "reaction", "context_message_id"):
		if row.get(field):
			doc_data[field] = row[field]
	doc = frappe.get_doc(doc_data)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_chatbot = True
	doc.flags.nudg_mirrored = True
	doc.flags.nudg_skip_client_sync = True
	if pending and _has_field("WA Message", "client_sync"):
		doc.client_sync = "Pending"
	try:
		doc.insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="WhatsApp Business app message")
		return
	if row.get("direction") == "Outgoing":
		try:
			frappe.db.set_value("WA Message", doc.name, "docstatus", 1, update_modified=False)
		except Exception:
			frappe.log_error(title="WhatsApp Business app message")


def _ensure_profile(account: str, phone: str, name: str) -> str | None:
	from nudg.integrations.site_store import _client_delivery, _display_phone
	from nudg.integrations.whatsapp import adapter

	display = _display_phone(phone)
	if _client_delivery(account):
		try:
			remote = RemoteProfile(account).ensure(display, name)
			if remote:
				adapter.ensure_local_profile(display, account, profile_name=name or None)
				return remote
		except Exception:
			frappe.log_error(title="WhatsApp Business app contact")
	return adapter.ensure_local_profile(display, account, profile_name=name or None)


class RemoteProfile:
	"""Profile create on the client site, used while that site is the store."""

	def __init__(self, account: str):
		self.account = account

	def ensure(self, phone: str, name: str) -> str:
		from nudg.integrations.site_store import RemoteStore

		return RemoteStore.for_delivery(self.account).ensure_profile(phone, name)


def _disconnect(waba_id: str, value: dict) -> None:
	if (value or {}).get("event") != "PARTNER_REMOVED" or not waba_id:
		return
	try:
		rows = frappe.get_all(
			"WA Account",
			filters={"business_id": waba_id},
			fields=["name", "account_name"],
		)
	except Exception:
		return
	phone = _digits((value or {}).get("phone_number"))
	matched = [row for row in rows if phone and phone in _digits(row.get("account_name"))]
	targets = matched or (rows if len(rows) == 1 else [])
	for row in targets:
		_set_sync(row["name"], "Error", "Disconnected in the WhatsApp Business app.")


def _message_row(msg: dict, customer: str, follow_up: bool, outgoing: bool = False) -> dict:
	kind = msg.get("type") or "text"
	if outgoing:
		direction = "Outgoing"
	elif follow_up:
		direction = "Incoming"
	else:
		direction = "Incoming" if _digits(msg.get("from")) == _digits(customer) else "Outgoing"
	status = "Sent"
	context = msg.get("history_context") or {}
	if context.get("status"):
		status = _STATUS.get(str(context.get("status")).lower(), "Sent")
	row: dict[str, Any] = {
		"customer": customer,
		"message_id": msg.get("id"),
		"content": _content(msg),
		"direction": direction,
		"status": status,
		"timestamp": msg.get("timestamp"),
		"placeholder": kind == "media_placeholder",
		"fill_only": follow_up,
		"is_template": 1 if kind == "template" else 0,
	}
	if kind == "template":
		tpl = msg.get("template") or {}
		if isinstance(tpl, dict):
			lang = tpl.get("language")
			header_params, body_params = _extract_template_params(tpl)
			row["template_name"] = str(tpl.get("name") or "")
			row["template_language"] = str(lang.get("code") if isinstance(lang, dict) else (lang or ""))
			if header_params:
				row["template_header_parameters"] = json.dumps(header_params)
			if body_params:
				row["template_body_parameters"] = json.dumps(body_params)
	elif kind in ("image", "audio", "video", "document", "sticker"):
		media = msg.get(kind) or {}
		if isinstance(media, dict):
			if media.get("id"):
				row["media_id"] = str(media["id"])
			if media.get("mime_type"):
				row["mime_type"] = str(media["mime_type"])
			if kind == "document" and media.get("filename"):
				row["media_url"] = str(media["filename"])
	if kind == "reaction":
		reaction = msg.get("reaction") or {}
		if isinstance(reaction, dict):
			if reaction.get("emoji"):
				row["reaction"] = str(reaction["emoji"])
			if reaction.get("message_id"):
				row["context_message_id"] = str(reaction["message_id"])
	elif isinstance(msg.get("context"), dict) and msg["context"].get("id"):
		row["context_message_id"] = str(msg["context"]["id"])
	return row


def _content(msg: dict) -> str:
	kind = msg.get("type") or "text"
	if kind == "media_placeholder":
		return PLACEHOLDER
	if kind == "text":
		return ((msg.get("text") or {}).get("body")) or ""
	if kind == "template":
		return _template_content(msg.get("template") or {})
	if kind == "interactive":
		return _interactive_content(msg.get("interactive") or {})
	if kind == "button":
		btn = msg.get("button") or {}
		return str(btn.get("text") or btn.get("payload") or "[Button]")
	if kind == "reaction":
		return str((msg.get("reaction") or {}).get("emoji") or "[Reaction removed]")
	if kind == "location":
		return _location_content(msg.get("location") or {})
	if kind == "contacts":
		return _contacts_content(msg.get("contacts") or [])
	if kind == "order":
		return _order_content(msg.get("order") or {})
	if kind == "system":
		return str((msg.get("system") or {}).get("body") or "[System]")
	body = msg.get(kind) or {}
	if isinstance(body, dict) and body.get("caption"):
		return str(body.get("caption"))
	if kind in ("image", "audio", "video", "document", "sticker"):
		return f"[{kind}]"
	if isinstance(body, dict):
		for key in ("body", "text", "title", "name"):
			if body.get(key):
				return str(body[key])
	if kind == "unsupported" and isinstance(msg.get("errors"), list) and msg["errors"]:
		err = msg["errors"][0] if isinstance(msg["errors"][0], dict) else {}
		detail = err.get("title") or err.get("message") or ""
		return f"[unsupported] {detail}".strip()
	return f"[{kind}]"


def _extract_template_params(template: dict) -> tuple[list[str], list[str]]:
	header_params: list[str] = []
	body_params: list[str] = []
	for comp in template.get("components") or []:
		if not isinstance(comp, dict):
			continue
		comp_type = str(comp.get("type") or "").lower()
		target = header_params if comp_type == "header" else body_params if comp_type == "body" else None
		if target is None:
			continue
		for param in comp.get("parameters") or []:
			if not isinstance(param, dict):
				continue
			p_type = str(param.get("type") or "").lower()
			if p_type == "text" or (not p_type and "text" in param):
				target.append(str(param.get("text") or ""))
			elif p_type == "currency":
				target.append(str((param.get("currency") or {}).get("fallback_value") or ""))
			elif p_type == "date_time":
				target.append(str((param.get("date_time") or {}).get("fallback_value") or ""))
			elif p_type in ("image", "video", "document"):
				target.append(f"[{p_type}]")
			elif param.get("text") or param.get("payload"):
				target.append(str(param.get("text") or param.get("payload") or ""))
	return header_params, body_params


def _template_content(template: dict) -> str:
	if not isinstance(template, dict):
		return "[Template]"
	for key in ("body", "text"):
		if isinstance(template.get(key), str) and template[key].strip():
			return template[key].strip()
	name = str(template.get("name") or "").strip()
	header_params, body_params = _extract_template_params(template)
	params = [p for p in (*header_params, *body_params) if p]
	if name and params:
		return f"[Template: {name}] {', '.join(params)}"
	if name:
		return f"[Template: {name}]"
	if params:
		return ", ".join(params)
	return "[Template]"


def _interactive_content(interactive: dict) -> str:
	if not isinstance(interactive, dict):
		return "[Interactive]"
	button_reply = interactive.get("button_reply") or {}
	if isinstance(button_reply, dict) and (button_reply.get("title") or button_reply.get("id")):
		return str(button_reply.get("title") or button_reply.get("id"))
	list_reply = interactive.get("list_reply") or {}
	if isinstance(list_reply, dict) and (
		list_reply.get("title") or list_reply.get("description") or list_reply.get("id")
	):
		return str(list_reply.get("title") or list_reply.get("description") or list_reply.get("id"))
	nfm_reply = interactive.get("nfm_reply") or {}
	if isinstance(nfm_reply, dict) and nfm_reply:
		return str(nfm_reply.get("body") or "[Flow response]")
	parts: list[str] = []
	for section in ("header", "body", "footer"):
		block = interactive.get(section) or {}
		if isinstance(block, dict) and block.get("text"):
			parts.append(str(block["text"]))
	if parts:
		return "\n".join(parts)
	return "[Interactive]"


def _location_content(location: dict) -> str:
	if not isinstance(location, dict):
		return "[Location]"
	name = str(location.get("name") or "").strip()
	address = str(location.get("address") or "").strip()
	label = " - ".join(p for p in (name, address) if p)
	if label:
		return f"[Location] {label}"
	lat, lon = location.get("latitude"), location.get("longitude")
	if lat is not None and lon is not None:
		return f"[Location] {lat}, {lon}"
	return "[Location]"


def _contacts_content(contacts: list) -> str:
	if not isinstance(contacts, list):
		return "[Contact]"
	names: list[str] = []
	for contact in contacts:
		if not isinstance(contact, dict):
			continue
		name_obj = contact.get("name") or {}
		display = ""
		if isinstance(name_obj, dict):
			display = str(
				name_obj.get("formatted_name")
				or " ".join(p for p in (name_obj.get("first_name"), name_obj.get("last_name")) if p)
			).strip()
		if not display:
			phones = contact.get("phones") or []
			if isinstance(phones, list) and phones and isinstance(phones[0], dict):
				display = str(phones[0].get("phone") or "").strip()
		if display:
			names.append(display)
	if names:
		return f"[Contact] {', '.join(names)}"
	return "[Contact]"


def _order_content(order: dict) -> str:
	if not isinstance(order, dict):
		return "[Order]"
	text = str(order.get("text") or "").strip()
	if text:
		return text
	items = order.get("product_items") or []
	if isinstance(items, list) and items:
		return f"[Order: {len(items)} item(s)]"
	return "[Order]"


def _resolve_template(account: str, row: dict) -> tuple[str | None, str]:
	"""Find the matching WA Template and render its body when parameters are available."""
	template_name = str(row.get("template_name") or "").strip()
	fallback = str(row.get("content") or "")
	if not template_name or not frappe.db.exists("DocType", "WA Template"):
		return None, fallback
	lang = str(row.get("template_language") or "").strip()
	candidates: list[dict[str, Any]] = []
	if lang:
		candidates.append({"template_name": template_name, "whatsapp_account": account, "language": lang})
	candidates.append({"template_name": template_name, "whatsapp_account": account})
	candidates.append({"template_label": template_name, "whatsapp_account": account})
	template_doc = None
	for filters in candidates:
		try:
			found = frappe.db.get_value("WA Template", filters, ["name", "message"], as_dict=True)
			if isinstance(found, dict) and found.get("name"):
				template_doc = found
				break
		except Exception:
			return None, fallback
	if not template_doc:
		return None, fallback
	body_text = str(template_doc.get("message") or "")
	raw_params = row.get("template_body_parameters")
	if body_text and raw_params:
		try:
			params = json.loads(raw_params) if isinstance(raw_params, str) else raw_params
			if isinstance(params, list):
				body_text = re.sub(
					r"\{\{(\d+)\}\}",
					lambda m: str(params[int(m.group(1)) - 1])
					if 0 < int(m.group(1)) <= len(params)
					else m.group(0),
					body_text,
				)
		except Exception:
			pass
	return str(template_doc["name"]), body_text or fallback


def _should_fill(current: str | None, new: str | None) -> bool:
	if not new or new == PLACEHOLDER:
		return False
	return not current or current == PLACEHOLDER


def _set_sync(account: str, status: str, error: str) -> None:
	if not account or not _has_field("WA Account", "coexistence_sync"):
		return
	values = {"coexistence_sync": status}
	if _has_field("WA Account", "coexistence_error"):
		values["coexistence_error"] = (error or "")[:1000]
	try:
		frappe.db.set_value("WA Account", account, values, update_modified=False)
	except Exception:
		frappe.log_error(title="WhatsApp Business app sync")


def _set_progress(account: str, progress: int) -> None:
	if not _has_field("WA Account", "coexistence_progress"):
		return
	try:
		frappe.db.set_value("WA Account", account, "coexistence_progress", int(progress), update_modified=False)
	except Exception:
		frappe.log_error(title="WhatsApp Business app sync")


def _sync_status(account: str) -> str:
	if not _has_field("WA Account", "coexistence_sync"):
		return ""
	try:
		return str(frappe.db.get_value("WA Account", account, "coexistence_sync") or "")
	except Exception:
		return ""


def _flag(account: str, field: str) -> bool:
	if not _has_field("WA Account", field):
		return False
	try:
		return bool(frappe.db.get_value("WA Account", account, field))
	except Exception:
		return False


def _has_field(doctype: str, field: str) -> bool:
	try:
		return bool(frappe.get_meta(doctype).has_field(field))
	except Exception:
		return False


def _timestamp(raw) -> str | None:
	from nudg.integrations.site_store import _timestamp as site_timestamp

	if not raw:
		return None
	return site_timestamp(raw)


@frappe.whitelist(methods=["POST"])
def save_on_client(doc: dict | str) -> str:
	"""Store a mirrored message on this site without running the chatbot."""
	from nudg.integrations.site_store import check_client_message_scope
	from nudg.integrations.whatsapp.adapter import lock_message_profile, validate_message_reference

	if isinstance(doc, str):
		import json

		doc = json.loads(doc)
	if not isinstance(doc, dict) or doc.get("doctype") != "WA Message" or not doc.get("message_id"):
		frappe.throw("A WhatsApp message is required.")
	fields = (
		"to", "whatsapp_account", "message_id", "message", "direction", "status", "timestamp",
		"is_template", "template_body_parameters", "template_header_parameters", "media_id", "mime_type",
		"media_url", "reaction", "context_message_id",
	)
	message = frappe.new_doc("WA Message")
	message.update({field: doc[field] for field in fields if field in doc})
	check_client_message_scope(message, "create")
	lock_message_profile(message.to)
	existing = frappe.db.get_value(
		"WA Message", {"whatsapp_account": message.whatsapp_account, "message_id": message.message_id}, "name",
		for_update=True,
	)
	if existing:
		return str(existing)
	if doc.get("attach"):
		file = frappe.get_doc("File", doc["attach"])
		file.check_permission("read")
		if file.attached_to_doctype != "WA Profile" or file.attached_to_name != message.to or not file.is_private:
			frappe.throw("The attachment must be a private file on this WhatsApp profile.", frappe.PermissionError)
		message.attach = file.name
		message.media_url = file.file_url
	if doc.get("reference_doctype") and doc.get("reference_docname"):
		validate_message_reference(doc["reference_doctype"], doc["reference_docname"])
		message.reference_doctype = doc["reference_doctype"]
		message.reference_docname = doc["reference_docname"]
	message.flags.ignore_chatbot = True
	message.flags.nudg_mirrored = True
	message.flags.nudg_skip_client_sync = True
	message.insert()
	if message.direction == "Outgoing":
		frappe.db.set_value("WA Message", message.name, "docstatus", 1, update_modified=False)
	return message.name


def _digits(value: Any) -> str:
	return "".join(ch for ch in str(value or "") if ch.isdigit())


def _code(value: Any) -> int:
	try:
		return int(value)
	except (TypeError, ValueError):
		return 0

# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Where a WhatsApp account keeps its chats.

A local account uses this site's database. A connected external site keeps the
same inbox and chatbot here, and stores WA Profile and WA Message on that site.
"""

from __future__ import annotations

import datetime
from typing import Any

import frappe
from frappe.utils import now_datetime

from nudg.integrations.erpnext.client import ERPNextClientError
from nudg.integrations.erpnext.service import _client_for_site as _legacy_client_for_site
from nudg.integrations.erpnext.service import _load_site
from nudg.integrations.repository.message_repo import DELIVERY_STATUSES, advances_delivery_status
from nudg.integrations.whatsapp.scoped_api import send_message as send_message
from nudg.integrations.whatsapp.scoped_api import send_template_message as send_template_message
from nudg.services.channel_addons import resolve_site, whatsapp_storage_capability
from nudg.services.channel_addons import _client_for_site as _linked_client_for_site

_MESSAGE_FIELDS = [
	"name",
	"direction",
	"to",
	"from",
	"mime_type",
	"is_template",
	"media_url",
	"whatsapp_template",
	"message_id",
	"context_message_id",
	"reply_to_message",
	"creation",
	"message",
	"status",
	"reference_doctype",
	"reference_docname",
	"reaction",
	"error_code",
	"error_message",
	"whatsapp_account",
]

def stores_remotely(account: str | None) -> bool:
	"""True when this account's chats are stored on its connected site."""
	return connected_site(account) is not None


def connected_site(account: str | None):
	"""The connected site for an account, or None when chats stay on this site."""
	if not isinstance(account, str) or not account:
		return None
	site = _storage_site(account)
	return site if site and site.status == "Connected" else None


def _storage_site(account: str):
	"""Find the tenant-checked destination, including configured sites awaiting retry."""
	site, _ = resolve_site("WA Account", account)
	if site:
		if site.status not in ("Connected", "Error") or not site.site_url:
			return None
		capability = site.get("whatsapp_storage")
		if not capability:
			capability = whatsapp_storage_capability(site)
			if capability and frappe.db.has_column("Nudg External Site", "whatsapp_storage"):
				site.db_set("whatsapp_storage", capability, update_modified=False)
		return site if capability == "Supported" else None
	try:
		if not frappe.db.exists("DocType", "WA Account"):
			return None
		if not frappe.db.has_column("WA Account", "erp_status"):
			return None
		status = frappe.db.get_value("WA Account", account, "erp_status")
		url = frappe.db.get_value("WA Account", account, "erp_site_url")
	except Exception:
		return None
	if status not in ("Connected", "Error") or not isinstance(url, str) or not url.strip():
		return None
	try:
		site = _load_site(account)
	except Exception:
		return None
	if site is None or site.status not in ("Connected", "Error"):
		return None
	return site


def _client_for_site(site):
	if getattr(site, "doctype", None) == "Nudg External Site":
		return _linked_client_for_site(site)
	return _legacy_client_for_site(site)


def account_for_phone(phone_number_id: str | None) -> str | None:
	if not phone_number_id:
		return None
	name = frappe.db.get_value("WA Account", {"phone_id": str(phone_number_id)}, "name")
	return name if isinstance(name, str) and name else None


def ingest(payload: dict) -> None:
	"""Route verified changes and persist delivery updates that need replay."""
	from nudg.integrations.site_sync import queue_delivery_update
	from nudg.integrations.whatsapp.adapter import apply_local_delivery_status, apply_local_webhook

	for entry in payload.get("entry") or []:
		if not isinstance(entry, dict):
			continue
		for change in entry.get("changes") or []:
			if not isinstance(change, dict):
				continue
			field = change.get("field")
			value = change.get("value") or {}
			waba_id = str(entry.get("id") or "")
			if field != "messages":
				apply_local_webhook(field, value, waba_id)
				continue
			account = account_for_phone((value.get("metadata") or {}).get("phone_number_id"))
			if not account:
				apply_local_webhook(field, value, waba_id)
				continue
			remote = _client_delivery(account)
			messages = {key: item for key, item in value.items() if key != "statuses"}
			if value.get("messages") and not (remote and _deliver_remote(account, messages)):
				apply_local_webhook(field, messages, waba_id)
				if remote:
					_remember_messages(account, messages)
			for status in value.get("statuses") or []:
				if isinstance(status, dict) and (remote or not apply_local_delivery_status(account, status)):
					queue_delivery_update(account, status)


def _notify_outgoing(profile: str | None, account: str, message: str, name: str) -> None:
	if not profile or not name:
		return
	try:
		from nudg.api import publish_inbox_change

		publish_inbox_change(
			profile,
			bump=True,
			message=_present(
				{
					"name": name,
					"direction": "Outgoing",
					"message": message,
					"status": "Sent",
					"creation": _now(),
				},
				profile,
				account,
			),
		)
	except Exception:
		frappe.log_error(title="Remote inbox notify")


def send_text(phone: str, account: str, message: str) -> str | None:
	"""Send from this site's WhatsApp token and store the row on the connected site."""
	from nudg.integrations.whatsapp import adapter

	store = RemoteStore.for_account(account)
	profile = store.ensure_profile(phone, phone)
	message_id = adapter.deliver_text(account, phone, message)
	return store.save_outgoing(profile, message, message_id, phone)


def send_buttons(phone: str, account: str, message: str, rows: list[dict]) -> str | None:
	from nudg.integrations.whatsapp import adapter

	store = RemoteStore.for_account(account)
	profile = store.ensure_profile(phone, phone)
	buttons = [{"id": row["button_id"], "title": row["title"]} for row in rows]
	message_id = adapter.deliver_buttons(account, phone, message, buttons)
	return store.save_outgoing(profile, message, message_id, phone)


def send_template(phone: str, account: str, template: str, parameters: dict | None) -> str | None:
	from nudg.integrations.whatsapp import adapter

	store = RemoteStore.for_account(account)
	profile = store.ensure_profile(phone, phone)
	message_id = adapter.deliver_template(account, phone, template, parameters)
	label = f"Template {template}"
	return store.save_outgoing(profile, label, message_id, phone)


def split_profiles(profile_names: list[str]) -> tuple[list[str], list[dict]]:
	"""Split inbox profiles into local names and connected-site rows."""
	if not profile_names:
		return [], []
	try:
		rows = frappe.get_all(
			"WA Profile",
			filters={"name": ["in", profile_names]},
			fields=["name", "whatsapp_account", "phone_number"],
			limit_page_length=max(len(profile_names), 1),
		)
	except Exception:
		return list(profile_names), []
	if not isinstance(rows, list):
		return list(profile_names), []
	remote: list[dict] = []
	remote_names: set[str] = set()
	for row in rows:
		name = row.get("name") if isinstance(row, dict) else getattr(row, "name", None)
		account = row.get("whatsapp_account") if isinstance(row, dict) else getattr(row, "whatsapp_account", None)
		phone = row.get("phone_number") if isinstance(row, dict) else getattr(row, "phone_number", None)
		if isinstance(name, str) and stores_remotely(account):
			remote.append({"name": name, "whatsapp_account": account, "phone_number": phone})
			remote_names.add(name)
	local = [name for name in profile_names if name not in remote_names]
	return local, remote


def thread_messages(profile: str, before: str | None, limit: int) -> list[dict] | None:
	"""Messages for a connected profile, newest last.

	None means the caller should read WA Message on this site: the account is
	local, or the client site could not be read.
	"""
	account, phone = _profile_account(profile)
	if not account or not stores_remotely(account):
		return None
	try:
		store = RemoteStore.for_account(account)
		rows = store.thread(profile, phone, before, limit)
	except Exception:
		frappe.log_error(title="Remote thread")
		return None
	if _client_unreadable(store):
		return None
	pending_filters = {
		"to": profile, "whatsapp_account": account, "direction": "Outgoing", "client_sync": ["in", ["Pending", "Error"]],
	}
	if before:
		pending_filters["creation"] = ["<", before]
	pending = frappe.get_list(
		"WA Message", filters=pending_filters, fields=_MESSAGE_FIELDS,
		order_by="creation desc, name desc", limit_page_length=limit,
	)
	remote_ids = {row.get("message_id") for row in rows if row.get("message_id")}
	rows.extend(row for row in pending if row.get("message_id") not in remote_ids)
	return sorted(rows, key=lambda row: (str(row.get("creation") or ""), row["name"]), reverse=True)[:limit]


def last_incoming_at(profile: str) -> str | None:
	"""Last incoming time, or '' when the connected thread has none. None when local or unreachable."""
	account, phone = _profile_account(profile)
	if not account or not stores_remotely(account):
		return None
	try:
		store = RemoteStore.for_account(account)
		found = store.last_incoming(phone)
	except Exception:
		frappe.log_error(title="Remote thread window")
		return None
	if _client_unreadable(store):
		return None
	return found or ""


def _client_unreadable(store) -> bool:
	"""True when the client site did not answer this read."""
	return bool(getattr(store, "site_blocked", False) or getattr(store, "last_push_error", None))


def _by_account(remote_profiles: list[dict]) -> dict[str, list[dict]]:
	grouped: dict[str, list[dict]] = {}
	for row in remote_profiles:
		account = row.get("whatsapp_account")
		if isinstance(account, str) and account:
			grouped.setdefault(account, []).append(row)
	return grouped


def previews(remote_profiles: list[dict]) -> tuple[dict[str, tuple[dict, str | None]], list[str]]:
	"""Latest remote message per profile, plus profiles that must be read locally.

	The second list is the local profile names whose client site could not be
	read. Their WA Message rows on this site are the ones to show.
	"""
	found: dict[str, tuple[dict, str | None]] = {}
	local_names: list[str] = []
	for account, rows in _by_account(remote_profiles).items():
		names = [row["name"] for row in rows if row.get("name")]
		try:
			store = RemoteStore.for_account(account)
			mapped = store.preview_map(rows)
			if _client_unreadable(store):
				local_names.extend(names)
				continue
			found.update(mapped)
		except Exception:
			frappe.log_error(title="Remote inbox preview")
			local_names.extend(names)
	return found, local_names


def unread_counts(remote_profiles: list[dict]) -> tuple[dict[str, int], list[str]]:
	"""Unread counts from the client site, plus profiles that must be counted locally."""
	counts: dict[str, int] = {}
	local_names: list[str] = []
	for account, rows in _by_account(remote_profiles).items():
		names = [row["name"] for row in rows if row.get("name")]
		try:
			store = RemoteStore.for_account(account)
			mapped = store.unread_map(rows)
			if _client_unreadable(store):
				local_names.extend(names)
				continue
			counts.update(mapped)
		except Exception:
			frappe.log_error(title="Remote unread count")
			local_names.extend(names)
	return counts, local_names


def history(phone: str, account: str, limit: int) -> list[dict] | None:
	"""Recent messages for the chatbot, oldest first. None when the account is local."""
	if not stores_remotely(account):
		return None
	return RemoteStore.for_account(account).history(phone, limit)


def mark_thread_read(profile: str) -> list[str] | None:
	"""Mark a connected thread read on their site.

	Returns the message ids that were unread, or None when the profile is stored locally.
	"""
	account, phone = _profile_account(profile)
	if not account or not stores_remotely(account):
		return None
	return RemoteStore.for_account(account).mark_read(phone, tell_meta=False, account=account)


def _client_delivery(account: str) -> bool:
	"""True when this account should keep chats on a client site, including while that site is down."""
	return _storage_site(account) is not None


def _deliver_remote(account: str, value: dict) -> bool:
	"""Write to the client site. False means the caller should keep the webhook on Nudg."""
	from nudg.integrations.site_sync import flush_account, recently_unreachable, site_responds

	try:
		site = _storage_site(account)
		if not site or recently_unreachable(account):
			return False
		if site.status == "Error":
			if not site_responds(account):
				return False
			flush_account(account)
		RemoteStore.for_delivery(account).take(value)
		return True
	except Exception:
		frappe.log_error(title="Remote webhook store")
		return False


def _remember_messages(account: str, value: dict) -> None:
	"""Mark locally stored incoming messages for client sync."""
	from nudg.integrations.site_sync import remember_message

	contacts = value.get("contacts") or []
	contact_name = ""
	if contacts and isinstance(contacts[0], dict):
		contact_name = ((contacts[0].get("profile") or {}).get("name")) or ""
	for msg in value.get("messages") or []:
		if not isinstance(msg, dict) or not msg.get("id"):
			continue
		remember_message(
			account,
			str(msg.get("from") or ""),
			contact_name,
			"Incoming",
			str(msg.get("id")),
			pending=True,
		)


def _profile_account(profile: str) -> tuple[str | None, str | None]:
	try:
		row = frappe.db.get_value("WA Profile", profile, ["whatsapp_account", "phone_number"], as_dict=True)
	except Exception:
		return None, None
	if not isinstance(row, dict):
		return None, None
	account = row.get("whatsapp_account")
	phone = row.get("phone_number")
	if not isinstance(account, str):
		return None, None
	return account, phone if isinstance(phone, str) else None


class RemoteStore:
	"""WA Profile and WA Message on one connected site."""

	def __init__(self, account: str, site, client):
		self.account = account
		self.site = site
		self.client = client
		self._remote_account: str | None = None
		self._remote_account_failed = False
		self.last_push_error = None
		self.site_blocked = False

	@classmethod
	def for_account(cls, account: str) -> RemoteStore:
		cache = getattr(frappe.local, "nudg_remote_stores", None)
		if not isinstance(cache, dict):
			cache = {}
			frappe.local.nudg_remote_stores = cache
		cached = cache.get(account)
		if isinstance(cached, cls):
			return cached
		site = connected_site(account)
		if site is None:
			frappe.throw(f"WhatsApp account {account} is not connected to an external site.")
		client = _client_for_site(site)
		if client is None:
			frappe.throw(f"Could not sign in to the site connected on {account}.")
		store = cls(account, site, client)
		cache[account] = store
		return store

	@classmethod
	def for_delivery(cls, account: str) -> RemoteStore:
		"""A store that can push held messages while the site status is still Error."""
		site = _storage_site(account)
		if site is None or not (site.site_url or "").strip() or site.status == "Disabled":
			frappe.throw(f"WhatsApp account {account} is not connected to an external site.")
		client = _client_for_site(site)
		if client is None:
			frappe.throw(f"Could not sign in to the site connected on {account}.")
		return cls(account, site, client)

	def take(self, value: dict) -> None:
		contacts = value.get("contacts") or []
		contact_profile = contacts[0].get("profile") if contacts and isinstance(contacts[0], dict) else {}
		contact_name = (contact_profile or {}).get("name") or ""
		for msg in value.get("messages") or []:
			if isinstance(msg, dict):
				self._incoming(msg, contact_name)

	def ensure_profile(self, phone: str, display_name: str | None = None) -> str:
		"""Return the WA Profile name on the connected site."""
		number = _display_phone(phone)
		remote_account = self.remote_account()
		if not remote_account:
			return ""
		found = self._first(
			"WA Profile",
			["name"],
			{"phone_number": number, "whatsapp_account": remote_account},
		)
		if found and found.get("name"):
			return str(found["name"])
		saved, error = self._attempt(
			lambda: self.client.insert_resource(
				"WA Profile",
				{
					"doctype": "WA Profile",
					"profile_name": display_name or number,
					"phone_number": number,
					"whatsapp_account": remote_account,
					"wa_id": _digits(phone),
					"status": "Active",
				},
			),
			down_on_not_found=True,
		)
		if error or not isinstance(saved, dict):
			found = self._first(
				"WA Profile",
				["name"],
				{"phone_number": number, "whatsapp_account": remote_account},
			)
			if found and found.get("name"):
				return str(found["name"])
			return ""
		return str(saved.get("name") or "")

	def remote_account(self) -> str:
		if self._remote_account:
			return self._remote_account
		if self._remote_account_failed:
			return ""
		phone_id = frappe.db.get_value("WA Account", self.account, "phone_id")
		if not phone_id:
			self._remote_account_failed = True
			return ""
		account_name = frappe.db.get_value("WA Account", self.account, "account_name") or self.account
		found = self._first("WA Account", ["name"], {"phone_id": phone_id})
		if found and found.get("name"):
			self._remote_account = str(found["name"])
			return self._remote_account
		saved, error = self._attempt(
			lambda: self.client.insert_resource(
				"WA Account",
				{
					"doctype": "WA Account",
					"account_name": account_name,
					"app": "whatsapp",
					"status": "Active",
				"phone_id": phone_id,
				},
			),
			down_on_not_found=True,
		)
		if error or not isinstance(saved, dict):
			self._remote_account_failed = True
			return ""
		self._remote_account = str(saved.get("name") or account_name)
		return self._remote_account

	def save_outgoing(self, remote_profile: str, message: str, message_id: str, phone: str | None = None) -> str:
		"""Record a message this site already sent. Their document is not submitted, so they do not send it again."""
		remote_account = self.remote_account()
		if not remote_account:
			self._hold_outgoing(phone or "", message, message_id)
			return message_id
		saved, error = self._attempt(
			lambda: self.client.insert_resource(
				"WA Message",
				{
					"doctype": "WA Message",
					"to": remote_profile,
					"message": message,
					"whatsapp_account": remote_account,
					"direction": "Outgoing",
					"status": "Sent",
					"message_id": message_id,
					"timestamp": _now(),
				},
			),
			down_on_not_found=True,
		)
		if error or not isinstance(saved, dict):
			self._hold_outgoing(phone or "", message, message_id)
			return message_id
		name = str(saved.get("name") or message_id)
		# Mark the row submitted without their before_submit, which would send it to Meta again.
		if saved.get("name"):
			try:
				self.client.call_method(
					"frappe.client.set_value",
					{"doctype": "WA Message", "name": name, "fieldname": "docstatus", "value": 1},
				)
			except ERPNextClientError:
				frappe.log_error(title="Remote outgoing submit flag")
		self._clear_error()
		return name

	def thread(self, local_profile: str, phone: str | None, before: str | None, limit: int) -> list[dict]:
		remote_profile = self._profile_name(phone) if phone else None
		if not remote_profile:
			return []
		filters: list = [["to", "=", remote_profile]]
		if before:
			filters.append(["creation", "<", before])
		rows = self.client.get_resources(
			"WA Message",
			fields=list(_MESSAGE_FIELDS),
			filters=filters,
			limit=limit,
			order_by="creation desc",
		)
		stamped = [_present(row, local_profile, self.account) for row in rows]
		messages = [row for row in stamped if row]
		# The agent's browser has a Nudg session. Use its permitted local copy to display sent files.
		media_ids = [
			row["message_id"] for row in messages
			if row.get("direction") == "Outgoing" and row.get("media_url") and row.get("message_id")
		]
		if media_ids:
			files = frappe.get_list(
				"WA Message",
				filters={"to": local_profile, "whatsapp_account": self.account, "message_id": ["in", media_ids]},
				fields=["message_id", "media_url"],
				limit_page_length=len(media_ids),
			)
			local_urls = {row["message_id"]: row["media_url"] for row in files if row.get("media_url")}
			for row in messages:
				if row.get("message_id") in local_urls and row.get("direction") == "Outgoing":
					row["media_url"] = local_urls[row["message_id"]]
		return messages

	def quoted_message(self, phone: str, name: str) -> dict | None:
		"""Find a quoted row within the connected conversation only."""
		account = self.remote_account()
		profile = self._profile_name(phone) if account and phone else None
		if not profile:
			return None
		return self._first(
			"WA Message",
			["name", "message_id", "status"],
			{"name": name, "to": profile, "whatsapp_account": account},
		)

	def preview_map(self, rows: list[dict]) -> dict[str, tuple[dict, str | None]]:
		"""Latest message per local profile from one read of the connected site."""
		local_by_phone = {
			_display_phone(row.get("phone_number") or ""): row["name"]
			for row in rows
			if row.get("name") and row.get("phone_number")
		}
		if not local_by_phone:
			return {}
		snapshot = self._snapshot()
		remote_to_local = {}
		for profile in snapshot["profiles"]:
			local = local_by_phone.get(_display_phone(profile.get("phone_number") or ""))
			if local and profile.get("name"):
				remote_to_local[str(profile["name"])] = local
		found: dict[str, tuple[dict, str | None]] = {}
		incoming: dict[str, str] = {}
		for message in snapshot["messages"]:
			local = remote_to_local.get(str(message.get("to") or ""))
			if not local or message.get("reaction"):
				continue
			if local not in found:
				presented = _present(message, local, self.account)
				if presented:
					found[local] = (presented, None)
			if local not in incoming and message.get("direction") == "Incoming":
				created = message.get("creation")
				if created:
					incoming[local] = str(created)
		return {name: (preview, incoming.get(name)) for name, (preview, _incoming) in found.items()}

	def unread_map(self, rows: list[dict]) -> dict[str, int]:
		local_by_phone = {
			_display_phone(row.get("phone_number") or ""): row["name"]
			for row in rows
			if row.get("name") and row.get("phone_number")
		}
		if not local_by_phone:
			return {}
		snapshot = self._snapshot()
		remote_to_local = {}
		for profile in snapshot["profiles"]:
			local = local_by_phone.get(_display_phone(profile.get("phone_number") or ""))
			if local and profile.get("name"):
				remote_to_local[str(profile["name"])] = local
		counts = {row["name"]: 0 for row in rows if row.get("name")}
		for message in snapshot["unread"]:
			local = remote_to_local.get(str(message.get("to") or ""))
			if local and not message.get("reaction"):
				counts[local] = counts.get(local, 0) + 1
		return counts

	def _snapshot(self) -> dict:
		"""Profiles, recent messages, and unread rows for this connected account."""
		cached = getattr(self, "_inbox_snapshot", None)
		if isinstance(cached, dict):
			return cached
		remote_account = self.remote_account()
		profiles = self.client.get_resources(
			"WA Profile",
			fields=["name", "phone_number"],
			filters={"whatsapp_account": remote_account},
			limit=200,
		)
		messages = self.client.get_resources(
			"WA Message",
			fields=list(_MESSAGE_FIELDS),
			filters={"whatsapp_account": remote_account},
			limit=200,
			order_by="creation desc",
		)
		unread = self.client.get_resources(
			"WA Message",
			fields=["name", "to", "reaction", "status", "direction"],
			filters={
				"whatsapp_account": remote_account,
				"direction": "Incoming",
				"status": ["not in", ["Read", "Failed"]],
			},
			limit=200,
			order_by="creation desc",
		)
		self._inbox_snapshot = {"profiles": profiles, "messages": messages, "unread": unread}
		return self._inbox_snapshot

	def preview(self, local_profile: str, phone: str | None) -> tuple[dict | None, str | None]:
		preview = None
		incoming = None
		for row in self.thread(local_profile, phone, None, 20):
			if row.get("reaction"):
				continue
			if preview is None:
				preview = row
			if incoming is None and row.get("direction") == "Incoming":
				incoming = row.get("creation")
			if preview is not None and incoming is not None:
				break
		return preview, str(incoming) if incoming else None

	def last_incoming(self, phone: str | None) -> str | None:
		remote_profile = self._profile_name(phone) if phone else None
		if not remote_profile:
			return None
		rows = self.client.get_resources(
			"WA Message",
			fields=["creation", "direction", "reaction"],
			filters={"to": remote_profile, "direction": "Incoming"},
			limit=10,
			order_by="creation desc",
		)
		for row in rows:
			if row.get("reaction"):
				continue
			created = row.get("creation")
			return str(created) if created else None
		return None

	def unread(self, phone: str | None) -> int:
		remote_profile = self._profile_name(phone) if phone else None
		if not remote_profile:
			return 0
		return self._count(
			"WA Message",
			{"to": remote_profile, "direction": "Incoming", "status": ["not in", ["Read", "Failed"]]},
		)

	def history(self, phone: str, limit: int) -> list[dict]:
		rows = list(reversed(self.thread(phone, phone, None, limit)))
		history = []
		for row in rows:
			if row.get("reaction"):
				continue
			history.append({
				"direction": "Incoming" if row.get("direction") == "Incoming" else "Outgoing",
				"message": row.get("message") or "",
				"timestamp": row.get("creation"),
			})
		return history[-limit:]

	def mark_read(self, phone: str | None, tell_meta: bool, account: str) -> list[str]:
		from nudg.integrations.whatsapp import adapter

		remote_profile = self._profile_name(phone) if phone else None
		if not remote_profile:
			return []
		rows = self.client.get_resources(
			"WA Message",
			fields=["name", "message_id", "status", "reaction"],
			filters={"to": remote_profile, "direction": "Incoming", "status": ["not in", ["Read", "Failed"]]},
			limit=50,
			order_by="creation desc",
		)
		pending = [row for row in rows if row.get("name") and not row.get("reaction")]
		if not pending:
			return []
		import json

		_, error = self._attempt(
			lambda: self.client.call_method(
				"frappe.client.bulk_update",
				{
					"docs": json.dumps([
						{"doctype": "WA Message", "docname": row["name"], "status": "Read"}
						for row in pending
					])
				},
			)
		)
		if error:
			return []
		message_ids = [str(row["message_id"]) for row in pending if row.get("message_id")]
		if tell_meta:
			for message_id in message_ids:
				adapter.mark_as_read(message_id, account)
		return message_ids

	def _incoming(self, msg: dict, contact_name: str) -> None:
		message_id = msg.get("id")
		if not message_id:
			return
		if self._message_by_id(str(message_id)):
			return
		phone = str(msg.get("from") or "")
		parsed = _parse_message(msg)
		remote_profile = self.ensure_profile(phone, contact_name or phone)
		remote_account = self.remote_account()
		if not remote_profile or not remote_account:
			self._hold_incoming(msg, contact_name, phone, str(message_id), parsed)
			return
		doc = {
			"doctype": "WA Message",
			"to": remote_profile,
			"from": msg.get("to") or "",
			"message": parsed["content"],
			"whatsapp_account": remote_account,
			"direction": "Incoming",
			"status": "Sent",
			"message_id": message_id,
			"timestamp": _timestamp(msg.get("timestamp")),
			"context_message_id": parsed["context_id"],
			"reaction": parsed["reaction"],
		}
		doc.update(parsed["media"])
		saved, error = self._attempt(
			lambda: self.client.insert_resource("WA Message", doc),
			down_on_not_found=True,
		)
		if error or not isinstance(saved, dict):
			self._hold_incoming(msg, contact_name, phone, str(message_id), parsed)
			return
		name = str(saved.get("name") or "")
		try:
			self.client.call_method("frappe.client.submit", {"doc": saved})
		except ERPNextClientError:
			frappe.log_error(title="Remote incoming message submit")
		self._clear_error()
		local_profile = self._mirror_profile(phone, contact_name)
		self._run_side_effects(local_profile, phone, parsed, name, str(message_id))

	def apply_delivery_status(self, status: dict) -> bool:
		"""Apply a queued receipt only to a message that already exists on the client."""
		current = self._message_by_id(status["id"])
		if not current or not current.get("name"):
			return False
		new_status = DELIVERY_STATUSES[status["status"]]
		if not advances_delivery_status(current.get("status"), new_status):
			return True
		values: dict[str, Any] = {"status": new_status}
		conversation = status.get("conversation") or {}
		if conversation.get("id"):
			values["conversation_id"] = conversation["id"]
		if errors := status.get("errors"):
			values["error_message"] = frappe.as_json(errors)
		_, error = self._attempt(
			lambda: _set_remote_values(self.client, str(current["name"]), values, receipt=status)
		)
		return error is None

	def push_message(self, row: dict) -> bool:
		"""Copy one local WA Message onto the client site. Does not run chatbot again."""
		if not isinstance(row, dict):
			return False
		message_id = str(row.get("message_id") or "")
		phone = str(row.get("phone") or "")
		if not message_id or not phone:
			return False
		current = self._message_by_id(message_id)
		if current and current.get("name"):
			new_status = row.get("status") or "Sent"
			if not advances_delivery_status(current.get("status"), new_status):
				return True
			_, error = self._attempt(
				lambda: _set_remote_values(self.client, str(current["name"]), {"status": new_status})
			)
			return error is None
		profile = self.ensure_profile(phone, row.get("profile_name") or phone)
		remote_account = self.remote_account()
		if not profile or not remote_account:
			return False
		if row.get("direction") == "Outgoing":
			saved, error = self._attempt(
				lambda: self._copy_outgoing_reply(row, profile, remote_account),
				down_on_not_found=True,
			)
			return error is None and bool(saved and saved.get("name"))
		saved, error = self._attempt(
			lambda: self.client.insert_resource(
				"WA Message",
				{
					"doctype": "WA Message",
					"to": profile,
					"message": row.get("message") or "",
					"whatsapp_account": remote_account,
					"direction": row.get("direction") or "Incoming",
					"status": row.get("status") or "Sent",
					"message_id": message_id,
					"timestamp": row.get("timestamp") or _now(),
					"context_message_id": row.get("context_message_id"),
					"reaction": row.get("reaction"),
				},
			),
			down_on_not_found=True,
		)
		if error or not isinstance(saved, dict):
			return False
		name = str(saved.get("name") or "")
		if not name:
			return True
		if row.get("direction") == "Incoming":
			try:
				self.client.call_method("frappe.client.submit", {"doc": saved})
			except ERPNextClientError:
				frappe.log_error(title="Remote incoming message submit")
		return True

	def _copy_outgoing_reply(self, row: dict, profile: str, account: str) -> dict:
		# Recheck on a retry after a timeout. The original insert may have committed remotely.
		existing = self.client.get_resources(
			"WA Message", fields=["name"],
			filters={"message_id": row["message_id"], "whatsapp_account": account, "to": profile}, limit=1,
		)
		if existing:
			return existing[0]
		doc = {
			"doctype": "WA Message", "to": profile, "whatsapp_account": account, "direction": "Outgoing",
			"message_id": row["message_id"], "message": row.get("message") or "",
			"status": row.get("status") or "Sent", "timestamp": row.get("timestamp") or _now(),
			"context_message_id": row.get("context_message_id"), "reaction": row.get("reaction"),
			"media_id": row.get("media_id"), "mime_type": row.get("mime_type"),
		}
		if row.get("attach"):
			file = self._copy_reply_file(profile, row["attach"])
			doc.update(attach=file["name"], media_url=file["file_url"])
		doctype, name = row.get("reference_doctype"), row.get("reference_docname")
		if doctype and name and self._has_remote_reference(doctype, name):
			doc.update(reference_doctype=doctype, reference_docname=name)
		return self._insert_mirror(doc)

	def _copy_reply_file(self, profile: str, name: str) -> dict:
		file = frappe.get_doc("File", name)
		if file.content_hash:
			found = self.client.get_resources(
				"File", fields=["name", "file_url"], limit=1,
				filters={
					"attached_to_doctype": "WA Profile", "attached_to_name": profile, "is_private": 1,
					"content_hash": file.content_hash, "file_name": file.file_name,
				},
			)
			if found:
				return found[0]
		content = file.get_content(encodings=())
		if isinstance(content, str):
			content = content.encode()
		return self.client.upload_profile_file(profile, file.file_name, content)

	def _has_remote_reference(self, doctype: str, name: str) -> bool:
		try:
			return bool(self.client.get_resource(doctype, name))
		except ERPNextClientError as exc:
			if exc.status_code == 403:
				return False
			raise

	def save_mirror(self, row: dict) -> bool:
		"""Store a Business-app copy. Does not run the chatbot when this site can."""
		message_id = str(row.get("message_id") or "")
		phone = str(row.get("customer") or "")
		if not message_id or not phone:
			return False
		current = self._message_by_id(message_id, fields=["name", "message"])
		if current and current.get("name"):
			new_text = row.get("content") or ""
			old_text = current.get("message") or ""
			if new_text and new_text != "[Media]" and (not old_text or old_text == "[Media]"):
				updates: dict[str, Any] = {"message": new_text}
				for field in ("media_id", "mime_type", "media_url"):
					if row.get(field):
						updates[field] = row[field]
				_, error = self._attempt(
					lambda: _set_remote_values(self.client, str(current["name"]), updates)
				)
				return error is None
			return True
		profile = self.ensure_profile(phone, phone)
		remote_account = self.remote_account()
		if not profile or not remote_account:
			return False
		doc: dict[str, Any] = {
			"doctype": "WA Message",
			"to": profile,
			"message": row.get("content") or "",
			"whatsapp_account": remote_account,
			"direction": row.get("direction") or "Incoming",
			"status": row.get("status") or "Sent",
			"message_id": message_id,
			"timestamp": _timestamp(row.get("timestamp")) if row.get("timestamp") else _now(),
		}
		if row.get("is_template"):
			doc["is_template"] = 1
			if row.get("template_body_parameters"):
				doc["template_body_parameters"] = row["template_body_parameters"]
			if row.get("template_header_parameters"):
				doc["template_header_parameters"] = row["template_header_parameters"]
		for field in ("media_id", "mime_type", "media_url", "reaction", "context_message_id"):
			if row.get(field):
				doc[field] = row[field]
		saved, error = self._attempt(
			lambda: self._insert_mirror(doc),
			down_on_not_found=True,
		)
		return error is None and isinstance(saved, dict)

	def _insert_mirror(self, doc: dict) -> dict:
		try:
			result = self.client.call_method(
				"nudg.integrations.coexistence.save_on_client",
				{"doc": doc},
			)
			message = result.get("message") if isinstance(result, dict) else result
			if isinstance(message, dict) and message.get("name"):
				return message
			if isinstance(message, str) and message:
				return {"name": message}
		except ERPNextClientError as exc:
			if not _missing_client_method(exc):
				raise
		# Stock WA Message submission would send the mirror again.
		return self.client.insert_resource("WA Message", doc)

	def _message_by_id(self, message_id: str, *, fields: list[str] | None = None) -> dict | None:
		account = self.remote_account()
		if not account:
			return None
		return self._first(
			"WA Message",
			fields or ["name", "status", "message_id"],
			{"message_id": message_id, "whatsapp_account": account},
		)

	def _profile_name(self, phone: str) -> str | None:
		number = _display_phone(phone)
		found = self._first(
			"WA Profile",
			["name"],
			{"phone_number": number, "whatsapp_account": self.remote_account()},
		)
		if found and found.get("name"):
			return str(found["name"])
		return None

	def _first(self, doctype: str, fields: list[str], filters: dict) -> dict | None:
		try:
			rows = self.client.get_resources(doctype, fields=fields, filters=filters, limit=1)
		except ERPNextClientError as exc:
			self._note_push_error(exc, down_on_not_found=False)
			return None
		return rows[0] if rows else None

	def _attempt(self, fn, *, down_on_not_found: bool = False):
		from nudg.integrations.site_sync import call_with_retry, is_site_down, mark_site_unreachable

		result, error = call_with_retry(fn)
		self.last_push_error = error
		if error is None:
			self.site_blocked = False
			self._clear_error()
			return result, None
		self.site_blocked = is_site_down(error, down_on_not_found=down_on_not_found)
		if self.site_blocked:
			mark_site_unreachable(self.account, str(error))
		return None, error

	def _note_push_error(self, exc: ERPNextClientError, *, down_on_not_found: bool) -> None:
		from nudg.integrations.site_sync import is_site_down, mark_site_unreachable

		self.last_push_error = exc
		self.site_blocked = is_site_down(exc, down_on_not_found=down_on_not_found)
		if self.site_blocked:
			mark_site_unreachable(self.account, str(exc))

	def _hold_incoming(self, msg: dict, contact_name: str, phone: str, message_id: str, parsed: dict) -> None:
		from nudg.integrations.site_sync import is_site_down, remember_message

		error = self.last_push_error
		down = error is None or is_site_down(error, down_on_not_found=True)
		if down:
			try:
				from nudg.integrations.whatsapp.adapter import create_incoming_message

				create_incoming_message(msg, self.account, contact_name)
			except Exception:
				frappe.log_error(title="Nudg local message hold")
		remember_message(
			self.account,
			phone,
			contact_name or phone,
			"Incoming",
			message_id,
			message=parsed.get("content") or "",
			status="Sent",
			error=str(error or ""),
			pending=down,
			timestamp=_timestamp(msg.get("timestamp")),
			context_message_id=parsed.get("context_id"),
			reaction=parsed.get("reaction"),
		)

	def _hold_outgoing(self, phone: str, message: str, message_id: str) -> None:
		from nudg.integrations.site_sync import is_site_down, remember_message

		error = self.last_push_error
		down = error is None or is_site_down(error, down_on_not_found=True)
		remember_message(
			self.account,
			phone,
			phone,
			"Outgoing",
			message_id,
			message=message,
			status="Sent",
			error=str(error or ""),
			pending=down,
		)

	def _mirror_profile(self, phone: str, contact_name: str) -> str | None:
		"""The inbox addresses a conversation by a profile on this site."""
		from nudg.integrations.whatsapp import adapter

		local = adapter.ensure_local_profile(
			_display_phone(phone),
			self.account,
			profile_name=contact_name or None,
			wa_id=_digits(phone),
		)
		if local:
			try:
				frappe.db.set_value("WA Profile", local, "wa_id", _digits(phone), update_modified=True)
			except Exception:
				pass
		return local

	def _run_side_effects(self, local_profile: str | None, phone: str, parsed: dict, name: str, message_id: str) -> None:
		text = parsed["content"] or ""
		if local_profile:
			try:
				from nudg.services import consent

				consent.handle_incoming_consent(
					contact_id=local_profile,
					text=text,
					channel_doc=None,
					phone_number=phone,
					send_acknowledgment=False,
				)
			except Exception:
				frappe.log_error(title="Remote consent")
		kind = parsed["kind"]
		if kind in ("text", "button", "flow"):
			try:
				from nudg.chatbot.processor import ChatbotProcessor

				ChatbotProcessor({
					"name": name,
					"from": _display_phone(phone),
					"message": text,
					"content_type": kind,
					"whatsapp_account": self.account,
					"button_payload": parsed["button_payload"],
					"flow_response": parsed["flow_response"],
				}).process()
			except Exception:
				frappe.log_error(title="Remote chatbot")
		if local_profile:
			try:
				from nudg.api import publish_inbox_change

				publish_inbox_change(
					local_profile,
					bump=True,
					message=_present(
						{
							"name": name,
							"direction": "Incoming",
							"message": text,
							"message_id": message_id,
							"status": "Sent",
							"creation": _now(),
							"reaction": parsed["reaction"],
						},
						local_profile,
						self.account,
					),
				)
			except Exception:
				frappe.log_error(title="Remote inbox notify")

	def _count(self, doctype: str, filters: dict) -> int:
		try:
			result = self.client.call_method(
				"frappe.client.get_count",
				{"doctype": doctype, "filters": filters},
			)
		except Exception:
			return 0
		message = result.get("message") if isinstance(result, dict) else result
		try:
			return int(message or 0)
		except (TypeError, ValueError):
			return 0

	def _clear_error(self) -> None:
		if getattr(self.site, "doctype", None) == "Nudg External Site":
			return
		try:
			frappe.db.set_value("WA Account", self.account, "erp_last_error", "", update_modified=False)
		except Exception:
			pass


def _set_remote_values(client, name: str, values: dict, *, receipt: dict | None = None) -> None:
	"""Update a submitted WA Message. The resource API refuses that save."""
	args = {"name": name, "values": values}
	if receipt is not None:
		args["receipt"] = receipt
	try:
		client.call_method("nudg.integrations.site_store.update_message_fields", args)
	except ERPNextClientError as exc:
		if not _missing_client_method(exc):
			raise
		client.call_method(
			"frappe.client.set_value",
			{"doctype": "WA Message", "name": name, "fieldname": values},
		)


def _missing_client_method(error: ERPNextClientError) -> bool:
	"""Allow the standard REST fallback on sites without the Nudg method."""
	detail = str(error).lower()
	return error.status_code in (404, 417) and (
		"no module named" in detail or "has no attribute" in detail or "app nudg is not installed" in detail
	)


def check_client_message_scope(message, permission: str) -> None:
	"""Authorize a cross-site write against the message's actual WA Profile and account."""
	from nudg.security import is_account_manager

	account = message.get("whatsapp_account")
	profile = message.get("to")
	if (
		not account
		or not profile
		or not is_account_manager(account)
		or frappe.db.get_value("WA Profile", profile, "whatsapp_account") != account
	):
		frappe.throw("You cannot synchronize messages for this WhatsApp account.", frappe.PermissionError)
	frappe.has_permission("WA Message", permission, doc=message, throw=True, ignore_share_permissions=True)


@frappe.whitelist(methods=["POST"])
def update_message_fields(name: str, values: dict | str, receipt: dict | None = None) -> None:
	"""Set delivery fields on a WA Message, including a submitted one."""
	from nudg.integrations.whatsapp.adapter import apply_local_delivery_status

	if isinstance(values, str):
		import json

		values = json.loads(values)
	if not isinstance(values, dict) or not name:
		frappe.throw("A message and its new values are required.")
	allowed = {
		"status", "error_message", "error_code", "conversation_id", "message", "media_id", "mime_type", "media_url",
	}
	updates = {field: values.get(field) for field in allowed if field in values}
	status = updates.get("status")
	if status is not None and status not in {"Pending", "Sent", "Delivered", "Read", "Failed"}:
		frappe.throw("That message status is not valid.")
	message = frappe.get_doc("WA Message", name, for_update=True)
	check_client_message_scope(message, "write")
	if receipt is not None:
		if not message.message_id or message.message_id != receipt.get("id"):
			frappe.throw("This delivery receipt does not match the WhatsApp message.")
		if not apply_local_delivery_status(message.whatsapp_account, receipt, expected_name=message.name):
			frappe.throw("The WhatsApp message is unavailable for this delivery receipt.")
		return
	if status and not advances_delivery_status(message.status, status):
		return
	if updates:
		frappe.db.set_value("WA Message", name, updates, update_modified=False)


def _present(row: dict | None, local_profile: str, account: str) -> dict | None:
	if not isinstance(row, dict):
		return None
	presented = {field: row.get(field) for field in _MESSAGE_FIELDS}
	presented["to"] = local_profile
	presented["whatsapp_account"] = account
	presented["creation"] = str(row.get("creation") or _now())
	presented["is_template"] = bool(row.get("is_template"))
	return presented


def _parse_message(msg: dict) -> dict:
	kind = msg.get("type") or "text"
	content = ""
	button_payload = None
	flow_response = None
	reaction = None
	context_id = (msg.get("context") or {}).get("id") if isinstance(msg.get("context"), dict) else None
	content_kind = "text"
	if kind == "text":
		content = (msg.get("text") or {}).get("body") or ""
	elif kind == "button":
		button = msg.get("button") or {}
		content = button.get("text") or ""
		button_payload = button.get("payload") or content
		content_kind = "button"
	elif kind == "interactive":
		interactive = msg.get("interactive") or {}
		interactive_type = interactive.get("type")
		if interactive_type == "button_reply":
			reply = interactive.get("button_reply") or {}
			content = reply.get("title") or ""
			button_payload = reply.get("id") or content
			content_kind = "button"
		elif interactive_type == "list_reply":
			reply = interactive.get("list_reply") or {}
			content = reply.get("title") or ""
			button_payload = reply.get("id") or content
			content_kind = "button"
		elif interactive_type == "nfm_reply":
			raw = (interactive.get("nfm_reply") or {}).get("response_json")
			content = raw if isinstance(raw, str) else ""
			flow_response = raw
			content_kind = "flow"
	elif kind == "reaction":
		reaction_data = msg.get("reaction") or {}
		reaction = reaction_data.get("emoji")
		content = reaction or ""
		context_id = reaction_data.get("message_id")
		content_kind = "reaction"
	media = {}
	if kind in ("image", "audio", "document", "video", "sticker"):
		body = msg.get(kind) or {}
		content = content or body.get("caption") or ""
		media = {"media_id": body.get("id"), "mime_type": body.get("mime_type")}
		if kind == "document":
			media["media_url"] = body.get("filename") or ""
		content_kind = "media"
	return {
		"content": content,
		"kind": content_kind,
		"button_payload": button_payload,
		"flow_response": flow_response,
		"reaction": reaction,
		"context_id": context_id,
		"media": media,
	}


def _display_phone(phone: str) -> str:
	digits = _digits(phone)
	if not digits:
		return str(phone or "")
	return phone if str(phone).startswith("+") else f"+{digits}"


def _digits(phone: str) -> str:
	return "".join(ch for ch in str(phone or "") if ch.isdigit())


def _timestamp(raw) -> str:
	if not raw:
		return _now()
	try:
		return datetime.datetime.fromtimestamp(int(raw)).strftime("%Y-%m-%d %H:%M:%S")
	except (TypeError, ValueError, OSError):
		return _now()


def _now() -> str:
	try:
		return now_datetime().strftime("%Y-%m-%d %H:%M:%S")
	except Exception:
		return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

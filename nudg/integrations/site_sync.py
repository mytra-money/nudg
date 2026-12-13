# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Copy WA Message rows to a client site.

A message that could not be written there stays the same WA Message, with
Client Sync set to Pending. When the site answers, those rows are pushed and
marked Synced.
"""

from __future__ import annotations

import hashlib
import json

import frappe
from frappe.utils import add_to_date, now_datetime

from nudg.integrations.erpnext.client import ERPNextClientError
from nudg.integrations.repository.message_repo import DELIVERY_STATUSES, advances_delivery_status

ATTEMPTS = 3
_DOWN_TTL = 60
_SYNC_FIELD = "client_sync"
_DELIVERY_UPDATE = "Nudg Delivery Update"
_MESSAGE_SYNC_FIELDS = [
	"name", "message_id", "message", "direction", "status", "to", "timestamp", "context_message_id", "reaction",
	"attach", "media_id", "mime_type", "reference_doctype", "reference_docname",
]


def queue_delivery_update(account: str, status: dict) -> None:
	"""Persist an authenticated receipt without creating a placeholder message."""
	message_id = status.get("id")
	state = status.get("status")
	if not isinstance(message_id, str) or not message_id or not isinstance(state, str) or state not in DELIVERY_STATUSES:
		return
	payload = {"id": message_id, "status": state}
	if isinstance(status.get("timestamp"), (str, int)):
		payload["timestamp"] = status["timestamp"]
	if isinstance(status.get("conversation"), dict):
		payload["conversation"] = status["conversation"]
	if isinstance(status.get("errors"), list):
		payload["errors"] = status["errors"]
	encoded = json.dumps(payload, sort_keys=True)
	key = hashlib.sha256(f"{account}\n{encoded}".encode()).hexdigest()
	frappe.get_doc(
		doctype=_DELIVERY_UPDATE,
		whatsapp_account=account,
		payload=encoded,
		next_attempt=now_datetime(),
	).insert(ignore_permissions=True, ignore_if_duplicate=True, set_name=key)


def retry_delivery_updates() -> None:
	"""Retry due receipts after the destination or the original message becomes available."""
	from nudg.integrations.site_store import RemoteStore, _client_delivery
	from nudg.integrations.whatsapp.adapter import apply_local_delivery_status

	rows = frappe.get_all(
		_DELIVERY_UPDATE, filters={"next_attempt": ["<=", now_datetime()]},
		fields=["name", "whatsapp_account", "payload", "attempts"],
		order_by="next_attempt asc, name asc", limit_page_length=100,
	)
	stores = {}
	for row in rows:
		account = row.whatsapp_account
		applied = False
		try:
			status = frappe.parse_json(row.payload)
			if _client_delivery(account):
				if not recently_unreachable(account):
					if account not in stores:
						stores[account] = RemoteStore.for_delivery(account)
					applied = stores[account].apply_delivery_status(status)
				if not applied:
					apply_local_delivery_status(account, status)
			else:
				applied = apply_local_delivery_status(account, status)
		except Exception:  # noqa: BLE001 - One failed receipt must not stop the batch.
			frappe.log_error(title="WhatsApp delivery receipt retry failed")
		if applied:
			frappe.db.delete(_DELIVERY_UPDATE, {"name": row.name})
			continue
		attempts = (row.attempts or 0) + 1
		frappe.db.set_value(
			_DELIVERY_UPDATE,
			row.name,
			{"attempts": attempts, "next_attempt": add_to_date(now_datetime(), minutes=2 ** min(attempts, 6))},
			update_modified=False,
		)


def clear_delivery_updates(account, method=None) -> None:
	"""Discard undeliverable receipts when their account is deliberately deleted."""
	if frappe.db.exists("DocType", _DELIVERY_UPDATE):
		frappe.db.delete(_DELIVERY_UPDATE, {"whatsapp_account": account.name})


def call_with_retry(fn, attempts: int = ATTEMPTS):
	"""Return ``(result, error)``. A failed push is tried ``attempts`` times."""
	last = None
	for _ in range(max(int(attempts or 1), 1)):
		try:
			return fn(), None
		except ERPNextClientError as exc:
			last = exc
	return None, last


def is_site_down(exc: ERPNextClientError | None, *, down_on_not_found: bool = False) -> bool:
	"""True when the site, the API, or a missing WhatsApp DocType blocked the push."""
	if exc is None:
		return False
	if exc.retryable or exc.status_code in (401, 403, 408, 429, 500, 502, 503, 504, 530):
		return True
	text = str(exc).lower()
	if "could not reach" in text or "did not respond" in text or "refused the api" in text:
		return True
	if "cloudflare" in text and ("tunnel" in text or "1033" in text or "530" in text):
		return True
	if down_on_not_found and (exc.status_code == 404 or "not found" in text):
		return True
	return False


def mark_site_unreachable(account: str, message: str) -> None:
	if not account:
		return
	from nudg.services.channel_addons import resolve_site

	site, _ = resolve_site("WA Account", account)
	if site:
		_remember_site_outage(account)
		return
	try:
		status = frappe.db.get_value("WA Account", account, "erp_status")
	except Exception:
		return
	if status == "Disabled":
		return
	try:
		frappe.db.set_value(
			"WA Account",
			account,
			{
				"erp_status": "Error",
				"erp_last_error": (message or "The ERPNext site could not be reached.")[:1000],
			},
			update_modified=False,
		)
	except Exception:
		frappe.log_error(title="Nudg site status")
		return
	_remember_site_outage(account)


def mark_site_reachable(account: str) -> None:
	if not account:
		return
	from nudg.services.channel_addons import resolve_site

	site, _ = resolve_site("WA Account", account)
	if site:
		_clear_down(account)
		return
	try:
		status = frappe.db.get_value("WA Account", account, "erp_status")
	except Exception:
		return
	if status != "Error":
		_clear_down(account)
		return
	try:
		frappe.db.set_value(
			"WA Account",
			account,
			{"erp_status": "Connected", "erp_last_error": ""},
			update_modified=False,
		)
	except Exception:
		frappe.log_error(title="Nudg site status")
		return
	_clear_down(account)


def recently_unreachable(account: str) -> bool:
	try:
		return bool(frappe.cache().get_value(_down_key(account)))
	except Exception:
		return False


def site_responds(account: str) -> bool:
	"""True when the client site accepts the stored API key. Updates site status."""
	from nudg.integrations.site_store import RemoteStore

	try:
		RemoteStore.for_delivery(account).client.get_logged_user()
	except ERPNextClientError as exc:
		mark_site_unreachable(account, str(exc))
		return False
	except Exception:
		mark_site_unreachable(account, "The ERPNext site could not be reached.")
		return False
	mark_site_reachable(account)
	return True


def has_sync_field() -> bool:
	try:
		return bool(frappe.db.has_column("WA Message", _SYNC_FIELD))
	except Exception:
		return False


def flag_message_for_client(doc, method=None) -> None:
	"""Mark a WA Message that was stored here while its client site was down."""
	try:
		if getattr(getattr(doc, "flags", None), "nudg_skip_client_sync", False):
			return
		if (doc.get(_SYNC_FIELD) or "") in ("Pending", "Synced", "Error"):
			return
		account = (doc.get("whatsapp_account") or "").strip()
		if not account or not (doc.get("message_id") or "").strip():
			return
		if not frappe.db.has_column("WA Account", "erp_status"):
			return
		if frappe.db.get_value("WA Account", account, "erp_status") != "Error":
			return
		if not (frappe.db.get_value("WA Account", account, "erp_site_url") or "").strip():
			return
		if not doc.get("name") or not has_sync_field():
			return
		_set_sync(doc.name, "Pending", "")
	except Exception:
		frappe.log_error(title="Nudg client sync")


def remember_message(
	account: str,
	phone: str,
	profile_name: str,
	direction: str,
	message_id: str,
	*,
	message: str | None = None,
	status: str | None = None,
	error: str = "",
	pending: bool = True,
	timestamp: str | None = None,
	context_message_id: str | None = None,
	reaction: str | None = None,
) -> str | None:
	"""Keep one WA Message and set Client Sync so it can be pushed later."""
	if not account or not message_id:
		return None
	sync = "Pending" if pending else "Error"
	try:
		existing = frappe.db.get_value(
			"WA Message", {"message_id": message_id, "whatsapp_account": account}, ["name", "status"],
			as_dict=True, for_update=True,
		)
	except Exception:
		return None
	if existing:
		if has_sync_field():
			values = {_SYNC_FIELD: sync, "client_sync_error": (error or "")[:1000]}
			if status and advances_delivery_status(existing.status, status):
				values["status"] = status
			frappe.db.set_value("WA Message", existing.name, values, update_modified=False)
		return str(existing.name)
	if not phone:
		return None
	try:
		from nudg.integrations.whatsapp import adapter

		profile = adapter.ensure_local_profile(phone, account, profile_name=profile_name or None)
	except Exception:
		frappe.log_error(title="Nudg client sync")
		return None
	if not profile:
		return None
	doc = frappe.get_doc(
		{
			"doctype": "WA Message",
			"to": profile,
			"message": message or "",
			"whatsapp_account": account,
			"direction": direction or "Incoming",
			"status": status or "Sent",
			"message_id": message_id,
			"timestamp": timestamp,
			"context_message_id": context_message_id,
			"reaction": reaction,
			_SYNC_FIELD: sync,
			"client_sync_error": (error or "")[:1000],
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.nudg_skip_client_sync = True
	try:
		doc.insert(ignore_permissions=True)
		if direction == "Outgoing":
			frappe.db.set_value("WA Message", doc.name, "docstatus", 1, update_modified=False)
		return doc.name
	except Exception:
		frappe.log_error(title="Nudg client sync")
		return None


def sync_outgoing_reply(name: str, account: str) -> None:
	"""Copy a reply accepted by Meta, or leave its Frappe WA Message available for retry."""
	from nudg.integrations.site_store import RemoteStore, stores_remotely

	row = frappe.db.get_value(
		"WA Message", {"name": name, "whatsapp_account": account, "direction": "Outgoing"},
		_MESSAGE_SYNC_FIELDS, as_dict=True,
	)
	if not row or not row.get("message_id") or row.get("status") == "Failed":
		return
	_set_sync(name, "Pending", "")
	if not stores_remotely(account):
		return
	try:
		store = RemoteStore.for_account(account)
		if _push_client_message(store, row):
			_set_sync(name, "Synced", "")
		elif store.last_push_error:
			_set_sync(name, "Pending", str(store.last_push_error))
	except Exception:
		frappe.log_error(title="Connected WhatsApp reply sync")


def _push_client_message(store, row: dict) -> bool:
	phone, profile_name = _profile_phone(row.get("to"))
	return store.push_message({
		**row,
		"phone": phone,
		"profile_name": profile_name or phone,
		"timestamp": str(row.get("timestamp") or ""),
	})


def flush_account(account: str) -> None:
	"""Push WA Message rows whose Client Sync is Pending. Stops when the site stops answering."""
	if not account or getattr(frappe.flags, "nudg_flushing_client", None):
		return
	if not has_sync_field():
		return
	try:
		rows = frappe.get_all(
			"WA Message",
			filters={"whatsapp_account": account, _SYNC_FIELD: "Pending"},
			fields=_MESSAGE_SYNC_FIELDS,
			order_by="creation asc",
			limit_page_length=100,
		)
	except Exception:
		frappe.log_error(title="Nudg client sync")
		return
	if not rows:
		return
	frappe.flags.nudg_flushing_client = account
	try:
		from nudg.integrations.site_store import RemoteStore

		store = RemoteStore.for_delivery(account)
		for row in rows:
			ok = False
			try:
				ok = _push_client_message(store, row)
			except Exception:
				frappe.log_error(title="Nudg client sync")
			if ok:
				_set_sync(row.get("name"), "Synced", "")
				continue
			error = str(getattr(store, "last_push_error", "") or "The ERPNext site did not accept this message.")
			if getattr(store, "site_blocked", False):
				_set_sync(row.get("name"), "Pending", error)
				break
			_set_sync(row.get("name"), "Error", error)
	finally:
		frappe.flags.nudg_flushing_client = None


def sync_client_sites() -> None:
	"""Mark silent sites Error, and push pending WA Message rows once a site answers."""
	try:
		if not frappe.db.exists("DocType", "WA Account"):
			return
		rows = _linked_client_accounts()
		if frappe.db.has_column("WA Account", "erp_status"):
			rows.extend(frappe.get_all(
				"WA Account",
				filters={"erp_site_url": ["is", "set"], "erp_status": ["in", ["Connected", "Error"]]},
				pluck="name",
				limit_page_length=100,
			))
	except Exception:
		frappe.log_error(title="Nudg site check")
		return
	for account in dict.fromkeys(rows):
		if not isinstance(account, str) or not account:
			continue
		try:
			if not site_responds(account):
				continue
			flush_account(account)
		except Exception:
			frappe.log_error(title=f"Nudg site sync {account}")


def _linked_client_accounts() -> list[str]:
	if not frappe.db.has_column("Nudg External Site", "whatsapp_storage"):
		return []
	sites = frappe.get_all(
		"Nudg External Site",
		filters={"status": ["in", ["Connected", "Error"]], "whatsapp_storage": "Supported"},
		pluck="name",
	)
	if not sites:
		return []
	return frappe.get_all(
		"Nudg External Site Channel",
		filters={
			"parenttype": "Nudg External Site", "parentfield": "channels",
			"parent": ["in", sites], "channel_doctype": "WA Account",
		},
		pluck="channel_name",
	)


def _set_sync(name: str | None, sync: str, error: str) -> None:
	if not name or not has_sync_field():
		return
	frappe.db.set_value(
		"WA Message",
		name,
		{_SYNC_FIELD: sync, "client_sync_error": (error or "")[:1000]},
		update_modified=False,
	)


def _profile_phone(profile: str | None) -> tuple[str, str]:
	if not profile:
		return "", ""
	try:
		row = frappe.db.get_value("WA Profile", profile, ["phone_number", "profile_name"], as_dict=True)
	except Exception:
		return "", ""
	if not isinstance(row, dict):
		return "", ""
	return str(row.get("phone_number") or ""), str(row.get("profile_name") or "")


def _down_key(account: str) -> str:
	return f"nudg:site-down:{account}"


def _remember_site_outage(account: str) -> None:
	try:
		frappe.cache().set_value(_down_key(account), "1", expires_in_sec=_DOWN_TTL)
	except Exception:
		pass


def _clear_down(account: str) -> None:
	try:
		frappe.cache().delete_value(_down_key(account))
	except Exception:
		pass

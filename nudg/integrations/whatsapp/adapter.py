"""Bridge to the official Frappe WhatsApp app.

External imports stay inside functions so the Nudg module can load independently.
The account-scoped desk endpoints live in scoped_api.py.

Exposes installation status, ``get_messages``, ``send_message``, and
``send_template``. Catalog Meta sync lives in ``catalog_adapter``.

Official symbols this module calls, checked against the app on this bench:

- ``whatsapp.whatsapp.doctype.wa_template.wa_template.get_active_accounts()``
  requires WA Account read (``throw=True``) and returns a list of dicts with
  ``name``, ``account_name``, and ``business_id``. It does not return
  ``access_token``. The status payload keeps only the length of that list.
- ``whatsapp.whatsapp.api.messages.get_messages`` / ``send_message`` /
  ``send_template`` — permission-checked by the official app.

``frappe.db.get_single_value`` does not check permissions. ``default_account``
is read only after ``frappe.has_permission("WA Settings", "read")``. The
active-account count is read only after ``frappe.has_permission("WA Account",
"read")``. Otherwise those fields are ``None``.
"""

from __future__ import annotations

import frappe
from frappe import _

# DocTypes the desk needs from the official app. Child tables are not required.
REQUIRED_DOCTYPES = ("WA Account", "WA Settings", "WA Message")

_NOT_INSTALLED = "The official WhatsApp app is not installed on this site."
_READY = "WhatsApp is ready."


class WAMessageMediaQuoteMixin:
	def _build_payload(self) -> dict:
		"""Preserve the quote when the upstream media builder returns early."""
		payload = super()._build_payload()
		if self.context_message_id and payload.get("type") in {"audio", "document", "image", "sticker", "video"}:
			payload.setdefault("context", {"message_id": self.context_message_id})
		return payload


def is_installed() -> bool:
	"""True when this site's installed-app list contains ``whatsapp``."""
	return "whatsapp" in frappe.get_installed_apps()


def missing_doctypes() -> list[str]:
	"""Required official DocTypes that are not on this site, in a stable order."""
	missing = []
	for name in REQUIRED_DOCTYPES:
		if not frappe.db.exists("DocType", name):
			missing.append(name)
	return missing


def get_integration_status() -> dict:
	"""JSON-safe installation status. Does not throw when WhatsApp is absent.

	The dict never includes access tokens, webhook secrets, message bodies,
	or customer phone numbers. Account fields stay ``None`` unless the
	official app is installed, the DocType exists, and the user can read it.
	"""
	installed = is_installed()
	missing = missing_doctypes()
	dependencies = list(missing)
	if not installed:
		dependencies.insert(0, "whatsapp")

	return {
		"whatsapp_installed": installed,
		"doctypes_ready": not missing,
		"missing_dependencies": dependencies,
		"default_account": _default_account() if installed else None,
		"active_account_count": _active_account_count() if installed else None,
		"detail": _detail(installed, missing),
	}


def get_messages(references: str) -> list:
	"""Return messages checked against both reference and account permissions."""
	from nudg.integrations.whatsapp.scoped_api import get_reference_messages

	return get_reference_messages(references)


def profile_on_account(to: str, account: str | None) -> str:
	"""Use the profile on this WhatsApp account.

	The official send looks a phone number up on the site default account.
	The same number can exist on another account, and that default is the
	wrong sender.
	"""
	if not to or not account or not frappe.db.exists("DocType", "WA Profile"):
		return to
	if frappe.db.exists("WA Profile", to):
		owner = frappe.db.get_value("WA Profile", to, "whatsapp_account")
		if owner == account:
			return to
	name = frappe.db.get_value(
		"WA Profile",
		{"whatsapp_account": account, "phone_number": to},
		"name",
	)
	return name or to


def send_message(
	to: str,
	message: str = "",
	attach: str | None = None,
	content_type: str = "text",
	reply_to: str | None = None,
	reference_doctype: str | None = None,
	reference_docname: str | None = None,
	account: str | None = None,
) -> str:
	"""Send via the official WhatsApp API. Returns the WA Message name."""
	from whatsapp.whatsapp.api.messages import send_message as official_send_message

	return official_send_message(
		to=profile_on_account(to, account),
		message=message,
		attach=attach,
		content_type=content_type,
		reply_to=reply_to,
		reference_doctype=reference_doctype,
		reference_docname=reference_docname,
		account=account,
	)


def _keep_supplied_template_parameters(doc) -> None:
	"""Let a campaign's body values pass the official template check.

	WA Message otherwise requires a reference document whenever the template
	lists variables, then fills those variables from that document. A campaign
	recipient already has the values, and has no reference document.
	"""
	raw = doc.template_body_parameters
	if not raw or raw in ("{}", "null"):
		return

	def _validate_template_reference() -> None:
		if doc.template_body_parameters and doc.template_body_parameters not in ("{}", "null"):
			return
		type(doc)._validate_template_reference(doc)

	doc._validate_template_reference = _validate_template_reference


def send_template(
	template: str,
	to: str,
	reference_doctype: str | None = None,
	reference_docname: str | None = None,
	components: list[dict[str, Any]] | None = None,
	language_code: str | None = None,
	account: str | None = None,
) -> str:
	"""Send an approved template via the official WhatsApp API.

	``language_code`` is accepted from connectors. Meta receives the language
	stored on the WA Template, which is the language that was approved.
	"""
	from whatsapp.whatsapp.api.messages import send_template as official_send_template

	# The template document owns the language. A caller default such as "en"
	# must not replace en_US on the approved template.
	_ = language_code

	to = profile_on_account(to, account)
	if components:
		from whatsapp.whatsapp.api.messages import (
			_resolve_conversation,
			_submit,
			_validate_send_scope,
			_validate_template_account,
			_validate_template_is_approved,
		)
		_validate_send_scope(reference_doctype, reference_docname)
		_validate_template_is_approved(template)
		profile_name = _resolve_conversation(to, reference_doctype, reference_docname, account)
		_validate_template_account(template, profile_name)

		body_params = {}
		for comp in components:
			if comp.get("type") == "body":
				for idx, p in enumerate(comp.get("parameters", []), 1):
					p_name = p.get("parameter_name") or str(idx)
					body_params[p_name] = p.get("text", "")

		doc = frappe.new_doc("WA Message")
		doc.update({
			"reference_doctype": reference_doctype,
			"reference_docname": reference_docname,
			"is_template": True,
			"message": "Template message",
			"whatsapp_template": template,
			"to": profile_name,
			"template_body_parameters": frappe.as_json(body_params),
		})
		_keep_supplied_template_parameters(doc)
		doc.insert(ignore_permissions=True)
		_submit(doc, f"Failed to send template {template} to {profile_name}")
		return doc.name

	return official_send_template(
		template=template,
		to=to,
		reference_doctype=reference_doctype,
		reference_docname=reference_docname,
		account=account,
	)


def ensure_local_profile(
	phone_number: str,
	account_name: str,
	profile_name: str | None = None,
	wa_id: str | None = None,
) -> str | None:
	"""Inbox identity on this site. The transcript for a connected site is stored remotely."""
	try:
		from whatsapp.whatsapp.doctype.wa_profile.wa_profile import get_or_create_profile

		return get_or_create_profile(
			phone_number=phone_number,
			account_name=account_name,
			profile_name=profile_name,
			wa_id=wa_id,
		)
	except Exception:
		frappe.log_error(title="Nudg local profile")
		return None


def deliver_text(account: str, to_phone: str, text: str) -> str:
	"""Send text through Meta and return the WhatsApp message id. Does not write a WA Message."""
	from whatsapp.whatsapp.api.utils import build_text_message_payload

	return _deliver(account, build_text_message_payload(to=_meta_phone(to_phone), text=text))


def deliver_buttons(account: str, to_phone: str, text: str, buttons: list[dict]) -> str:
	"""Send reply buttons through Meta. Does not write a WA Message."""
	from whatsapp.whatsapp.api.utils import build_interactive_buttons_payload

	payload = build_interactive_buttons_payload(
		to=_meta_phone(to_phone),
		body_text=text or "Choose an option",
		buttons=[{"id": row["id"], "title": row["title"]} for row in buttons],
	)
	return _deliver(account, payload)


def deliver_template(account: str, to_phone: str, template: str, body_parameters: dict | None = None) -> str:
	"""Send an approved template through Meta. Does not write a WA Message."""
	from whatsapp.whatsapp.api.utils import build_template_message_payload

	template_doc = frappe.get_doc("WA Template", template)
	return _deliver(
		account,
		build_template_message_payload(
			to=_meta_phone(to_phone),
			template_doc=template_doc,
			body_parameters=body_parameters or {},
		),
	)


def handle_webhook():
	from whatsapp.whatsapp.webhook import handler

	return handler()


def verify_webhook_signature(secret: str) -> None:
	from whatsapp.whatsapp.webhook import _verify_signature

	_verify_signature(secret)


def lock_message_profile(profile: str) -> None:
	from whatsapp.whatsapp.doctype.wa_profile.wa_profile import lock_profile

	lock_profile(profile)


def send_remote_quote(
	profile: str,
	account: str,
	message: str,
	context_message_id: str,
	attach: str | None,
	reference_doctype: str | None,
	reference_docname: str | None,
) -> str:
	"""Send using the upstream document when the quoted WA Message lives on another site."""
	from whatsapp.whatsapp.api.messages import _resolve_attachment, _resolve_conversation, _submit

	file_name = _resolve_attachment(attach) if attach else None
	profile = _resolve_conversation(profile, reference_doctype, reference_docname, account)
	doc = frappe.get_doc(
		doctype="WA Message",
		to=profile,
		message=message,
		context_message_id=context_message_id,
		reference_doctype=reference_doctype,
		reference_docname=reference_docname,
		attach=file_name,
		media_url=attach,
	).insert(ignore_permissions=True)
	_submit(doc, f"Failed to send message to {profile}")
	return doc.name


def validate_message_reference(doctype: str, name: str) -> None:
	from whatsapp.whatsapp.api.messages import _validate_reference

	_validate_reference(doctype, name)


def normalize_phone_number(phone: str) -> str:
	from whatsapp.whatsapp.doctype.wa_profile.wa_profile import normalize_phone

	return normalize_phone(phone)


def normalize_template_name(label: str) -> str:
	from whatsapp.whatsapp.doctype.wa_template.wa_template import normalize_string

	return normalize_string(label)


def sync_account_templates(account: str) -> dict:
	from whatsapp.whatsapp.doctype.wa_template.wa_template import sync_from_account

	return sync_from_account(account)


def send_local_buttons(phone: str, account: str, message: str, rows: list[dict]) -> str | None:
	from whatsapp.whatsapp.api.messages import _submit

	profile = ensure_local_profile(phone, account)
	if not profile:
		return None
	doc = frappe.new_doc("WA Message")
	doc.update({
		"to": profile,
		"message": message or "Choose an option",
		"whatsapp_account": account,
		"direction": "Outgoing",
	})
	for row in rows[:3]:
		doc.append("interactive_buttons", row)
	doc.flags.ignore_chatbot = True
	doc.insert(ignore_permissions=True)
	_submit(doc, f"Failed to send chatbot buttons to {profile}")
	return doc.name


def apply_local_webhook(field: str | None, value: dict, waba_id: str) -> None:
	"""Official handler for one webhook change that belongs on this site's database."""
	if field == "messages":
		from whatsapp.whatsapp.webhook import _handle_messages

		_handle_messages(value)
	elif field == "message_template_status_update":
		from whatsapp.whatsapp.webhook import _handle_template_status

		_handle_template_status(value)

	elif field == "flows":
		from whatsapp.whatsapp.webhook import handle_flow_event

		handle_flow_event(waba_id, value)


def create_incoming_message(message: dict, account: str, contact_name: str) -> None:
	from whatsapp.whatsapp.webhook import _create_incoming_message

	_create_incoming_message(message, account, {"name": contact_name} if contact_name else None)


def apply_local_delivery_status(account: str, status: dict, *, expected_name: str | None = None) -> bool:
	"""Reuse the upstream updater once the account's message is available."""
	from whatsapp.whatsapp.webhook import _update_message_status

	from nudg.integrations.repository.message_repo import DELIVERY_STATUSES, advances_delivery_status

	message_id = status.get("id")
	state = status.get("status")
	new_status = DELIVERY_STATUSES.get(state) if isinstance(state, str) else None
	if not isinstance(message_id, str) or not message_id or not new_status:
		return True
	message = frappe.db.get_value(
		"WA Message", {"message_id": message_id}, ["name", "whatsapp_account", "to", "status"],
		as_dict=True, for_update=True,
	)
	if not message or (expected_name and message.name != expected_name):
		return False
	message_account = message.whatsapp_account or frappe.db.get_value("WA Profile", message.to, "whatsapp_account")
	if message_account != account:
		return False
	if advances_delivery_status(message.status, new_status):
		conversation = status.get("conversation")
		errors = status.get("errors")
		receipt = {
			"id": message_id, "status": state,
			"conversation": conversation if isinstance(conversation, dict) else {},
			"errors": errors if isinstance(errors, list) else [],
		}
		_update_message_status(receipt, account)
	return True


def _deliver(account: str, payload: dict) -> str:
	from nudg.integrations.coexistence import pace
	from nudg.integrations.embedded_signup import payment_user_message, user_message

	pace(account)
	from whatsapp.whatsapp.doctype.wa_message.wa_message import _get_whatsapp_client

	account_doc = frappe.get_doc("WA Account", account)
	# Soft gate only after Meta health was checked and found unhealthy.
	if (
		frappe.db.has_column("WA Account", "payment_ok")
		and frappe.db.has_column("WA Account", "payment_checked_on")
		and account_doc.get("payment_checked_on")
		and not frappe.utils.cint(account_doc.get("payment_ok"))
	):
		frappe.throw(payment_user_message())
	settings = frappe.get_single("WA Settings")
	try:
		result = _get_whatsapp_client(account_doc, settings).send_message(payload)
	except Exception as exc:
		mapped = user_message(str(exc))
		if mapped == payment_user_message():
			frappe.throw(mapped)
		raise
	messages = (result or {}).get("messages") or []
	message_id = messages[0].get("id") if messages else ""
	if not message_id:
		frappe.throw(_("WhatsApp did not return a message id."))
	return str(message_id)


def graph_client(account: str):
	"""The official app's Graph client for one account, so calls are logged to WA Log."""
	if not is_installed():
		frappe.throw(_("The official 'whatsapp' app is not installed on this site."))
	from whatsapp.whatsapp.doctype.wa_message.wa_message import _get_whatsapp_client

	account_doc = frappe.get_doc("WA Account", account)
	return _get_whatsapp_client(account_doc, frappe.get_single("WA Settings"))


def _meta_phone(phone: str) -> str:
	digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
	return digits or str(phone or "")


def mark_as_read(message_id: str, account_name: str | None = None) -> bool:
	"""Mark an incoming WhatsApp message as read via the official Meta client."""
	if not message_id:
		return False
	try:
		from whatsapp.whatsapp.api.whatsapp import WhatsApp

		account = account_name or _default_account()
		if not account:
			return False
		client = WhatsApp(account)
		client.mark_as_read(message_id)
		return True
	except Exception:
		return False


def _can_read(doctype: str) -> bool:
	if not frappe.db.exists("DocType", doctype):
		return False
	return bool(frappe.has_permission(doctype, "read"))


def _default_account() -> str | None:
	if _can_read("WA Settings") and frappe.get_meta("WA Settings").has_field("default_account"):
		value = frappe.db.get_single_value("WA Settings", "default_account")
		if value:
			return str(value)
	if _can_read("WA Account") and frappe.db.has_column("WA Account", "is_default"):
		value = frappe.db.get_value("WA Account", {"is_default": 1}, "name")
		if value:
			return str(value)
	return None


def _active_account_count() -> int | None:
	if not _can_read("WA Account"):
		return None
	if not frappe.db.has_column("WA Account", "disabled"):
		return len(frappe.get_all("WA Account", filters={"status": "Active"}, pluck="name") or [])
	try:
		from whatsapp.whatsapp.doctype.wa_template.wa_template import get_active_accounts
	except ImportError:
		return None
	try:
		accounts = get_active_accounts()
	except frappe.PermissionError:
		return None
	except Exception:
		return len(frappe.get_all("WA Account", filters={"status": "Active"}, pluck="name") or [])
	return len(accounts or [])


def _detail(installed: bool, missing: list[str]) -> str:
	if not installed:
		return _NOT_INSTALLED
	if missing:
		return "WhatsApp is installed, but these DocTypes are missing: " + ", ".join(missing) + "."
	return _READY

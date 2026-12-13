# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Apply Nudg account permissions to the official WhatsApp desk API."""

from __future__ import annotations

import frappe
from frappe import _


@frappe.whitelist()
def get_reference_messages(references: str) -> list[dict]:
	"""Return only messages visible through both reference and WhatsApp permissions."""
	from whatsapp.whatsapp.api import messages

	messages.run_access_guards()
	pairs = messages._validate_references(references)
	by_name = {}
	for doctype, name in pairs:
		rows = frappe.get_list(
			"WA Message", filters={"reference_doctype": doctype, "reference_docname": name},
			fields=messages.MESSAGE_FIELDS, order_by="creation asc, name asc", limit_page_length=0,
		)
		by_name.update((row["name"], row) for row in rows)
	profiles = messages._linked_profiles(pairs) if pairs else []
	if profiles:
		rows = frappe.get_list(
			"WA Message", filters={"to": ["in", profiles]}, fields=messages.MESSAGE_FIELDS,
			order_by="creation asc, name asc", limit_page_length=0,
		)
		for row in rows:
			by_name.setdefault(row["name"], row)

	# Resolve quotes and reactions per profile so a reference shared by multiple numbers
	# cannot make a message inherit content from a different conversation.
	grouped = {}
	for row in by_name.values():
		row["error_message"] = messages.humanize_error_message(row.get("error_message"))
		grouped.setdefault(row.get("to"), []).append(row)
	result = []
	for profile, rows in grouped.items():
		account = frappe.db.get_value("WA Profile", profile, "whatsapp_account") if profile else None
		if not account:
			continue
		rows = messages._fold_reactions(rows)
		templates = {row.get("whatsapp_template") for row in rows if row.get("whatsapp_template")}
		allowed_templates = set(frappe.get_list(
			"WA Template", filters={"name": ["in", list(templates)], "whatsapp_account": account},
			pluck="name", limit_page_length=0,
		)) if templates and frappe.has_permission("WA Template", "read") else set()
		messages._render_templates([row for row in rows if row.get("whatsapp_template") in allowed_templates])
		flow_names = {row.get("flow") for row in rows if row.get("flow")}
		allowed_flows = set(frappe.get_list(
			"WA Flow", filters={"name": ["in", list(flow_names)], "whatsapp_account": account},
			pluck="name", limit_page_length=0,
		)) if flow_names and frappe.has_permission("WA Flow", "read") else set()
		messages._describe_flows([row for row in rows if row.get("flow") in allowed_flows])
		for row in rows:
			# The upstream renderer removes stored Flow responses even when the Flow is unavailable.
			row.pop("flow_response", None)
			row.pop("flow_template", None)
			row.pop("flow_sensitive_keys", None)
		messages._resolve_replies(rows)
		messages._attach_file_details(rows)
		result.extend(rows)
	return sorted(result, key=lambda row: (str(row.get("creation") or ""), row["name"]))


@frappe.whitelist(methods=["POST"])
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
	"""Send through the profile's account after applying the official access guards."""
	from whatsapp.whatsapp.api import messages

	from nudg.integrations import site_store, site_sync
	from nudg.integrations.whatsapp.adapter import send_remote_quote

	messages.run_access_guards()
	messages._validate_send_scope(reference_doctype, reference_docname)
	if not (message or "").strip() and not attach:
		frappe.throw(_("Cannot send an empty message."))
	context_message_id = None
	if reply_to:
		from nudg.api import _assert_profile_allowed

		is_profile = frappe.db.exists("WA Profile", to)
		if is_profile:
			profile_account = _assert_profile_allowed(to)
			if account and account != profile_account:
				frappe.throw(_("The conversation belongs to another WhatsApp account."), frappe.PermissionError)
			if site_store.stores_remotely(profile_account):
				phone = frappe.db.get_value("WA Profile", to, "phone_number")
				quoted = site_store.RemoteStore.for_account(profile_account).quoted_message(phone, reply_to)
				if quoted:
					context_message_id = messages._acknowledged_message_id(frappe._dict(quoted), _("reply to"))
		if not context_message_id:
			reply_profile = messages._get_permitted_message(reply_to).to
			if is_profile and reply_profile != to:
				frappe.throw(_("The quoted message belongs to another conversation."), frappe.PermissionError)
			to = reply_profile
	target = _send_target(to, account, reference_doctype, reference_docname)
	_require_open_window(target["profile"])
	rich_reply = bool(attach or reply_to or reference_doctype)
	if not rich_reply and site_store.stores_remotely(target["account"]):
		name = site_store.send_text(target["phone"], target["account"], message or "") or ""
		site_store._notify_outgoing(target["profile"], target["account"], message or "", name)
		return name
	sync_to_client = rich_reply and site_store._client_delivery(target["account"])
	if sync_to_client and attach:
		frappe.get_doc("File", messages._resolve_attachment(attach)).check_permission("read")
	if context_message_id:
		name = send_remote_quote(
			target["profile"], target["account"], message or "", context_message_id, attach,
			reference_doctype, reference_docname,
		)
	else:
		name = messages.send_message(
			to=target["profile"],
			message=message,
			attach=attach,
			content_type=content_type,
			reply_to=reply_to,
			reference_doctype=reference_doctype,
			reference_docname=reference_docname,
			account=target["account"],
		)
	if sync_to_client:
		site_sync.sync_outgoing_reply(name, target["account"])
	return name


@frappe.whitelist(methods=["POST"])
def send_template_message(
	template: str,
	to: str,
	reference_doctype: str | None = None,
	reference_docname: str | None = None,
	account: str | None = None,
) -> str:
	"""Send an approved template from the same account as its recipient profile."""
	from whatsapp.whatsapp.api import messages

	from nudg.integrations import site_store

	messages.run_access_guards()
	messages._validate_send_scope(reference_doctype, reference_docname)
	template_doc = frappe.get_doc("WA Template", template)
	template_doc.check_permission("read")
	messages._validate_template_for_reference(template, reference_doctype)
	messages._validate_template_is_approved(template)
	target = _send_target(to, account or template_doc.whatsapp_account, reference_doctype, reference_docname)
	messages._validate_template_account(template, target["profile"])
	from nudg.api import get_window_state
	from nudg.services.campaigns import check_recipient_consent

	if get_window_state(target["profile"])["status"] != "open" and not check_recipient_consent(
		profile=target["profile"], account=target["account"]
	):
		frappe.throw(_("Record the recipient's WhatsApp opt-in before starting a conversation."), frappe.PermissionError)
	if site_store.stores_remotely(target["account"]) and not reference_doctype:
		name = site_store.send_template(target["phone"], target["account"], template, None) or ""
		site_store._notify_outgoing(target["profile"], target["account"], f"Template {template}", name)
		return name
	return messages.send_template(
		template=template,
		to=target["profile"],
		reference_doctype=reference_doctype,
		reference_docname=reference_docname,
		account=target["account"],
	)


@frappe.whitelist(methods=["POST"])
def send_flow(
	flow: str,
	to: str,
	body: str,
	cta: str = "Open",
	screen: str | None = None,
	data: str | None = None,
	mode: str = "published",
	reference_doctype: str | None = None,
	reference_docname: str | None = None,
	account: str | None = None,
) -> str:
	from whatsapp.whatsapp.api import messages

	messages.run_access_guards()
	messages._validate_send_scope(reference_doctype, reference_docname)
	flow_doc = frappe.get_doc("WA Flow", flow)
	flow_doc.check_permission("read")
	if not flow_doc.whatsapp_account or (account and account != flow_doc.whatsapp_account):
		frappe.throw(_("The Flow belongs to another WhatsApp account."), frappe.PermissionError)
	target = _send_target(to, flow_doc.whatsapp_account, reference_doctype, reference_docname)
	_require_open_window(target["profile"])
	return messages.send_flow(
		flow=flow, to=target["profile"], body=body, cta=cta, screen=screen, data=data, mode=mode,
		reference_doctype=reference_doctype, reference_docname=reference_docname, account=target["account"],
	)


@frappe.whitelist()
def get_conversation(reference_doctype: str, reference_docname: str, to: str) -> dict:
	"""Offer only sending numbers this user may access from the reference record."""
	from nudg.security import get_user_wa_accounts
	from whatsapp.whatsapp.api import messages

	messages.run_access_guards()
	messages._validate_reference(reference_doctype, reference_docname)
	allowed = get_user_wa_accounts()
	accounts = frappe.get_all(
		"WA Account", filters={**messages._serving_filters(reference_doctype), "name": ["in", allowed]},
		fields=["name", "account_name", "display_phone_number", "profile_photo"],
		order_by="creation asc",
	) if allowed else []
	names = [row.name for row in accounts]
	if names and (profile := messages._linked_conversation(to, reference_doctype, reference_docname, names)):
		return {"account": frappe.db.get_value("WA Profile", profile, "whatsapp_account")}
	if len(names) == 1:
		return {"account": names[0]}
	return {
		"account": None, "accounts": accounts, "default": messages._default_account(names) if names else None,
		"can_set_default": bool(frappe.has_permission("WA Account", "write")),
	}


def _require_open_window(profile: str) -> None:
	from nudg.api import get_window_state

	if get_window_state(profile)["status"] != "open":
		frappe.throw(_("The WhatsApp service window is closed. Send an approved template instead."))


def _send_target(
	to: str, account: str | None, reference_doctype: str | None, reference_docname: str | None
) -> dict:
	from nudg.api import _assert_profile_allowed
	from nudg.security import get_user_wa_accounts
	from whatsapp.whatsapp.api import messages
	from whatsapp.whatsapp.doctype.wa_profile.wa_profile import get_or_create_profile

	if not to:
		frappe.throw(_("Recipient is required."))
	if frappe.db.exists("WA Profile", to):
		profile = to
		profile_account = _assert_profile_allowed(profile)
		if account and account != profile_account:
			frappe.throw(_("The conversation belongs to another WhatsApp account."), frappe.PermissionError)
		account = profile_account
	else:
		permitted = set(get_user_wa_accounts())
		if account and account not in permitted:
			frappe.throw(_("You do not have access to this WhatsApp account."), frappe.PermissionError)
		serving = [
			name for name in frappe.get_all(
				"WA Account", filters=messages._serving_filters(reference_doctype), pluck="name"
			) if name in permitted and (not account or name == account)
		]
		profile = messages._linked_conversation(to, reference_doctype, reference_docname, serving) if serving else None
		if profile:
			account = _assert_profile_allowed(profile)
		else:
			if len(serving) != 1:
				frappe.throw(_("Choose a permitted WhatsApp number to send from."), frappe.PermissionError)
			account = serving[0]
			profile = get_or_create_profile(to, account)
			if reference_doctype and reference_docname:
				messages._check_can_join(profile)
				messages.link_profile(profile, reference_doctype, reference_docname)

	messages._validate_account(account, reference_doctype)
	return {"profile": profile, "account": account, "phone": frappe.db.get_value("WA Profile", profile, "phone_number")}

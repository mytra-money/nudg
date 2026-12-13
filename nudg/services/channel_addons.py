# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _

from nudg.integrations.erpnext.client import ERPNextClient, ERPNextClientError
from nudg.integrations.erpnext.safety import SiteURLError

CHANNEL_TYPES = ("WA Account", "Nudg Inbox")
RECORD_ACTIONS = {
	"Lead": ("Lead",),
	"Issue": ("Issue",),
	"Lead and Issue": ("Lead", "Issue"),
}


def channel_company(doctype: str, name: str) -> str | None:
	return frappe.db.get_value(doctype, name, "nudg_company") or None


def validate_channel_links(site) -> None:
	"""Keep every configured destination within its channel's company."""
	previous = site.get_doc_before_save()
	existing = {
		(row.channel_doctype, row.channel_name): row.get("record_action") or "Lead and Issue"
		for row in (previous.get("channels") or [])
	} if previous else {}
	links = {}
	for row in site.get("channels") or []:
		key = (row.channel_doctype, row.channel_name)
		if key[0] not in CHANNEL_TYPES or not key[1] or key in links:
			frappe.throw(_("Choose valid channels without duplicates."), frappe.ValidationError)
		action = row.get("record_action") or "Lead and Issue"
		if action not in RECORD_ACTIONS:
			frappe.throw(_("Choose a supported record action."), frappe.ValidationError)
		links[key] = action

	if site.is_new() and not links:
		frappe.throw(_("Link at least one channel to this site."), frappe.ValidationError)

	for key in sorted(links.keys() | existing.keys()):
		if existing.get(key) == links.get(key) and previous.get("nudg_company") == site.get("nudg_company"):
			continue
		doctype, name = key
		channel = frappe.get_doc(doctype, name)
		channel.check_permission("write")
		if key not in links:
			continue
		# Serialize link changes for this channel so two sites cannot both claim it.
		frappe.db.get_value(doctype, name, "name", for_update=True)
		if channel_company(doctype, name) != (site.get("nudg_company") or None):
			frappe.throw(_("Choose channels from the same company as the external site."), frappe.PermissionError)
		other = frappe.db.get_value(
			"Nudg External Site Channel",
			{
				"parenttype": "Nudg External Site",
				"parentfield": "channels",
				"parent": ["!=", site.name or ""],
				"channel_doctype": doctype,
				"channel_name": name,
			},
			"name",
			for_update=True,
		)
		legacy = channel.get("external_site") if doctype == "Nudg Inbox" else None
		if other or (legacy and legacy != site.name):
			frappe.throw(_("A selected channel already has an external site."), frappe.ValidationError)


def resolve_site(doctype: str, channel: str) -> tuple[object | None, tuple[str, ...]]:
	"""Resolve the channel's configured site and permitted record actions."""
	if doctype not in CHANNEL_TYPES or not frappe.db.exists("DocType", "Nudg External Site Channel"):
		return None, ()
	has_actions = frappe.db.has_column("Nudg External Site Channel", "record_action")
	links = frappe.db.get_values(
		"Nudg External Site Channel",
		{"channel_doctype": doctype, "channel_name": channel, "parenttype": "Nudg External Site",
		 "parentfield": "channels"},
		["parent", "record_action"] if has_actions else ["parent"],
		limit=2,
	)
	if len(links) > 1:
		frappe.throw(_("Multiple external sites are linked to this channel. Ask an administrator to correct the links."))
	legacy = frappe.db.get_value("Nudg Inbox", channel, "external_site") if doctype == "Nudg Inbox" else None
	if links:
		name = links[0][0]
		if legacy and legacy != name:
			frappe.throw(_("This channel has conflicting external site links."))
		action = links[0][1] if has_actions else "Lead and Issue"
	else:
		name = legacy
		action = "Lead and Issue"
	if not name or not frappe.db.exists("Nudg External Site", name):
		return None, ()
	site = frappe.get_doc("Nudg External Site", name)
	if channel_company(doctype, channel) != (site.get("nudg_company") or None):
		frappe.throw(_("This channel and external site belong to different companies."), frappe.PermissionError)
	return site, RECORD_ACTIONS.get(action or "Lead and Issue", ())


def _client_for_site(site) -> ERPNextClient:
	"""Build an ERPNextClient for a Nudg External Site using its stored credentials."""
	secret = site.get_password("api_secret", raise_exception=False) if site.api_secret else ""
	allow_http = bool(frappe.conf.get("developer_mode") or frappe.in_test)
	return ERPNextClient(
		site.site_url,
		site.api_key,
		secret,
		allow_http=allow_http,
		allow_loopback=allow_http,
	)


def create_remote_record(site, target: str, payload: dict) -> str:
	"""Insert a permitted record using the configured server-side credentials."""
	if site.status != "Connected":
		frappe.throw(_("Connect the linked external site before creating a record."))
	try:
		created = _client_for_site(site).insert_resource(target, payload)
	except (ERPNextClientError, SiteURLError):
		frappe.throw(_("The external site could not save the record. Check the connection and its permissions."))
	name = created.get("name")
	if not name:
		frappe.throw(_("The external site did not return the saved record name."))
	return str(name)


def verify_site_credentials(site) -> None:
	"""Confirm the external Frappe API user before showing Connected."""
	try:
		user = _client_for_site(site).get_logged_user()
	except (ERPNextClientError, SiteURLError):
		frappe.throw(_("Could not verify the external site credentials."))
	if user == "Guest":
		frappe.throw(_("The external site did not accept the API credentials."))
	capability = whatsapp_storage_capability(site) if any(
		row.channel_doctype == "WA Account" for row in site.get("channels") or []
	) else ""
	site.db_set("whatsapp_storage", capability, update_modified=False)


def whatsapp_storage_capability(site) -> str:
	"""Detect stock Frappe WhatsApp without requiring Nudg on the destination."""
	try:
		client = _client_for_site(site)
		for doctype in ("WA Account", "WA Profile", "WA Message"):
			client.get_resources(doctype, fields=["name"], limit=1)
	except ERPNextClientError as exc:
		if exc.status_code in (403, 404):
			return "Unsupported"
		return ""
	except SiteURLError:
		return ""
	return "Supported"


@frappe.whitelist()
def list_whatsapp_record_actions(profile: str) -> list[str]:
	"""List actions available for the authorised WhatsApp profile."""
	from nudg.api import _assert_profile_allowed

	account = _assert_profile_allowed(profile)
	site, actions = resolve_site("WA Account", account)
	return list(actions) if site and site.status == "Connected" else []


@frappe.whitelist(methods=["POST"])
def create_whatsapp_record(profile: str, target_doctype: str) -> dict[str, str]:
	"""Create a configured record on the site linked to this WhatsApp account."""
	from nudg.api import _assert_profile_allowed

	account = _assert_profile_allowed(profile)
	site, actions = resolve_site("WA Account", account)
	if not site or target_doctype not in actions:
		frappe.throw(_("This record type is not enabled for this channel."), frappe.PermissionError)

	profile_doc = frappe.get_doc("WA Profile", profile)
	profile_doc.check_permission("read")
	label = profile_doc.profile_name or profile_doc.phone_number or _("WhatsApp contact")
	if target_doctype == "Lead":
		payload = {"first_name": label, "lead_name": label, "mobile_no": profile_doc.phone_number}
	else:
		payload = {"subject": _("WhatsApp conversation with {0}").format(label)}
	record = create_remote_record(site, target_doctype, payload)
	return {"linked_doctype": target_doctype, "linked_document": record}

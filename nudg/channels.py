# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

from typing import Any

import frappe
from frappe import _


@frappe.whitelist()
def get_workspace_channels() -> dict[str, Any]:
	"""Return permitted channels (WhatsApp + Web Widget) and workspace capability flags."""
	if frappe.session.user == "Guest":
		frappe.throw(_("Log in to access Nudg."), frappe.PermissionError)

	channels: list[dict[str, Any]] = []
	has_whatsapp = False
	has_active_whatsapp = False
	has_web_widget = False

	if frappe.db.exists("DocType", "WA Account") and frappe.has_permission("WA Message", "read"):
		from nudg.api import _accounts

		# Agents can use assigned numbers without read access to WA Account settings.
		for row in _accounts(None):
			has_whatsapp = True
			status = "Inactive" if row.get("disabled") else (row.get("status") or "Active")
			has_active_whatsapp = has_active_whatsapp or status == "Active"
			channels.append({
				"id": row["name"],
				"label": row.get("account_name") or row["name"],
				"channel_type": "whatsapp",
				"icon": "lucide-message-circle",
				"status": status,
				"unread_count": 0,
			})

	if frappe.db.exists("DocType", "Nudg Inbox") and frappe.has_permission("Nudg Inbox", "read"):
		inboxes = frappe.get_list(
			"Nudg Inbox",
			fields=["name", "inbox_name", "status", "widget_color"],
			order_by="inbox_name asc",
			limit_page_length=0,
		)
		unread_rows = frappe.get_list(
			"Nudg Conversation",
			filters={"unread_count": [">", 0]},
			fields=["inbox", "unread_count"],
		)
		unread_by_inbox: dict[str, int] = {}
		for conv in unread_rows:
			ib = conv.get("inbox")
			if ib:
				unread_by_inbox[ib] = unread_by_inbox.get(ib, 0) + int(conv.get("unread_count") or 0)

		for row in inboxes:
			has_web_widget = True
			channels.append({
				"id": row["name"],
				"label": row.get("inbox_name") or row["name"],
				"channel_type": "web_widget",
				"icon": "lucide-globe",
				"color": row.get("widget_color") or "#16a34a",
				"status": row.get("status") or "Active",
				"unread_count": unread_by_inbox.get(row["name"], 0),
			})

	has_external_site = False
	if frappe.db.exists("DocType", "Nudg External Site") and frappe.has_permission("Nudg External Site", "read"):
		sites = frappe.get_list("Nudg External Site", fields=["name", "site_name", "status"], limit_page_length=20)
		has_external_site = bool(sites)

	return {
		"channels": channels,
		"channels_count": len(channels),
		"capabilities": {
			"whatsapp": has_whatsapp,
			"web_widget": has_web_widget,
			"external_site": has_external_site,
			"templates": has_active_whatsapp,
			"catalogs": has_active_whatsapp,
			"campaigns": has_active_whatsapp,
		},
	}


def channel_preferences(company: str | None) -> list[str] | None:
	"""Read this user's onboarding choices for the current company."""
	if not company:
		return None
	from frappe.defaults import get_user_default

	value = get_user_default(f"nudg_channels:{company}")
	if not isinstance(value, str):
		return None
	return [channel for channel in value.split(",") if channel in ("whatsapp", "web_widget")]


@frappe.whitelist(methods=["POST"])
def save_channel_preferences(selected: list[str]) -> dict[str, list[str]]:
	"""Remember onboarding choices without granting any channel permissions."""
	from frappe.defaults import set_user_default

	from nudg.security import default_user_company

	frappe.only_for(("WhatsApp Manager", "System Manager"))
	company = default_user_company()
	if not company:
		frappe.throw(_("Create a company before choosing channels."), frappe.ValidationError)
	if any(channel not in ("whatsapp", "web_widget") for channel in selected):
		frappe.throw(_("Choose an available channel."), frappe.ValidationError)
	choices = list(dict.fromkeys(selected))
	set_user_default(f"nudg_channels:{company}", ",".join(choices) or "skipped")
	return {"selected": choices}

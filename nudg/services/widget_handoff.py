# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import re
from urllib.parse import urlencode

import frappe

from nudg.utils.phone import normalize_mobile_no


def _account_fields() -> list[str]:
	fields = ["name", "account_name", "nudg_company", "status", "display_phone_number"]
	if frappe.db.has_column("WA Account", "disabled"):
		fields.append("disabled")
	return fields


def supports_handoff() -> bool:
	return bool(
		frappe.db.exists("DocType", "WA Account")
		and frappe.db.has_column("WA Account", "nudg_company")
		and frappe.db.has_column("WA Account", "display_phone_number")
	)


def destination_number(row: dict, company: str | None) -> str:
	"""Use only the display number of an active account in the widget's company."""
	if not company or row.get("nudg_company") != company:
		return ""
	if row.get("disabled") or row.get("status") != "Active":
		return ""
	display = (row.get("display_phone_number") or "").strip()
	if not re.fullmatch(r"\+?[0-9 ().-]+", display):
		return ""
	digits = normalize_mobile_no(display)
	return digits if re.fullmatch(r"[1-9][0-9]{6,14}", digits) else ""


def handoff_url(account: str | None, company: str | None) -> str:
	"""Resolve a stored inbox link to a public click-to-chat URL."""
	if not account or not company or not supports_handoff():
		return ""
	row = frappe.db.get_value("WA Account", account, _account_fields(), as_dict=True)
	digits = destination_number(row, company) if row else ""
	return f"https://wa.me/{digits}?{urlencode({'text': 'Hi'})}" if digits else ""


def selectable_accounts(company: str | None) -> list[dict[str, str]]:
	"""Return the current manager's assigned WhatsApp numbers usable for an inbox."""
	from nudg.security import get_user_wa_accounts

	if not company or not supports_handoff():
		return []
	allowed = get_user_wa_accounts()
	if not allowed:
		return []
	rows = frappe.get_list(
		"WA Account",
		filters={"name": ["in", allowed], "nudg_company": company},
		fields=_account_fields(),
		order_by="account_name asc",
		limit_page_length=0,
	)
	return [
		{"value": row["name"], "label": f'{row.get("account_name") or row["name"]} · +{digits}'}
		for row in rows
		if (digits := destination_number(row, company))
	]

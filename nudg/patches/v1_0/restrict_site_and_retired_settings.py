# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

import frappe


def execute() -> None:
	"""Revoke workspace grants and document shares for restricted records."""
	for doctype, allowed_roles in (
		("WA Settings", ("Administrator", "System Manager")),
		("WA Signup Settings", ("Administrator", "System Manager")),
		("WA AI Context", ("Administrator",)),
	):
		frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": ["not in", allowed_roles]})
		frappe.db.delete("DocShare", {"share_doctype": doctype})
		frappe.clear_cache(doctype=doctype)

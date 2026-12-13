# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

import frappe

no_cache = 1
safe_render = False


def get_context(context):
	context.website_token = frappe.form_dict.get("token") or ""
	context.csrf_token = frappe.sessions.get_csrf_token() if frappe.session.user != "Guest" else None
	# Where the realtime socket lives: one namespace per site, on the same origin in production.
	context.socket_site = frappe.local.site
	context.socket_dev_port = (frappe.conf.socketio_port or 9000) if frappe.conf.developer_mode else None
	if context.website_token:
		name = frappe.db.get_value(
			"Nudg Inbox", {"website_token": context.website_token, "status": "Active"}, "name"
		)
		if name:
			policy = frappe.get_cached_doc("Nudg Inbox", name).frame_ancestors()
			if policy:
				frappe.local.response_headers["Content-Security-Policy"] = policy

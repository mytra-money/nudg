import frappe

no_cache = 1


def get_context(context):
	context.is_logged_in = frappe.session.user != "Guest"
	context.title = "Nudg — Customer Messaging for Teams"

from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint

from nudg.integrations.whatsapp import adapter

no_cache = 1
safe_render = False


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=" + quote("/nudg", safe="")
		raise frappe.Redirect

	context.boot = get_boot()


def get_boot():
	user = frappe.session.user
	user_roles = frappe.get_roles(user)
	is_manager = (
		"WhatsApp Manager" in user_roles
		or "System Manager" in user_roles
		or user == "Administrator"
	)
	is_system_manager = "System Manager" in user_roles or user == "Administrator"

	from nudg.security import get_user_companies

	companies = get_user_companies(user)

	try:
		from nudg.channels import channel_preferences, get_workspace_channels

		ws = get_workspace_channels()
		channels_count = int(ws.get("channels_count") or 0)
		capabilities = ws.get("capabilities") or {}
		selected_channels = channel_preferences(companies[0] if companies else None)
		workspace_channels = ws.get("channels") or []
	except Exception:
		channels_count = 0
		capabilities = {}
		selected_channels = None
		workspace_channels = []

	# Only prompt brand-new managers who have no company AND no existing channels.
	# Existing Cloud users/agents with WA Accounts or Inboxes continue uninterrupted.
	needs_company_setup = bool(
		not is_system_manager
		and is_manager
		and not companies
		and channels_count == 0
		and frappe.db.exists("DocType", "Nudg Company")
	)

	has_wa = bool(frappe.db.exists("DocType", "WA Message")) and frappe.has_permission("WA Message", "read")
	has_web = bool(frappe.db.exists("DocType", "Nudg Inbox")) and frappe.has_permission("Nudg Inbox", "read")
	if (
		not needs_company_setup
		and (frappe.db.exists("DocType", "WA Message") or frappe.db.exists("DocType", "Nudg Inbox"))
		and not (has_wa or has_web)
	):
		frappe.throw(
			_("You need permission to access Nudg. A System Manager can assign the WhatsApp User role."),
			frappe.PermissionError,
		)

	installed = bool(frappe.db.exists("DocType", "WA Message"))
	integration = adapter.get_integration_status()
	if not is_system_manager:
		integration["default_account"] = None

	try:
		from nudg.services.directory import access as directory_access

		directory = directory_access()
	except Exception:
		directory = {
			"profile": {"read": False, "write": False, "create": False, "delete": False},
			"recipient_list": {"read": False, "write": False, "create": False, "delete": False},
		}

	user_info = frappe.db.get_value("User", user, ["full_name", "user_image"], as_dict=True) or {}
	user_fullname = user_info.get("full_name") or user
	user_image = user_info.get("user_image") or ""

	# ``whatsapp_installed`` stays "the WA Message DocType exists", which the
	# desk shell already reads. ``integration`` is the Phase 1 status contract.
	# ``directory`` is Role Permission Manager access for contacts and lists.
	return {
		"csrf_token": frappe.sessions.get_csrf_token(),
		"user": user,
		"user_fullname": user_fullname,
		"user_image": user_image,
		"is_guest": False,
		"roles": user_roles,
		"is_manager": is_manager,
		"is_system_manager": is_system_manager,
		"sitename": frappe.local.site,
		"site_name": frappe.local.site,
		"socketio_port": cint(frappe.conf.socketio_port),
		"whatsapp_installed": installed,
		"integration": integration,
		"directory": directory,
		"companies": companies,
		"needs_company_setup": needs_company_setup,
		"channels_count": channels_count,
		"selected_channels": selected_channels,
		"workspace_channels": workspace_channels,
		"capabilities": capabilities,
	}


@frappe.whitelist(methods=["GET", "POST"], allow_guest=True)
def get_context_for_dev():
	"""Boot payload for Vite dev server (CRM/LMS pattern)."""
	if not frappe.conf.developer_mode:
		frappe.throw(_("This method is only meant for developer mode"))
	return get_boot()

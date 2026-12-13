# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""User Permission Scoping on WA Account (Single Source of Truth).

Scoping directly on WA Account:
- When a user configures a WA Account, a standard User Permission is applied to them.
- All conversations, messages, templates, campaigns, and team members are scoped
  to the user's permitted WA Account(s).
- Administrator and System Manager have access across all accounts.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _


def _get_roles(user: str) -> set[str]:
	if not user or user == "Guest":
		return set()
	if user == "Administrator":
		return {"Administrator", "System Manager"}
	try:
		if getattr(frappe, "cache", None):
			return set(frappe.get_roles(user))
	except Exception:
		pass
	try:
		if getattr(frappe, "db", None):
			return set(frappe.get_all("Has Role", filters={"parent": user}, pluck="role"))
	except Exception:
		pass
	return set()


def _cache_enabled() -> bool:
	flags = getattr(getattr(frappe, "local", None), "flags", None)
	return not bool(getattr(flags, "in_test", False))


def cache_get(key: str):
	"""Redis value, or None when caching is off or the key is missing."""
	if not _cache_enabled():
		return None
	try:
		return frappe.cache().get_value(key, expires=True)
	except Exception:
		return None


def cache_set(key: str, value, ttl: int = 120) -> None:
	if not _cache_enabled():
		return
	try:
		frappe.cache().set_value(key, value, expires_in_sec=ttl)
	except Exception:
		return


def cache_delete_prefix(prefix: str) -> None:
	try:
		frappe.cache().delete_keys(prefix)
	except Exception:
		return


def clear_account_caches(user: str | None = None) -> None:
	"""Drop permission, account, template, and analytics caches."""
	if user:
		try:
			frappe.cache().delete_value(f"nudg:wa-accounts:{user}")
		except Exception:
			pass
		for prefix in (
			f"nudg:accounts-meta:{user}",
			f"nudg:analytics:{user}",
			f"nudg:templates:{user}",
			f"nudg:templates:scoped:{user}",
		):
			cache_delete_prefix(prefix)
		return
	for prefix in ("nudg:wa-accounts", "nudg:accounts-meta", "nudg:analytics", "nudg:templates"):
		cache_delete_prefix(prefix)


def on_wa_account_change(doc=None, method=None) -> None:
	clear_account_caches()


def on_template_change(doc=None, method=None) -> None:
	cache_delete_prefix("nudg:templates")


def on_user_permission_change(doc=None, method=None) -> None:
	allow = getattr(doc, "allow", None)
	if allow == "WA Account":
		clear_account_caches(getattr(doc, "user", None))
	elif allow == "Nudg Company":
		clear_company_caches(getattr(doc, "user", None))


def get_user_wa_accounts(user: str | None = None) -> list[str]:
	"""Return list of WA Account names the user is permitted to access.

	Administrator / System Manager can access all active accounts.
	Standard users can only access accounts granted via standard Frappe User Permission.
	"""
	if not frappe.db or not frappe.db.exists("DocType", "WA Account"):
		return []

	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None):
		return []

	return _query_user_wa_accounts(user)


def _query_user_wa_accounts(user: str) -> list[str]:
	roles = _get_roles(user)
	if user == "Administrator" or "System Manager" in roles:
		names = frappe.get_all(
			"WA Account",
			pluck="name",
			order_by="account_name asc",
		)
		return _narrow_to_active_company("WA Account", names, user)

	# Fetch explicit User Permissions on WA Account
	accounts = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "WA Account"},
		pluck="for_value",
		order_by="for_value asc",
	)

	valid = []
	for acc in accounts or []:
		if acc and frappe.db.exists("WA Account", acc):
			valid.append(acc)

	# A company's owner and its WhatsApp Managers see every number the company has.
	for name in _company_records("WA Account", _managed_companies(user)):
		if name not in valid:
			valid.append(name)

	return _narrow_to_active_company("WA Account", valid, user)


def get_assigned_wa_accounts(user: str | None = None) -> list[str]:
	"""Accounts given to this user, not every account an administrator can open.

	A User Permission or ownership counts. The System Manager "see all accounts"
	list does not, so someone with no number of their own stays on All numbers.
	"""
	if not frappe.db or not frappe.db.exists("DocType", "WA Account"):
		return []

	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None, "Administrator"):
		return []

	names: list[str] = []
	permitted = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "WA Account"},
		pluck="for_value",
		order_by="for_value asc",
	)
	for acc in permitted or []:
		if acc and acc not in names and frappe.db.exists("WA Account", acc):
			names.append(acc)
	for acc in frappe.get_all("WA Account", filters={"owner": user}, pluck="name"):
		if acc and acc not in names:
			names.append(acc)
	return names


def undo_autoselected_default(doc, method=None) -> None:
	"""Leave WA Settings.default_account empty unless an admin set it.

	The official WA Account controller fills this field on insert whenever it is
	blank, so clearing it and then connecting another number puts that number
	back. Each client has their own number, so a new account must not claim the
	site fallback. The per-account Default checkbox is the assignment default.
	"""
	name = getattr(doc, "name", None)
	if not name or not frappe.db.exists("DocType", "WA Settings"):
		return
	if not frappe.get_meta("WA Settings").has_field("default_account"):
		return
	if frappe.db.get_single_value("WA Settings", "default_account") != name:
		return
	frappe.db.set_single_value("WA Settings", "default_account", "")


def _account_default_supported() -> bool:
	try:
		return bool(frappe.db.has_column("WA Account", "is_default"))
	except Exception:
		return False


def mark_first_account_default(doc, method=None) -> None:
	"""The first number a user connects is their default. Later ones stay optional."""
	if not _account_default_supported():
		return
	name = getattr(doc, "name", None)
	if not name:
		return
	if int(getattr(doc, "is_default", 0) or 0):
		set_account_default(name, 1)
		return
	owner = getattr(doc, "owner", None) or getattr(getattr(frappe, "session", None), "user", None)
	if owner and frappe.db.exists("WA Account", {"owner": owner, "name": ["!=", name]}):
		return
	frappe.db.set_value("WA Account", name, "is_default", 1, update_modified=False)
	clear_account_caches()


def set_account_default(name: str, is_default: int) -> None:
	"""Check or clear Default. Only one default per owner, so assignments stay unambiguous."""
	if not name or not _account_default_supported():
		return
	enabled = 1 if int(is_default or 0) else 0
	if enabled:
		owner = frappe.db.get_value("WA Account", name, "owner")
		if owner:
			others = frappe.get_all(
				"WA Account",
				filters={"owner": owner, "is_default": 1, "name": ["!=", name]},
				pluck="name",
			)
			for other in others or []:
				frappe.db.set_value("WA Account", other, "is_default", 0, update_modified=False)
	frappe.db.set_value("WA Account", name, "is_default", enabled, update_modified=False)
	clear_account_caches()


def backfill_default_accounts() -> None:
	"""Give each owner a default when none of their numbers is marked yet."""
	if not _account_default_supported():
		return
	rows = frappe.get_all(
		"WA Account",
		fields=["name", "owner", "is_default", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	)
	grouped: dict[str, list] = {}
	for row in rows or []:
		grouped.setdefault(row.get("owner") or "", []).append(row)
	for bucket in grouped.values():
		if any(int(row.get("is_default") or 0) for row in bucket):
			continue
		frappe.db.set_value("WA Account", bucket[0]["name"], "is_default", 1, update_modified=False)


def _marked_default(names: list[str]) -> str | None:
	if not names or not _account_default_supported():
		return None
	rows = frappe.get_all(
		"WA Account",
		filters={"name": ["in", names], "is_default": 1},
		pluck="name",
		order_by="creation asc",
		limit_page_length=1,
	)
	return rows[0] if rows else None


def get_default_account(user: str | None = None) -> str | None:
	"""Default number among the accounts assigned to this user.

	A checked Default wins. The site-wide WhatsApp setting is only a fallback
	when none of the assigned numbers is marked.
	"""
	assigned = get_assigned_wa_accounts(user)
	marked = _marked_default(assigned)
	if marked:
		return marked

	user_accounts = get_user_wa_accounts(user)
	if not user_accounts:
		return None
	marked = _marked_default(user_accounts)
	if marked:
		return marked

	if frappe.db.exists("DocType", "WA Settings") and frappe.get_meta("WA Settings").has_field("default_account"):
		default_acc = frappe.db.get_single_value("WA Settings", "default_account")
		if default_acc and default_acc in user_accounts:
			return default_acc

	return (assigned or user_accounts)[0]


def is_account_manager(account: str, user: str | None = None) -> bool:
	"""Check if user has management permissions over a WA Account."""
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None):
		return False

	roles = _get_roles(user)
	if user == "Administrator" or "System Manager" in roles:
		return True

	if not account or not frappe.db.exists("WA Account", account):
		return False

	if "WhatsApp Manager" in roles:
		return account in get_user_wa_accounts(user)

	return False


def on_user_created(doc, method=None):
	"""Give the site's signup user WhatsApp Manager.

	That is the first real user. People invited from Team & Agents already have
	a role on the invitation, and later users created in Desk are left alone.
	Website sign-up also receives WhatsApp Manager from Portal Settings when
	this site is a hosted Nudg site.
	"""
	if not getattr(frappe, "db", None):
		return
	name = getattr(doc, "name", None)
	if not name or name in ("Administrator", "Guest"):
		return
	email = getattr(doc, "email", None) or name
	if _nudg_invitation_exists(email):
		return
	roles = {row.role for row in (doc.roles or [])}
	if "WhatsApp Manager" in roles or "WhatsApp User" in roles:
		return
	if not _is_signup_user(name):
		return
	if not frappe.db.exists("Role", "WhatsApp Manager"):
		return
	doc.append("roles", {"role": "WhatsApp Manager"})
	from nudg.desk_access import profile_name_for_roles

	profile = profile_name_for_roles(roles | {"WhatsApp Manager"})
	if profile and frappe.db.exists("Module Profile", profile):
		doc.module_profile = profile
	doc.flags.nudg_profile_set = True
	doc.save(ignore_permissions=True)


def _nudg_invitation_exists(email: str) -> bool:
	if not email or not frappe.db.exists("DocType", "User Invitation"):
		return False
	return bool(frappe.db.exists("User Invitation", {"email": email, "app_name": "nudg"}))


def _is_signup_user(name: str) -> bool:
	others = frappe.db.count("User", {"name": ["not in", ["Administrator", "Guest", name]], "enabled": 1})
	return not others


def ensure_account_user_permission(account: str, user: str | None = None) -> bool:
	"""Grant standard Frappe User Permission for a WA Account to a user."""
	user = user or getattr(getattr(frappe, "session", None), "user", None)
	if not user or user in ("Guest", "Administrator"):
		return False

	roles = _get_roles(user)
	if isinstance(roles, (list, tuple, set)) and "System Manager" in roles:
		return False

	if not isinstance(account, str):
		return False
	acc = account.strip()
	if not acc or not frappe.db.exists("WA Account", acc):
		return False

	existing = frappe.db.exists(
		"User Permission",
		{"user": user, "allow": "WA Account", "for_value": acc},
	)
	if existing:
		return True

	doc = frappe.get_doc(
		{
			"doctype": "User Permission",
			"user": user,
			"allow": "WA Account",
			"for_value": acc,
			"apply_to_all_doctypes": 1,
		}
	)
	doc.insert(ignore_permissions=True)
	return True


# -----------------------------------------------------------------------------
# Row-Level Security Condition Builders (for hooks.py permission_query_conditions)
# -----------------------------------------------------------------------------

def _account_query_for(doctype: str, fieldname: str = "whatsapp_account", user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None):
		return "1=0"

	roles = _get_roles(user)
	if (user == "Administrator" or "System Manager" in roles) and not get_active_company(user):
		return ""

	accounts = get_user_wa_accounts(user)
	if not accounts:
		return "1=0"

	escaped = ", ".join(frappe.db.escape(a) for a in accounts)
	return f"`tab{doctype}`.{fieldname} IN ({escaped})"


def get_tenant_account_query(user: str | None = None) -> str:
	"""A WhatsApp account is visible only to people granted it. No grant means none."""
	return _account_query_for("WA Account", "name", user)


def has_account_permission(doc: Any, ptype: str = "read", user: str | None = None) -> bool:
	"""One account's access check. Creating a new account stays with the role check."""
	if ptype == "create" or (hasattr(doc, "is_new") and doc.is_new()):
		return True
	return has_tenant_permission(doc, ptype, user)


def get_tenant_conversation_query(user: str | None = None) -> str:
	"""Limit inbox profiles to the WhatsApp accounts this user may see."""
	return _account_query_for("WA Profile", "whatsapp_account", user)


def lock_profile_identity(doc: Any, method=None) -> None:
	"""Keep a conversation's existing messages and consent on the original account and phone."""
	previous = doc.get_doc_before_save()
	if doc.get("consent_status") not in (None, "", "Pending") and not previous:
		frappe.throw(_("Record WhatsApp consent using the contact consent action."), frappe.PermissionError)
	if not previous:
		return
	if any(previous.get(field) != doc.get(field) for field in (
		"consent_status", "consent_reason", "consent_recorded_at"
	)):
		frappe.throw(_("Record WhatsApp consent using the contact consent action."), frappe.PermissionError)
	if previous.get("whatsapp_account") != doc.get("whatsapp_account"):
		frappe.throw(_("A WhatsApp conversation cannot be moved to another account."), frappe.PermissionError)
	if previous.get("phone_number") != doc.get("phone_number") and (
		previous.get("consent_status") not in (None, "", "Pending")
		or frappe.db.exists("WA Message", {"to": doc.name})
	):
		frappe.throw(_("Create a separate contact for the new phone number."))


def get_tenant_message_query(user: str | None = None) -> str:
	"""Scope message reads by the recipient profile, including legacy messages."""
	scope = _account_query_for("WA Profile", user=user)
	if scope in ("", "1=0"):
		return scope
	return (
		"exists (select 1 from `tabWA Profile` where `tabWA Profile`.name = `tabWA Message`.`to` "
		f"and {scope} and (coalesce(`tabWA Message`.whatsapp_account, '') = '' "
		"or `tabWA Message`.whatsapp_account = `tabWA Profile`.whatsapp_account))"
	)


def has_message_permission(doc: Any, ptype: str = "read", user: str | None = None) -> bool:
	"""Check the same profile/account boundary used by the message list."""
	user = user or frappe.session.user
	if user == "Administrator" or "System Manager" in _get_roles(user):
		return True
	account = frappe.db.get_value("WA Profile", doc.get("to"), "whatsapp_account") if doc.get("to") else None
	return bool(
		account
		and (not doc.get("whatsapp_account") or doc.get("whatsapp_account") == account)
		and account in get_user_wa_accounts(user)
	)


def publish_account_event(
	account: str | None, event: str, payload: dict, *, after_commit: bool = True
) -> None:
	"""Send WhatsApp events only to users who may read the account's profiles."""
	if not account:
		return
	# Resolve recipients after commit so a permission change in this transaction takes effect first.
	def publish() -> None:
		try:
			users = set(frappe.get_all(
				"User Permission", filters={"allow": "WA Account", "for_value": account}, pluck="user"
			))
			users.update(frappe.get_all(
				"Has Role", filters={"parenttype": "User", "role": "System Manager"}, pluck="parent"
			))
			users.add("Administrator")
			for user in frappe.get_all("User", filters={
				"name": ["in", sorted(users - {"Guest"})], "enabled": 1, "user_type": "System User"
			}, pluck="name"):
				if account in get_user_wa_accounts(user) and frappe.has_permission("WA Profile", "read", user=user):
					frappe.publish_realtime(event, payload, user=user)
		except Exception:
			frappe.log_error(title="Nudg WhatsApp realtime", message=frappe.get_traceback())

	if after_commit:
		frappe.db.after_commit.add(publish)
	else:
		publish()


def get_tenant_campaign_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None):
		return "1=0"

	if _sees_everything(user):
		return ""

	accounts = get_user_wa_accounts(user)
	if not accounts:
		return "(`tabUTM Campaign`.whatsapp_account IS NULL OR `tabUTM Campaign`.whatsapp_account = '')"

	escaped = ", ".join(frappe.db.escape(a) for a in accounts)
	return f"(`tabUTM Campaign`.whatsapp_account IN ({escaped}) OR `tabUTM Campaign`.whatsapp_account IS NULL OR `tabUTM Campaign`.whatsapp_account = '')"


def get_tenant_quick_reply_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if _sees_everything(user):
		return ""
	accounts = get_user_wa_accounts(user)
	if not accounts:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(a) for a in accounts)
	return f"(`tabWA Quick Reply`.whatsapp_account IN ({escaped}) OR `tabWA Quick Reply`.whatsapp_account IS NULL OR `tabWA Quick Reply`.whatsapp_account = '')"


def get_tenant_catalog_query(user: str | None = None) -> str:
	return _account_query_for("WA Catalog", "whatsapp_account", user)


def get_tenant_catalog_item_query(user: str | None = None) -> str:
	"""Limit catalog products to the WhatsApp accounts this user may see."""
	return _account_query_for("WA Catalog Item", "whatsapp_account", user)


def get_tenant_template_query(user: str | None = None) -> str:
	"""Limit WA Template rows to accounts this user may see.

	A user with no User Permission on WA Account matches nothing. Frappe would
	otherwise show every template, because an empty User Permission set does
	not filter linked documents.
	"""
	return _account_query_for("WA Template", "whatsapp_account", user)


def get_tenant_flow_query(user: str | None = None) -> str:
	return _account_query_for("WA Flow", user=user)


def get_tenant_bulk_query(user: str | None = None) -> str:
	return _account_query_for("WA Bulk Message", "whatsapp_account", user)


def get_tenant_whatsapp_campaign_query(user: str | None = None) -> str:
	return _account_query_for("WA Campaign", "whatsapp_account", user)


def get_tenant_recipient_list_query(user: str | None = None) -> str:
	return _account_query_for("WA Recipient List", user=user)


def get_tenant_chatbot_query(user: str | None = None) -> str:
	return _account_query_for("WA Chatbot", "whatsapp_account", user)


def get_tenant_keyword_query(user: str | None = None) -> str:
	return _account_query_for("WA Keyword Reply", "whatsapp_account", user)


def prevent_restricted_document_sharing(doc: Any, method: str, share: Any) -> None:
	frappe.throw(frappe._("Access to this document is managed through roles."), frappe.PermissionError)


def get_tenant_session_query(user: str | None = None) -> str:
	return _account_query_for("WA Chatbot Session", "whatsapp_account", user)


def get_tenant_transfer_query(user: str | None = None) -> str:
	return _account_query_for("WA Agent Transfer", user=user)


# -----------------------------------------------------------------------------
# Document-Level Permission Checkers (for hooks.py has_permission)
# -----------------------------------------------------------------------------

def has_tenant_permission(doc: Any, ptype: str = "read", user: str | None = None) -> bool:
	"""Document-level check enforcing WA Account boundary on a single doc."""
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user == "Administrator" or "System Manager" in _get_roles(user):
		return True

	if hasattr(doc, "doctype") and doc.doctype == "WA Account":
		return doc.name in get_user_wa_accounts(user)

	doc_acc = getattr(doc, "whatsapp_account", None) or getattr(doc, "wa_account", None) or getattr(doc, "channel", None)
	if not doc_acc:
		return doc.doctype in {"UTM Campaign", "WA Quick Reply"}

	return doc_acc in get_user_wa_accounts(user)


def get_user_nudg_inboxes(user: str | None = None) -> list[str]:
	if not frappe.db or not frappe.db.exists("DocType", "Nudg Inbox"):
		return []

	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None):
		return []

	roles = _get_roles(user)
	if user == "Administrator" or "System Manager" in roles:
		names = frappe.get_all("Nudg Inbox", pluck="name", order_by="inbox_name asc")
		return _narrow_to_active_company("Nudg Inbox", names, user)

	cache_key = f"nudg:inboxes:{user}"
	cached = cache_get(cache_key)
	if isinstance(cached, list):
		return _narrow_to_active_company("Nudg Inbox", list(cached), user)

	owned = set(frappe.get_all("Nudg Inbox", filters={"owner": user}, pluck="name") or [])
	member_of = set(
		frappe.get_all(
			"Nudg Inbox Member",
			filters={"user": user, "parenttype": "Nudg Inbox"},
			pluck="parent",
		)
		or []
	)
	# A company's owner and its WhatsApp Managers see every inbox the company has.
	company_wide = set(_company_records("Nudg Inbox", _managed_companies(user)))
	inboxes = sorted(owned | member_of | company_wide)
	cache_set(cache_key, inboxes, 120)
	return _narrow_to_active_company("Nudg Inbox", inboxes, user)


def on_nudg_inbox_change(doc=None, method=None) -> None:
	cache_delete_prefix("nudg:inboxes")
	cache_delete_prefix("nudg:widget:token")


def get_tenant_inbox_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if _sees_everything(user):
		return ""
	inboxes = get_user_nudg_inboxes(user)
	if not inboxes:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(name) for name in inboxes)
	return f"`tabNudg Inbox`.name IN ({escaped})"


def get_tenant_nudg_conversation_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if _sees_everything(user):
		return ""
	inboxes = get_user_nudg_inboxes(user)
	if not inboxes:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(name) for name in inboxes)
	return f"`tabNudg Conversation`.inbox IN ({escaped})"


def get_tenant_nudg_message_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if _sees_everything(user):
		return ""
	inboxes = get_user_nudg_inboxes(user)
	if not inboxes:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(name) for name in inboxes)
	return f"`tabNudg Message`.inbox IN ({escaped})"


def has_nudg_inbox_permission(doc: Any, ptype: str = "read", user: str | None = None) -> bool:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user == "Administrator" or "System Manager" in _get_roles(user):
		return True
	inboxes = get_user_nudg_inboxes(user)
	if getattr(doc, "doctype", None) == "Nudg Inbox":
		if doc.is_new():
			return "WhatsApp Manager" in _get_roles(user)
		return doc.name in inboxes
	inbox = getattr(doc, "inbox", None)
	return bool(inbox and inbox in inboxes)


# -----------------------------------------------------------------------------
# Nudg Company (Root Tenant Source of Truth)
# -----------------------------------------------------------------------------


def clear_company_caches(user: str | None = None) -> None:
	"""Drop company, account, and inbox caches."""
	if user:
		try:
			frappe.cache().delete_value(f"nudg:companies:{user}")
		except Exception:
			pass
		clear_account_caches(user)
		cache_delete_prefix(f"nudg:inboxes:{user}")
		return
	cache_delete_prefix("nudg:companies")
	clear_account_caches()
	cache_delete_prefix("nudg:inboxes")


def on_nudg_company_change(doc=None, method=None) -> None:
	clear_company_caches()


def get_user_companies(user: str | None = None) -> list[str]:
	"""Return Nudg Company names the user is permitted to access."""
	if not frappe.db or not frappe.db.exists("DocType", "Nudg Company"):
		return []

	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user in ("Guest", None):
		return []

	cache_key = f"nudg:companies:{user}"
	cached = cache_get(cache_key)
	if isinstance(cached, list):
		return list(cached)

	roles = _get_roles(user)
	if user == "Administrator" or "System Manager" in roles:
		companies = frappe.get_all("Nudg Company", pluck="name") or []
		cache_set(cache_key, companies, 120)
		return list(companies)

	permitted = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "Nudg Company"},
		pluck="for_value",
	) or []
	owned = frappe.get_all("Nudg Company", filters={"owner_user": user}, pluck="name") or []
	names = sorted({name for name in [*permitted, *owned] if name and frappe.db.exists("Nudg Company", name)})
	cache_set(cache_key, names, 120)
	return names


ACTIVE_COMPANY_HEADER = "X-Nudg-Company"


def _requested_company() -> str | None:
	"""The company the Nudg app asked to work in, from its request header."""
	request = getattr(frappe.local, "request", None)
	headers = getattr(request, "headers", None)
	if not headers:
		return None
	value = (headers.get(ACTIVE_COMPANY_HEADER) or "").strip()
	return value or None


def get_active_company(user: str | None = None) -> str | None:
	"""The company this request is narrowed to, or None for everything the user may see.

	The app sends the chosen company with each request. It can only narrow: a company the
	user has no access to is ignored, so the header never widens anyone's access.
	"""
	session_user = getattr(getattr(frappe, "session", None), "user", None)
	user = user or session_user
	if not user or user == "Guest" or user != session_user:
		return None
	requested = _requested_company()
	if not requested:
		return None
	return requested if requested in get_user_companies(user) else None


def _sees_everything(user: str) -> bool:
	"""Administrators and System Managers see all companies until they pick one."""
	return (user == "Administrator" or "System Manager" in _get_roles(user)) and not get_active_company(user)


def _scoped_companies(user: str) -> list[str]:
	active = get_active_company(user)
	return [active] if active else get_user_companies(user)


def _has_company_field(doctype: str) -> bool:
	try:
		return bool(frappe.get_meta(doctype).has_field("nudg_company"))
	except Exception:
		return False


def _narrow_to_active_company(doctype: str, names: list[str], user: str) -> list[str]:
	"""Keep only the records of the chosen company, in their original order."""
	active = get_active_company(user)
	if not active or not names or not _has_company_field(doctype):
		return names
	keep = set(
		frappe.get_all(doctype, filters={"name": ["in", names], "nudg_company": active}, pluck="name")
	)
	return [name for name in names if name in keep]


def _company_records(doctype: str, companies: list[str]) -> list[str]:
	if not companies or not _has_company_field(doctype):
		return []
	return frappe.get_all(doctype, filters={"nudg_company": ["in", companies]}, pluck="name", order_by="name asc")


def _managed_companies(user: str) -> list[str]:
	"""Companies the user runs: ones they own, plus every company a WhatsApp Manager belongs to."""
	if not frappe.db.exists("DocType", "Nudg Company"):
		return []
	if "WhatsApp Manager" in _get_roles(user):
		return get_user_companies(user)
	return frappe.get_all("Nudg Company", filters={"owner_user": user}, pluck="name") or []


def default_user_company(user: str | None = None) -> str | None:
	"""The company a new record belongs to: the one chosen in the switcher, else the first."""
	active = get_active_company(user)
	if active:
		return active
	companies = get_user_companies(user)
	return companies[0] if companies else None


def ensure_company_user_permission(company: str, user: str | None = None) -> bool:
	"""Grant standard User Permission on Nudg Company to user."""
	user = user or getattr(getattr(frappe, "session", None), "user", None)
	if not user or user in ("Guest", "Administrator"):
		return False
	if not company or not frappe.db.exists("Nudg Company", company):
		return False

	existing = frappe.db.exists(
		"User Permission",
		{"user": user, "allow": "Nudg Company", "for_value": company},
	)
	if existing:
		clear_company_caches(user)
		return False

	perm = frappe.get_doc(
		{
			"doctype": "User Permission",
			"user": user,
			"allow": "Nudg Company",
			"for_value": company,
			"apply_to_all_doctypes": 1,
		}
	)
	perm.insert(ignore_permissions=True)
	clear_company_caches(user)
	return True


def bind_company_on_create(doc: Any, method=None) -> None:
	"""Attach the user's Nudg Company to new WA Accounts, Inboxes, and External Sites."""
	if not getattr(doc, "meta", None) or not doc.meta.has_field("nudg_company"):
		return
	if doc.get("nudg_company"):
		return
	company = default_user_company(getattr(frappe.session, "user", None))
	if company:
		doc.nudg_company = company


def get_tenant_company_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user == "Administrator" or "System Manager" in _get_roles(user):
		return ""
	companies = get_user_companies(user)
	if not companies:
		return "1=0"
	escaped = ", ".join(frappe.db.escape(name) for name in companies)
	return f"`tabNudg Company`.name IN ({escaped})"


def has_company_permission(doc: Any, ptype: str = "read", user: str | None = None) -> bool:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	if user == "Administrator" or "System Manager" in _get_roles(user):
		return True
	if getattr(doc, "is_new", lambda: False)():
		return ptype in ("read", "write", "create")
	return getattr(doc, "name", None) in get_user_companies(user)


def get_tenant_external_site_query(user: str | None = None) -> str:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	roles = _get_roles(user)
	if _sees_everything(user):
		return ""
	if user == "Administrator" or "System Manager" in roles:
		companies = _scoped_companies(user)
		escaped = ", ".join(frappe.db.escape(name) for name in companies) or "NULL"
		return f"`tabNudg External Site`.nudg_company IN ({escaped})"
	if "WhatsApp Manager" not in roles:
		return "1=0"
	companies = _scoped_companies(user)
	if not companies:
		return f"`tabNudg External Site`.owner = {frappe.db.escape(user)}"
	escaped = ", ".join(frappe.db.escape(name) for name in companies)
	return (
		f"(`tabNudg External Site`.nudg_company IN ({escaped}) "
		f"OR (`tabNudg External Site`.nudg_company IS NULL AND `tabNudg External Site`.owner = {frappe.db.escape(user)}))"
	)


def has_external_site_permission(doc: Any, ptype: str = "read", user: str | None = None) -> bool:
	user = user or getattr(getattr(frappe, "session", None), "user", None) or "Guest"
	roles = _get_roles(user)
	if user == "Administrator" or "System Manager" in roles:
		return True
	if "WhatsApp Manager" not in roles:
		return False
	if getattr(doc, "is_new", lambda: False)():
		return True
	company = getattr(doc, "nudg_company", None)
	if not (company in get_user_companies(user) if company else getattr(doc, "owner", None) == user):
		return False
	allowed = {
		"WA Account": set(get_user_wa_accounts(user)),
		"Nudg Inbox": set(get_user_nudg_inboxes(user)),
	}
	return all(row.channel_name in allowed.get(row.channel_doctype, ()) for row in doc.get("channels") or [])

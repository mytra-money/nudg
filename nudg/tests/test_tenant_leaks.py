# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Cross-company leak tests on a real database.

Two companies, each with its own manager and WhatsApp account. Nothing one company's
people do may reach the other company's people or data.
"""

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from nudg import desk_api
from nudg.invitations import after_accept, prepare_nudg_invitation
from nudg.security import ensure_account_user_permission


def _user(suffix: str, label: str, *roles: str):
	with patch.object(frappe, "enqueue"):
		return frappe.get_doc(
			doctype="User",
			email=f"test-{label}-{suffix}@example.test",
			first_name=label,
			send_welcome_email=0,
			user_type="System User",
			roles=[{"role": role} for role in roles],
		).insert()


class IntegrationTestTenantLeaks(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("tenant_leak_test")
		self.addCleanup(frappe.db.rollback, save_point="tenant_leak_test")
		self.addCleanup(frappe.set_user, "Administrator")
		search_queue = patch("frappe.utils.global_search.sync_value_in_queue")
		search_queue.start()
		self.addCleanup(search_queue.stop)

		suffix = frappe.generate_hash(length=8)
		self.manager_a = _user(suffix, "manager-a", "WhatsApp Manager", "WhatsApp User")
		self.manager_b = _user(suffix, "manager-b", "WhatsApp Manager", "WhatsApp User")
		self.agent_a = _user(suffix, "agent-a", "WhatsApp User")
		self.admin_b = _user(suffix, "sysadmin-b", "WhatsApp Manager", "System Manager")

		self.company_a = self._company(f"Company A {suffix}", self.manager_a.name)
		self.company_b = self._company(f"Company B {suffix}", self.manager_b.name)
		self.account_a = self._account(f"Account A {suffix}", self.company_a, "123456789012301")
		self.account_b = self._account(f"Account B {suffix}", self.company_b, "123456789012302")
		ensure_account_user_permission(self.account_a.name, self.manager_a.name)
		ensure_account_user_permission(self.account_a.name, self.agent_a.name)
		ensure_account_user_permission(self.account_b.name, self.manager_b.name)

	def _company(self, name: str, owner: str):
		return frappe.get_doc(doctype="Nudg Company", company_name=name, owner_user=owner).insert()

	def _account(self, name: str, company, phone_id: str):
		return frappe.get_doc(
			doctype="WA Account",
			account_name=name,
			app="whatsapp",
			status="Active",
			phone_id=phone_id,
			nudg_company=company.name,
		).insert()

	# update_team_member

	def test_manager_cannot_change_a_user_of_another_company(self):
		frappe.set_user(self.manager_a.name)
		with self.assertRaises(frappe.PermissionError):
			desk_api.update_team_member(self.account_a.name, self.manager_b.name, enabled=0)
		self.assertEqual(frappe.db.get_value("User", self.manager_b.name, "enabled"), 1)

	def test_manager_cannot_reach_another_company_through_a_foreign_account(self):
		frappe.set_user(self.manager_a.name)
		with self.assertRaises(frappe.PermissionError):
			desk_api.update_team_member(self.account_b.name, self.manager_b.name, enabled=0)
		self.assertEqual(frappe.db.get_value("User", self.manager_b.name, "enabled"), 1)

	def test_manager_cannot_change_a_system_manager(self):
		ensure_account_user_permission(self.account_a.name, self.admin_b.name)
		frappe.set_user(self.manager_a.name)
		with self.assertRaises(frappe.PermissionError):
			desk_api.update_team_member(self.account_a.name, self.admin_b.name, enabled=0)
		self.assertEqual(frappe.db.get_value("User", self.admin_b.name, "enabled"), 1)

	def test_manager_cannot_change_their_own_access(self):
		frappe.set_user(self.manager_a.name)
		with self.assertRaises(frappe.PermissionError):
			desk_api.update_team_member(self.account_a.name, self.manager_a.name, role="WhatsApp User")

	def test_manager_can_change_a_member_of_their_own_team(self):
		frappe.set_user(self.manager_a.name)
		result = desk_api.update_team_member(self.account_a.name, self.agent_a.name, enabled=0)
		self.assertEqual(result["status"], "success")
		self.assertEqual(frappe.db.get_value("User", self.agent_a.name, "enabled"), 0)

	def test_team_list_only_names_people_on_that_account(self):
		frappe.set_user(self.manager_a.name)
		emails = {row["email"] for row in desk_api.list_team_members(self.account_a.name)}
		self.assertIn(self.agent_a.name, emails)
		self.assertNotIn(self.manager_b.name, emails)

	# invitations

	def _invitation(self, account: str | None, invited_by: str):
		doc = frappe._dict(
			app_name="nudg",
			nudg_role="WhatsApp User",
			roles=[],
			redirect_to_path="",
			nudg_account=account,
			invited_by=invited_by,
			name="INV-TEST",
		)
		doc.set = lambda key, value: setattr(doc, key, value)
		doc.append = lambda key, row: doc.roles.append(frappe._dict(row))
		return doc

	def test_manager_cannot_invite_onto_another_companys_account(self):
		frappe.set_user(self.manager_a.name)
		with self.assertRaises(frappe.PermissionError):
			prepare_nudg_invitation(self._invitation(self.account_b.name, self.manager_a.name))

	def test_manager_can_invite_onto_their_own_account(self):
		frappe.set_user(self.manager_a.name)
		doc = self._invitation(self.account_a.name, self.manager_a.name)
		prepare_nudg_invitation(doc)
		self.assertEqual([row.role for row in doc.roles], ["WhatsApp User"])

	def test_manager_must_name_an_account_when_inviting(self):
		frappe.set_user(self.manager_a.name)
		with self.assertRaises(frappe.ValidationError):
			prepare_nudg_invitation(self._invitation(None, self.manager_a.name))

	def test_accepting_a_forged_invitation_does_not_grant_the_foreign_account(self):
		newcomer = _user(frappe.generate_hash(length=8), "newcomer", "WhatsApp User")
		invitation = self._invitation(self.account_b.name, self.manager_a.name)
		after_accept(invitation, newcomer)
		granted = frappe.db.exists(
			"User Permission",
			{"user": newcomer.name, "allow": "WA Account", "for_value": self.account_b.name},
		)
		self.assertFalse(granted)

	def test_accepting_a_valid_invitation_grants_the_account(self):
		newcomer = _user(frappe.generate_hash(length=8), "newcomer", "WhatsApp User")
		invitation = self._invitation(self.account_a.name, self.manager_a.name)
		after_accept(invitation, newcomer)
		granted = frappe.db.exists(
			"User Permission",
			{"user": newcomer.name, "allow": "WA Account", "for_value": self.account_a.name},
		)
		self.assertTrue(granted)

	# visibility of the accounts themselves

	def test_manager_lists_only_their_own_company_accounts(self):
		frappe.set_user(self.manager_a.name)
		names = set(frappe.get_list("WA Account", pluck="name"))
		self.assertIn(self.account_a.name, names)
		self.assertNotIn(self.account_b.name, names)

	def test_manager_without_any_account_permission_sees_no_accounts(self):
		stray = _user(frappe.generate_hash(length=8), "stray", "WhatsApp Manager", "WhatsApp User")
		frappe.set_user(stray.name)
		names = set(frappe.get_list("WA Account", pluck="name"))
		self.assertNotIn(self.account_a.name, names)
		self.assertNotIn(self.account_b.name, names)

	def test_manager_cannot_open_another_companys_account(self):
		frappe.set_user(self.manager_a.name)
		self.assertFalse(frappe.has_permission("WA Account", "read", doc=self.account_b.name))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc("WA Account", self.account_b.name).check_permission("read")

	def test_desk_account_list_names_only_the_users_own_accounts(self):
		frappe.set_user(self.manager_a.name)
		names = {row["name"] for row in desk_api.list_user_accounts()}
		self.assertIn(self.account_a.name, names)
		self.assertNotIn(self.account_b.name, names)

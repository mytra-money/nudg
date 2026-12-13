# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""The company switcher narrows what a person sees; it never widens it.

The app sends the chosen company with each request. Server-side the choice only ever removes
records from what the user could already see, and a company the user has no access to is ignored.
"""

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from nudg import security
from nudg.security import (
	clear_company_caches,
	default_user_company,
	ensure_account_user_permission,
	ensure_company_user_permission,
	get_active_company,
	get_user_nudg_inboxes,
	get_user_wa_accounts,
)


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


class IntegrationTestCompanySwitcher(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("company_switcher_test")
		self.addCleanup(frappe.db.rollback, save_point="company_switcher_test")
		self.addCleanup(frappe.set_user, "Administrator")
		search_queue = patch("frappe.utils.global_search.sync_value_in_queue")
		search_queue.start()
		self.addCleanup(search_queue.stop)

		suffix = frappe.generate_hash(length=8)
		self.manager_a = _user(suffix, "manager-a", "WhatsApp Manager", "WhatsApp User")
		self.manager_b = _user(suffix, "manager-b", "WhatsApp Manager", "WhatsApp User")
		self.agent_a = _user(suffix, "agent-a", "WhatsApp User")
		self.both = _user(suffix, "both", "WhatsApp Manager", "WhatsApp User")

		self.company_a = self._company(f"Company A {suffix}", self.manager_a.name)
		self.company_b = self._company(f"Company B {suffix}", self.manager_b.name)
		self.account_a = self._account(f"Account A {suffix}", self.company_a, "223456789012301")
		self.account_a2 = self._account(f"Account A2 {suffix}", self.company_a, "223456789012303")
		self.account_b = self._account(f"Account B {suffix}", self.company_b, "223456789012302")
		self.inbox_a = self._inbox(f"Inbox A {suffix}", self.company_a)
		self.inbox_b = self._inbox(f"Inbox B {suffix}", self.company_b)

		# One account explicitly granted to the agent; nothing else.
		ensure_account_user_permission(self.account_a.name, self.agent_a.name)
		ensure_company_user_permission(self.company_a.name, self.agent_a.name)
		# One person who works for both companies.
		ensure_company_user_permission(self.company_a.name, self.both.name)
		ensure_company_user_permission(self.company_b.name, self.both.name)
		clear_company_caches()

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

	def _inbox(self, name: str, company):
		return frappe.get_doc(
			doctype="Nudg Inbox", inbox_name=name, status="Active", nudg_company=company.name
		).insert()

	def _as(self, user: str, company: str | None = None):
		frappe.set_user(user)
		patcher = patch.object(security, "_requested_company", return_value=company)
		patcher.start()
		self.addCleanup(patcher.stop)

	# the choice itself

	def test_the_choice_is_ignored_when_the_user_has_no_access_to_that_company(self):
		self._as(self.manager_a.name, self.company_b.name)
		self.assertIsNone(get_active_company())

	def test_the_choice_is_honoured_for_a_company_the_user_belongs_to(self):
		self._as(self.manager_a.name, self.company_a.name)
		self.assertEqual(get_active_company(), self.company_a.name)

	def test_no_choice_means_no_narrowing(self):
		self._as(self.both.name, None)
		self.assertIsNone(get_active_company())

	def test_new_records_belong_to_the_chosen_company(self):
		self._as(self.both.name, self.company_b.name)
		self.assertEqual(default_user_company(), self.company_b.name)

	# administrators

	def test_an_administrator_sees_every_company_until_one_is_chosen(self):
		self._as("Administrator", None)
		visible = set(get_user_wa_accounts())
		self.assertTrue({self.account_a.name, self.account_a2.name, self.account_b.name} <= visible)
		self.assertEqual(
			set(frappe.get_list("WA Account", pluck="name"))
			& {self.account_a.name, self.account_b.name},
			{self.account_a.name, self.account_b.name},
		)

	def test_an_administrator_who_chooses_a_company_sees_only_that_company(self):
		self._as("Administrator", self.company_a.name)
		visible = set(get_user_wa_accounts())
		self.assertIn(self.account_a.name, visible)
		self.assertIn(self.account_a2.name, visible)
		self.assertNotIn(self.account_b.name, visible)
		listed = set(frappe.get_list("WA Account", pluck="name"))
		self.assertNotIn(self.account_b.name, listed)
		self.assertIn(self.account_a.name, listed)

	def test_an_administrators_inboxes_follow_the_chosen_company(self):
		self._as("Administrator", self.company_b.name)
		inboxes = set(get_user_nudg_inboxes())
		self.assertIn(self.inbox_b.name, inboxes)
		self.assertNotIn(self.inbox_a.name, inboxes)
		listed = set(frappe.get_list("Nudg Inbox", pluck="name"))
		self.assertIn(self.inbox_b.name, listed)
		self.assertNotIn(self.inbox_a.name, listed)

	def test_conversations_of_the_other_company_disappear_from_the_chosen_view(self):
		conv_a = self._conversation(self.inbox_a)
		conv_b = self._conversation(self.inbox_b)
		self._as("Administrator", self.company_a.name)
		listed = set(frappe.get_list("Nudg Conversation", pluck="name"))
		self.assertIn(conv_a, listed)
		self.assertNotIn(conv_b, listed)

	def _conversation(self, inbox) -> str:
		contact = frappe.get_doc(doctype="Contact", first_name=f"V {frappe.generate_hash(length=5)}").insert(
			ignore_permissions=True
		)
		return frappe.get_doc(
			doctype="Nudg Conversation", inbox=inbox.name, contact=contact.name, source_id="vis_x", status="Open"
		).insert(ignore_permissions=True).name

	# a company's own people

	def test_a_company_manager_sees_every_number_of_their_company_without_a_per_number_grant(self):
		self._as(self.manager_a.name, None)
		visible = set(get_user_wa_accounts())
		self.assertEqual(visible, {self.account_a.name, self.account_a2.name})

	def test_a_company_manager_sees_every_inbox_of_their_company(self):
		self._as(self.manager_a.name, None)
		inboxes = set(get_user_nudg_inboxes())
		self.assertIn(self.inbox_a.name, inboxes)
		self.assertNotIn(self.inbox_b.name, inboxes)

	def test_an_agent_without_the_manager_role_keeps_only_the_numbers_they_were_given(self):
		self._as(self.agent_a.name, None)
		self.assertEqual(set(get_user_wa_accounts()), {self.account_a.name})
		self.assertNotIn(self.inbox_a.name, get_user_nudg_inboxes())

	def test_a_manager_never_sees_another_companys_numbers_whatever_they_choose(self):
		self._as(self.manager_a.name, self.company_b.name)
		visible = set(get_user_wa_accounts())
		self.assertNotIn(self.account_b.name, visible)
		self.assertEqual(visible, {self.account_a.name, self.account_a2.name})

	def test_choosing_a_company_never_gives_an_agent_more_than_they_were_given(self):
		self._as(self.agent_a.name, self.company_a.name)
		self.assertEqual(set(get_user_wa_accounts()), {self.account_a.name})

	# people who work for two companies

	def test_a_person_in_two_companies_sees_both_until_they_choose_one(self):
		self._as(self.both.name, None)
		self.assertEqual(
			set(get_user_wa_accounts()), {self.account_a.name, self.account_a2.name, self.account_b.name}
		)

	def test_a_person_in_two_companies_sees_only_the_chosen_one(self):
		self._as(self.both.name, self.company_b.name)
		self.assertEqual(set(get_user_wa_accounts()), {self.account_b.name})
		self.assertEqual({i for i in get_user_nudg_inboxes() if i in (self.inbox_a.name, self.inbox_b.name)}, {self.inbox_b.name})

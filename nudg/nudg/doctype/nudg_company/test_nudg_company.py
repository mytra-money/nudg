# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import frappe

from nudg import desk_api, security
from nudg.nudg.doctype.nudg_company.nudg_company import NudgCompany


class TestNudgCompany(unittest.TestCase):
	def _make_company(self, **kwargs):
		doc = NudgCompany.__new__(NudgCompany)
		doc.__dict__.update({"doctype": "Nudg Company", "name": kwargs.get("company_name", "Acme"), **kwargs})
		return doc

	def test_validate_strips_company_name_and_sets_owner(self):
		doc = self._make_company(company_name="  Acme Corp  ", owner_user=None)
		with patch.object(frappe, "session", MagicMock(user="alice@example.com")):
			doc.validate()
		self.assertEqual(doc.company_name, "Acme Corp")
		self.assertEqual(doc.owner_user, "alice@example.com")

	def test_validate_rejects_blank_company_name(self):
		doc = self._make_company(company_name="   ")
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_after_insert_grants_company_permission_for_non_admin(self):
		doc = self._make_company(company_name="Acme", owner_user="alice@example.com")
		with patch("nudg.security.ensure_company_user_permission") as ensure_perm:
			doc.after_insert()
		ensure_perm.assert_called_once_with("Acme", "alice@example.com")

	def test_after_insert_skips_permission_for_administrator(self):
		doc = self._make_company(company_name="Acme", owner_user="Administrator")
		with patch("nudg.security.ensure_company_user_permission") as ensure_perm:
			doc.after_insert()
		ensure_perm.assert_not_called()

	def test_on_update_and_on_trash_clear_company_caches(self):
		doc = self._make_company(company_name="Acme")
		with patch("nudg.security.clear_company_caches") as clear_caches:
			doc.on_update()
			doc.on_trash()
		self.assertEqual(clear_caches.call_count, 2)


class TestCompanySecurityAndDiagnostics(unittest.TestCase):
	def test_bind_company_on_create_sets_default_when_missing(self):
		doc = MagicMock()
		doc.meta.has_field.return_value = True
		doc.get.return_value = None
		with (
			patch.object(frappe, "session", MagicMock(user="alice@example.com")),
			patch("nudg.security.default_user_company", return_value="Acme"),
		):
			security.bind_company_on_create(doc)
		self.assertEqual(doc.nudg_company, "Acme")

	def test_bind_company_on_create_preserves_existing_company(self):
		doc = MagicMock()
		doc.meta.has_field.return_value = True
		doc.get.return_value = "ExistingCo"
		doc.nudg_company = "ExistingCo"
		with patch("nudg.security.default_user_company") as default_co:
			security.bind_company_on_create(doc)
		default_co.assert_not_called()
		self.assertEqual(doc.nudg_company, "ExistingCo")

	def test_has_company_permission_enforces_tenant_isolation(self):
		doc = MagicMock()
		doc.name = "Acme"
		doc.nudg_company = "Acme"
		doc.owner = "bob@example.com"
		doc.is_new.return_value = False
		with (
			patch("nudg.security._get_roles", return_value=["WhatsApp Manager"]),
			patch("nudg.security.get_user_companies", return_value=["OtherCo"]),
		):
			self.assertFalse(security.has_company_permission(doc, user="alice@example.com"))
			self.assertFalse(security.has_external_site_permission(doc, user="alice@example.com"))

		with (
			patch("nudg.security._get_roles", return_value=["WhatsApp Manager"]),
			patch("nudg.security.get_user_companies", return_value=["Acme"]),
		):
			self.assertTrue(security.has_company_permission(doc, user="alice@example.com"))
			self.assertTrue(security.has_external_site_permission(doc, user="alice@example.com"))

	def test_check_whatsapp_connection_denies_unauthorized_account(self):
		with (
			patch("nudg.desk_api._require_manager"),
			patch("nudg.security.get_user_wa_accounts", return_value=["WA-001"]),
			patch("frappe.get_roles", return_value=["WhatsApp Manager"]),
			patch("frappe.session", MagicMock(user="alice@example.com")),
		):
			with self.assertRaises(frappe.PermissionError):
				desk_api.check_whatsapp_connection("WA-OTHER")

	def test_check_whatsapp_connection_runs_diagnostics_for_allowed_account(self):
		with (
			patch("nudg.desk_api._require_manager"),
			patch("nudg.security.get_user_wa_accounts", return_value=["WA-001"]),
			patch("frappe.get_roles", return_value=["WhatsApp Manager"]),
			patch("frappe.session", MagicMock(user="alice@example.com")),
			patch("nudg.integrations.embedded_signup.diagnose_account", return_value={"ready": True}) as diag,
		):
			res = desk_api.check_whatsapp_connection("WA-001", retry_subscribe=1)
		self.assertEqual(res, {"ready": True})
		diag.assert_called_once_with("WA-001", retry_subscribe=True)

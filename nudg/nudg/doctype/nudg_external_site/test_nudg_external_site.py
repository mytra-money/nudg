# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from nudg import security
from nudg.services import channel_addons


def channel(doctype: str, name: str, action: str) -> frappe._dict:
	return frappe._dict(channel_doctype=doctype, channel_name=name, record_action=action)


class TestNudgExternalSite(TestCase):
	def validate_links(
		self, rows: list, company_by_channel: dict, duplicate: str | None = None, legacy: str | None = None
	):
		site = frappe._dict(name="ERP-A", nudg_company="Company A", channels=rows)
		site.is_new = lambda: True
		site.get_doc_before_save = lambda: None
		channel_doc = Mock()
		channel_doc.get.return_value = legacy

		def get_value(doctype, *args, **kwargs):
			return duplicate if doctype == "Nudg External Site Channel" else "channel-id"

		def throw(message, exc=frappe.ValidationError):
			raise exc(message)

		with (
			patch.object(channel_addons, "channel_company", side_effect=lambda d, n: company_by_channel[n]),
			patch.object(channel_addons, "frappe", SimpleNamespace(
				db=Mock(get_value=Mock(side_effect=get_value)),
				get_doc=Mock(return_value=channel_doc),
				throw=Mock(side_effect=throw),
				PermissionError=frappe.PermissionError,
				ValidationError=frappe.ValidationError,
			)),
			patch.object(channel_addons, "_", side_effect=lambda message: message),
		):
			channel_addons.validate_channel_links(site)
		return channel_doc

	def test_can_link_two_channel_types_to_one_site(self):
		doc = self.validate_links(
			[channel("WA Account", "Sales", "Lead"), channel("Nudg Inbox", "Website", "Issue")],
			{"Sales": "Company A", "Website": "Company A"},
		)
		self.assertEqual(doc.check_permission.call_count, 2)

	def test_links_cannot_cross_company(self):
		with self.assertRaises(frappe.PermissionError):
			self.validate_links([channel("Nudg Inbox", "Website", "Issue")], {"Website": "Company B"})

	def test_site_needs_one_channel(self):
		with self.assertRaises(frappe.ValidationError):
			self.validate_links([], {})

	def test_channel_cannot_be_linked_to_another_site(self):
		with self.assertRaises(frappe.ValidationError):
			self.validate_links(
				[channel("WA Account", "Sales", "Lead")], {"Sales": "Company A"}, duplicate="ERP-B"
			)

	def test_legacy_widget_link_cannot_be_overridden(self):
		with self.assertRaises(frappe.ValidationError):
			self.validate_links(
				[channel("Nudg Inbox", "Website", "Issue")], {"Website": "Company A"}, legacy="ERP-B"
			)

	def test_resolves_record_actions_per_channel(self):
		site = frappe._dict(nudg_company="Company A")
		database = Mock()
		database.get_value.return_value = None
		database.get_values.side_effect = [[("ERP-A", "Lead")], [("ERP-A", "Issue")]]
		with (
			patch.object(channel_addons, "frappe", SimpleNamespace(db=database, get_doc=Mock(return_value=site))),
			patch.object(channel_addons, "channel_company", return_value="Company A"),
		):
			self.assertEqual(channel_addons.resolve_site("WA Account", "Sales"), (site, ("Lead",)))
			self.assertEqual(channel_addons.resolve_site("Nudg Inbox", "Website"), (site, ("Issue",)))

	def test_manager_needs_access_to_every_link_to_open_raw_site_document(self):
		site = frappe._dict(nudg_company="Company A", channels=[
			channel("WA Account", "Sales", "Lead"), channel("Nudg Inbox", "Website", "Issue"),
		])
		site.is_new = lambda: False
		with (
			patch.object(security, "_get_roles", return_value=["WhatsApp Manager"]),
			patch.object(security, "get_user_companies", return_value=["Company A"]),
			patch.object(security, "get_user_wa_accounts", return_value=["Sales"]),
			patch.object(security, "get_user_nudg_inboxes", return_value=[]) as inboxes,
		):
			self.assertFalse(security.has_external_site_permission(site, user="manager@example.test"))
			inboxes.return_value = ["Website"]
			self.assertTrue(security.has_external_site_permission(site, user="manager@example.test"))

	def test_agent_with_previous_grant_cannot_list_external_sites(self):
		with patch.object(security, "_get_roles", return_value=["WhatsApp User"]):
			self.assertEqual(security.get_tenant_external_site_query("agent@example.test"), "1=0")

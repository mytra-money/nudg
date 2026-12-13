# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import frappe
from nudg.services import campaigns


class TestCampaignParity(unittest.TestCase):
	"""Comprehensive unit and integration test suite for Campaign Parity & Analytics."""

	def setUp(self):
		super().setUp()
		self.mock_db = MagicMock()
		context = patch.multiple(
			frappe.local,
			flags=frappe._dict(mute_messages=True, in_test=True),
			session=frappe._dict(user="Administrator"),
			db=self.mock_db,
		)
		context.start()
		self.addCleanup(context.stop)

	def test_build_template_body_components_array(self):
		"""Positional array JSON converts to Meta text parameter components."""
		raw = '["Alice", "ORD-101", "$50.00"]'
		comps = campaigns.build_template_body_components(raw)
		self.assertIsNotNone(comps)
		self.assertEqual(len(comps), 1)
		self.assertEqual(comps[0]["type"], "body")
		params = comps[0]["parameters"]
		self.assertEqual(len(params), 3)
		self.assertEqual(params[0], {"type": "text", "text": "Alice"})
		self.assertEqual(params[1], {"type": "text", "text": "ORD-101"})
		self.assertEqual(params[2], {"type": "text", "text": "$50.00"})

	def test_build_template_body_components_positional_dict(self):
		"""Dict with numeric keys or {{n}} converts into ordered parameters."""
		raw = '{"2": "ORD-101", "1": "Alice"}'
		comps = campaigns.build_template_body_components(raw)
		params = comps[0]["parameters"]
		self.assertEqual(params[0]["text"], "Alice")
		self.assertEqual(params[1]["text"], "ORD-101")

		raw_curlies = '{"{{2}}": "ORD-101", "{{1}}": "Alice"}'
		comps_curlies = campaigns.build_template_body_components(raw_curlies)
		params_curlies = comps_curlies[0]["parameters"]
		self.assertEqual(params_curlies[0]["text"], "Alice")
		self.assertEqual(params_curlies[1]["text"], "ORD-101")

	def test_build_template_body_components_named_dict(self):
		"""Dict with named parameters retains parameter_name."""
		raw = '{"customer_name": "Alice", "order_id": "ORD-101"}'
		comps = campaigns.build_template_body_components(raw)
		params = comps[0]["parameters"]
		self.assertEqual(params[0]["parameter_name"], "customer_name")
		self.assertEqual(params[0]["text"], "Alice")
		self.assertEqual(params[1]["parameter_name"], "order_id")
		self.assertEqual(params[1]["text"], "ORD-101")

	def test_check_recipient_consent_opted_out(self):
		"""Consent check returns False for opted-out contact."""
		self.mock_db.exists.return_value = True
		self.mock_db.get_value.return_value = frappe._dict(status="Active", consent_status="Opted-Out")
		allowed = campaigns.check_recipient_consent(profile="contact_opted_out", account="WA-1")
		self.assertFalse(allowed)

	def test_check_recipient_consent_active(self):
		"""Consent check returns True for active subscribed contact."""
		self.mock_db.exists.return_value = True
		self.mock_db.get_value.return_value = frappe._dict(status="Active", consent_status="Opted-In")
		allowed = campaigns.check_recipient_consent(profile="contact_opted_in", account="WA-1")
		self.assertTrue(allowed)

	def test_check_recipient_consent_rejects_pending_and_mismatched_recipient(self):
		self.mock_db.has_column.return_value = True
		self.mock_db.get_value.return_value = frappe._dict(
			phone_number="+15551112222", status="Active", consent_status="Pending"
		)
		self.assertFalse(campaigns.check_recipient_consent(profile="CONTACT-A", account="WA-1"))
		self.mock_db.get_value.return_value.consent_status = "Opted-In"
		self.assertFalse(campaigns.check_recipient_consent("CONTACT-A", "+15556667777", "WA-1"))
		self.assertEqual(self.mock_db.get_value.call_args.args[1], {"name": "CONTACT-A", "whatsapp_account": "WA-1"})

	def test_scheduled_campaign_runner_uses_whatsapp_campaign(self):
		"""The minute job creates bulk messages from WhatsApp Campaign, not UTM Campaign."""
		with patch("nudg.services.campaign_schedules.send_due_campaign_schedules", return_value=["BULK-1"]) as mock_send:
			executed = campaigns.check_and_run_scheduled_campaigns(now=False)
		self.assertEqual(executed, ["BULK-1"])
		mock_send.assert_called_once_with()

	def test_scheduled_campaign_checks_consent_for_the_sending_account(self):
		from nudg.services.campaign_schedules import create_bulk_from_whatsapp_campaign

		eligible = "+15551112222"
		pending = "+15553334444"
		recipients = [{"mobile_number": eligible}, {"mobile_number": pending}]
		schedule = frappe._dict(name="SCHED-1", whatsapp_account="WA-1", recipients=recipients)
		step = frappe._dict(name="STEP-1", whatsapp_template="APPROVED")
		bulk = MagicMock()
		bulk.name = "BULK-1"
		with (
			patch("frappe.get_doc", return_value=bulk) as make_bulk,
			patch("nudg.services.display_titles.template_titles", return_value={"APPROVED": "Test template"}),
			patch.object(
				campaigns,
				"check_recipient_consent",
				side_effect=lambda *, phone_number, account: account == "WA-1" and phone_number == eligible,
			),
		):
			self.assertEqual(create_bulk_from_whatsapp_campaign(schedule, None, step), "BULK-1")

		payload = make_bulk.call_args.args[0]
		self.assertEqual(payload["whatsapp_account"], "WA-1")
		self.assertEqual([row["mobile_number"] for row in payload["recipients"]], [eligible])
		bulk.submit.assert_called_once_with()

	def test_bulk_counts_a_failed_provider_attempt_as_failed(self):
		from nudg.services import bulk

		doc = frappe._dict(name="BULK-1", whatsapp_account="WA-1", template="APPROVED")
		self.mock_db.get_value.side_effect = [
			frappe._dict(status="Approved", whatsapp_account="WA-1"),
			"Failed",
		]
		with (
			patch("frappe.get_doc", return_value=doc),
			patch.object(bulk, "_already_attempted", return_value=False),
			patch.object(bulk, "_mark_attempted"),
			patch.object(bulk, "check_recipient_consent", return_value=True),
			patch.object(bulk, "_bump") as bump,
			patch.object(bulk, "_finish"),
			patch("nudg.integrations.whatsapp.adapter.send_template", return_value="MSG-FAILED"),
		):
			bulk.send_one("BULK-1", {"mobile_number": "+15551112222"})
		bump.assert_called_once_with("BULK-1", "failed_count")

	def test_recalculate_campaign_funnel_counts(self):
		"""Funnel aggregation correctly tallies Sent, Delivered, Read, and Failed."""
		mock_counts = [{
			"sent_count": 10,
			"delivered_count": 8,
			"read_count": 5,
			"failed_count": 2,
		}]
		self.mock_db.sql.return_value = mock_counts
		with patch.object(self.mock_db, "has_column", return_value=True):
			res = campaigns.recalculate_campaign_funnel_counts("CAMP-TEST")
			self.assertEqual(res["sent_count"], 10)
			self.assertEqual(res["delivered_count"], 8)
			self.assertEqual(res["read_count"], 5)
			self.assertEqual(res["failed_count"], 2)
			self.mock_db.set_value.assert_called_once()

	def test_update_campaign_recipient_status_precedence(self):
		"""Status cannot regress from Read to Delivered or Sent."""
		mock_row = [{"name": "row-1", "parent": "CAMP-TEST", "status": "Read"}]
		self.mock_db.sql.return_value = mock_row
		updated = campaigns.update_campaign_recipient_status("wamid.123", "delivered")
		self.assertFalse(updated)
		self.mock_db.set_value.assert_not_called()

	@patch("nudg.services.campaigns.check_recipient_consent")
	@patch("nudg.services.campaigns.get_connector")
	@patch("nudg.integrations.whatsapp.adapter.send_template")
	def test_run_campaign_pre_send_suppression_and_interpolation(
		self, mock_adapter_send, mock_get_connector, mock_consent
	):
		"""Opted-out recipient is skipped with status 'Skipped: Opted Out' and active recipient is sent."""
		mock_consent.side_effect = lambda prof, phone, account: False if prof == "opted_out_user" else True
		mock_adapter_send.return_value = "MSG-001"
		mock_get_connector.return_value = None

		doc = frappe._dict({
			"name": "CAMP-TEST-1",
			"whatsapp_status": "Draft",
			"status": "Draft",
			"whatsapp_template": "promo_deal",
			"template": "promo_deal",
			"whatsapp_account": "WA-ACC-1",
			"whatsapp_sent_count": 0,
			"whatsapp_failed_count": 0,
			"whatsapp_delivered_count": 0,
			"whatsapp_read_count": 0,
			"whatsapp_last_error": None,
			"whatsapp_recipients": [
				frappe._dict({
					"name": "r1",
					"profile": "opted_out_user",
					"phone_number": "+1234567890",
					"status": "Pending",
					"variables_json": '["10%"]',
					"message": None,
					"error_message": None,
				}),
				frappe._dict({
					"name": "r2",
					"profile": "active_user",
					"phone_number": "+1987654321",
					"status": "Pending",
					"variables_json": '["20%"]',
					"message": None,
					"error_message": None,
				}),
			],
			"save": MagicMock(),
		})

		self.mock_db.get_value.return_value = frappe._dict(status="Approved", whatsapp_account="WA-ACC-1", language="en")
		with patch("frappe.get_doc", return_value=doc), \
		     patch("frappe.has_permission", return_value=True), \
		     patch("nudg.services.campaigns.recalculate_campaign_funnel_counts"):
			res = campaigns.run_campaign("CAMP-TEST-1")

			self.assertEqual(doc.whatsapp_recipients[0].status, "Skipped: Opted Out")
			self.assertIn("no active WhatsApp opt-in", doc.whatsapp_recipients[0].error_message)

			self.assertEqual(doc.whatsapp_recipients[1].status, "Sent")
			self.assertEqual(doc.whatsapp_recipients[1].message, "MSG-001")
			mock_adapter_send.assert_called_once()
			self.assertEqual(mock_adapter_send.call_args[1]["components"], [{"type": "body", "parameters": [{"type": "text", "text": "20%"}]}])

	@patch("nudg.services.campaigns.check_recipient_consent", return_value=True)
	@patch("nudg.services.campaigns.get_connector")
	def test_run_campaign_variables_survive_self_hosted_send(self, mock_get_connector, _mock_consent):
		"""A recipient variables_json reaches the official send, including language."""
		from nudg.integrations.connector.self_hosted import SelfHostedFrappeConnector

		connector = SelfHostedFrappeConnector()
		mock_get_connector.return_value = connector
		message = MagicMock()
		message.message_id = "wamid.1"
		message.name = "MSG-001"
		message.status = "Sent"
		doc = frappe._dict({
			"name": "CAMP-VARS",
			"whatsapp_status": "Draft",
			"status": "Draft",
			"whatsapp_template": "promo_deal",
			"template": "promo_deal",
			"whatsapp_account": "WA-ACC-1",
			"whatsapp_sent_count": 0,
			"whatsapp_failed_count": 0,
			"whatsapp_delivered_count": 0,
			"whatsapp_read_count": 0,
			"whatsapp_last_error": None,
			"whatsapp_recipients": [
				frappe._dict({
					"name": "r1",
					"profile": "active_user",
					"phone_number": "+1987654321",
					"status": "Pending",
					"variables_json": '["20%"]',
					"message": None,
					"error_message": None,
				}),
			],
			"save": MagicMock(),
		})

		def fake_get_doc(*args, **kwargs):
			if args and args[0] == "WA Message":
				return message
			return doc

		self.mock_db.get_value.return_value = frappe._dict(status="Approved", whatsapp_account="WA-ACC-1", language="en")
		with patch("nudg.integrations.whatsapp.adapter.is_installed", return_value=True), \
		     patch("nudg.integrations.whatsapp.adapter.send_template", return_value="MSG-001") as mock_send, \
		     patch("frappe.get_doc", side_effect=fake_get_doc), \
		     patch("frappe.has_permission", return_value=True), \
		     patch("nudg.services.campaigns.recalculate_campaign_funnel_counts"):
			campaigns.run_campaign("CAMP-VARS")

		self.assertEqual(doc.whatsapp_recipients[0].status, "Sent")
		mock_send.assert_called_once()
		self.assertEqual(mock_send.call_args.kwargs["template"], "promo_deal")
		self.assertEqual(mock_send.call_args.kwargs["to"], "+1987654321")
		self.assertEqual(mock_send.call_args.kwargs["language_code"], "en")
		self.assertEqual(
			mock_send.call_args.kwargs["components"],
			[{"type": "body", "parameters": [{"type": "text", "text": "20%"}]}],
		)


if __name__ == "__main__":
	unittest.main()

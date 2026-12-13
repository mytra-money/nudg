# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe

from nudg.nudg.doctype.nudg_inbox.nudg_inbox import NudgInbox
from nudg.services.widget_handoff import destination_number
from nudg.widget_api import _is_widget_service_origin, _sanitize_message, _sign_session, _verify_session


class FakeInbox(SimpleNamespace):
	def get_password(self, field: str) -> str:
		return self._secret


class TestWidgetSecurity(unittest.TestCase):
	def test_session_token_roundtrip_and_tamper_rejection(self):
		inbox_a = FakeInbox(name="INBOX-A", _secret="secret-a")
		inbox_b = FakeInbox(name="INBOX-B", _secret="secret-b")

		token = _sign_session(inbox_a, "vis_123")
		self.assertEqual(_verify_session(inbox_a, token), "vis_123")

		# Tampered signature or wrong inbox must fail
		self.assertIsNone(_verify_session(inbox_a, token + "x"))
		self.assertIsNone(_verify_session(inbox_b, token))
		self.assertIsNone(_verify_session(inbox_a, "invalid"))

	def test_allowed_origins_check(self):
		inbox = NudgInbox.__new__(NudgInbox)
		inbox.allowed_domains = "acme.com\nhttps://app.example.org"
		self.assertTrue(inbox.allows_origin("https://acme.com"))
		self.assertTrue(inbox.allows_origin("https://shop.acme.com"))
		self.assertTrue(inbox.allows_origin("https://app.example.org"))
		self.assertFalse(inbox.allows_origin("https://evil.com"))
		self.assertFalse(inbox.allows_origin(None))

	def test_handoff_requires_active_display_number_in_widget_company(self):
		row = {"nudg_company": "Company A", "status": "Active", "display_phone_number": "+1 (202) 555-0142"}
		self.assertEqual(destination_number(row, "Company A"), "12025550142")
		self.assertEqual(destination_number(row, "Company B"), "")
		self.assertEqual(destination_number({**row, "nudg_company": None}, None), "")
		self.assertEqual(destination_number({**row, "disabled": 1}, "Company A"), "")
		self.assertEqual(destination_number({**row, "display_phone_number": "not a number"}, "Company A"), "")

	def test_frame_policy_uses_configured_domain_without_injecting_directives(self):
		inbox = NudgInbox.__new__(NudgInbox)
		inbox.allowed_domains = "https://demo.example.org/path\nexample.com; frame-src *"
		self.assertEqual(inbox.frame_ancestors(), "frame-ancestors 'self' demo.example.org:* *.demo.example.org:*")

	def test_widget_service_origin_requires_matching_scheme_and_host(self):
		request = SimpleNamespace(scheme="https", host="example.org:8443")
		with patch.object(frappe, "local", SimpleNamespace(request=request)):
			self.assertTrue(_is_widget_service_origin("https://example.org:8443"))
			self.assertFalse(_is_widget_service_origin("http://example.org:8443"))
			self.assertFalse(_is_widget_service_origin("https://example.org"))
			self.assertFalse(_is_widget_service_origin("https://[invalid"))

	def test_identified_sessions_require_verified_claim(self):
		inbox = FakeInbox(name="INBOX-A", _secret="local-test-secret")
		legacy = _sign_session(inbox, "customer@example.test")
		verified = _sign_session(inbox, "customer@example.test", verified=True)
		self.assertIsNone(_verify_session(inbox, legacy))
		self.assertEqual(_verify_session(inbox, verified), "customer@example.test")

	def test_public_config_redacts_secrets(self):
		inbox = NudgInbox.__new__(NudgInbox)
		inbox.inbox_name = "Support"
		inbox.welcome_title = "Support"
		inbox.welcome_tagline = "Hi"
		inbox.widget_color = "#16a34a"
		inbox.pre_chat_enabled = 1
		inbox.whatsapp_fallback_account = None
		inbox.hmac_secret = "super-secret"

		cfg = inbox.to_public_config()
		self.assertNotIn("hmac_secret", cfg)
		self.assertNotIn("members", cfg)
		self.assertEqual(cfg["inbox_name"], "Support")

	def test_sanitize_message_strips_internal_fields(self):
		msg = _sanitize_message({
			"name": "COMM-1",
			"content": "Hello",
			"sent_or_received": "Sent",
			"sender_full_name": "Agent",
			"sender": "agent@internal.com",
			"private_note": "secret",
		})
		self.assertNotIn("sender", msg)
		self.assertNotIn("private_note", msg)
		self.assertEqual(msg["content"], "Hello")

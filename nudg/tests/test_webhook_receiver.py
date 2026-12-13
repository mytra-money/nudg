# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from unittest.mock import MagicMock, patch

import frappe
from werkzeug.wrappers import Response

from nudg.hooks import override_whitelisted_methods
from nudg.integrations import webhook


class TestWebhookReceiver(unittest.TestCase):
	"""Unit tests verifying webhook GET challenge verification and POST HMAC ingestion."""

	def setUp(self):
		super().setUp()
		self._saved = {}
		for name in ("flags", "session", "db", "request", "form_dict", "response", "lang"):
			self._saved[name] = getattr(frappe.local, name, None)
		self._saved_cache = getattr(frappe, "cache", None)

		frappe.local.flags = frappe._dict(mute_messages=True, in_test=True)
		frappe.local.session = frappe._dict(user="Guest", data=frappe._dict())
		frappe.local.lang = "en"
		frappe.local.db = MagicMock()
		frappe.local.response = frappe._dict()
		frappe.local.form_dict = frappe._dict()

		frappe.cache = MagicMock()
		frappe.cache.hget.return_value = {}

		# Default mock request
		self.mock_request = MagicMock()
		self.mock_request.method = "GET"
		self.mock_request.args = {}
		self.mock_request.get_data.return_value = b""
		self.mock_request.get_data.side_effect = lambda *, as_text=False: (
			self.mock_request.get_data.return_value.decode() if as_text else self.mock_request.get_data.return_value
		)
		frappe.local.request = self.mock_request

	def tearDown(self):
		frappe.cache = self._saved_cache
		for name in ("flags", "session", "db", "request", "form_dict", "response", "lang"):
			val = self._saved.get(name)
			if val is not None:
				setattr(frappe.local, name, val)
			else:
				try:
					delattr(frappe.local, name)
				except AttributeError:
					pass
		super().tearDown()

	# -------------------------------------------------------------------------
	# 1. GET Challenge Verification Tests
	# -------------------------------------------------------------------------

	def test_get_challenge_verification_success(self):
		"""GET with valid hub.mode and verify_token returns raw challenge text/plain."""
		frappe.local.form_dict = frappe._dict({
			"hub.mode": "subscribe",
			"hub.verify_token": "correct_token_123",
			"hub.challenge": "1155993388",
		})
		frappe.local.request.method = "GET"

		frappe.db.exists.side_effect = lambda dt, filters=None: dt in ("DocType", "WA Settings")
		frappe.db.get_single_value.return_value = "correct_token_123"

		with (
			patch("frappe.get_single", return_value={"webhook_verify_token": "correct_token_123"}),
			patch("whatsapp.whatsapp.webhook.log"),
		):
			resp = webhook.handler()
		self.assertIsInstance(resp, Response)
		self.assertEqual(resp.status_code, 200)
		self.assertEqual(resp.mimetype, "text/plain")
		self.assertEqual(resp.get_data(as_text=True), "1155993388")

	def test_get_challenge_verification_token_mismatch(self):
		"""GET with incorrect verify token returns 403."""
		frappe.local.form_dict = frappe._dict({
			"hub.mode": "subscribe",
			"hub.verify_token": "wrong_token",
			"hub.challenge": "1155993388",
		})
		frappe.local.request.method = "GET"

		frappe.db.exists.return_value = True
		frappe.db.get_value.return_value = None  # No channel matches
		frappe.db.get_single_value.return_value = "correct_token_123"

		with (
			patch("frappe.get_single", return_value={"webhook_verify_token": "correct_token_123"}),
			patch("whatsapp.whatsapp.webhook.log"),
		):
			resp = webhook.handler()
		self.assertIsInstance(resp, Response)
		self.assertEqual(resp.status_code, 403)
		self.assertIn("mismatch", resp.get_data(as_text=True))

	def test_get_challenge_invalid_mode(self):
		"""GET with invalid mode returns 403."""
		frappe.local.form_dict = frappe._dict({
			"hub.mode": "invalid_mode",
			"hub.verify_token": "correct_token_123",
			"hub.challenge": "1155993388",
		})
		frappe.local.request.method = "GET"

		with (
			patch("frappe.get_single", return_value={"webhook_verify_token": "correct_token_123"}),
			patch("whatsapp.whatsapp.webhook.log"),
		):
			resp = webhook.handler()
		self.assertIsInstance(resp, Response)
		self.assertEqual(resp.status_code, 403)

	def test_post_without_configured_secret_is_rejected_before_dispatch(self):
		self.mock_request.method = "POST"
		frappe.db.get_single_value.return_value = ""
		with patch("nudg.integrations.coexistence.consume") as consume:
			with self.assertRaises(frappe.AuthenticationError):
				webhook.handler()
		consume.assert_not_called()

	def test_masked_webhook_secret_cannot_be_used_as_plaintext(self):
		self.mock_request.method = "POST"
		frappe.db.get_single_value.return_value = "********"
		with (
			patch.object(frappe, "get_meta", side_effect=RuntimeError("metadata unavailable")),
			patch.object(webhook, "verify_webhook_signature") as verify,
			self.assertRaises(frappe.AuthenticationError),
		):
			webhook.handler()
		verify.assert_not_called()

	def test_both_public_routes_require_a_signature_before_dispatch(self):
		self.mock_request.method = "POST"
		overrides = {route: [target] for route, target in override_whitelisted_methods.items()}
		with (
			patch.object(frappe, "get_hooks", return_value=overrides),
			patch.object(webhook, "_read_webhook_secret", return_value="test-secret"),
			patch.object(frappe, "get_request_header", return_value=""),
			patch("nudg.integrations.site_store.ingest") as ingest,
		):
			for route in ("nudg.integrations.webhook.handler", "whatsapp.whatsapp.webhook.handler"):
				with self.subTest(route=route), self.assertRaises(frappe.AuthenticationError):
					frappe.get_attr(frappe.override_whitelisted_method(route))()
		ingest.assert_not_called()

	def test_post_bad_signature_is_rejected_before_dispatch(self):
		self.mock_request.method = "POST"
		frappe.db.get_single_value.return_value = "test-secret"
		self.mock_request.get_data.return_value = b'{"entry": []}'
		with patch("frappe.get_request_header", return_value="sha256=invalid"), \
			patch("nudg.integrations.coexistence.consume") as consume:
			with self.assertRaises(frappe.AuthenticationError):
				webhook.handler()
		consume.assert_not_called()

	def test_valid_signed_payload_preserves_raw_data_and_delegates(self):
		payload = {"entry": [{"changes": [{"field": "messages", "value": {"messages": [{"id": "m1"}]}}]}]}
		raw = json.dumps(payload).encode("utf-8")
		frappe.db.get_single_value.return_value = "test-secret"
		self.mock_request.method = "POST"
		self.mock_request.get_data.return_value = raw
		signature = "sha256=" + hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()
		with patch("frappe.get_request_header", return_value=signature), \
			patch("nudg.integrations.site_store.account_for_phone", return_value=None), \
			patch("whatsapp.whatsapp.webhook._handle_messages") as official:
			self.assertEqual(webhook.handler(), "ok")
		self.assertEqual(frappe.flags.nudg_webhook_payload, payload)
		official.assert_called_once_with(payload["entry"][0]["changes"][0]["value"])

	def test_dispatch_error_propagates_for_retry(self):
		self.mock_request.method = "POST"
		self.mock_request.get_data.return_value = b'{"entry": []}'
		with patch.object(webhook, "_verify_meta_signature"), \
			patch("nudg.integrations.site_store.ingest", side_effect=RuntimeError("storage unavailable")):
			with self.assertRaisesRegex(RuntimeError, "storage unavailable"):
				webhook.handler()


class TestWebhookSecretSource(unittest.TestCase):
	"""The signing key comes from WA Settings first, then from the Embedded Signup app secret."""

	def test_explicit_wa_settings_secret_wins(self):
		with (
			patch.object(webhook, "_wa_settings_secret", return_value="explicit"),
			patch.object(webhook, "_signup_app_secret", return_value="signup") as signup,
		):
			self.assertEqual(webhook._read_webhook_secret(), "explicit")
		signup.assert_not_called()

	def test_signup_app_secret_is_used_when_no_explicit_secret(self):
		with (
			patch.object(webhook, "_wa_settings_secret", return_value=""),
			patch.object(webhook, "_signup_app_secret", return_value="signup"),
		):
			self.assertEqual(webhook._read_webhook_secret(), "signup")

	def test_no_secret_anywhere_stays_empty(self):
		with (
			patch.object(webhook, "_wa_settings_secret", return_value=""),
			patch.object(webhook, "_signup_app_secret", return_value=""),
		):
			self.assertEqual(webhook._read_webhook_secret(), "")

	def test_unreadable_signup_settings_do_not_break_verification(self):
		with patch(
			"frappe.utils.password.get_decrypted_password", side_effect=RuntimeError("no table")
		):
			self.assertEqual(webhook._signup_app_secret(), "")

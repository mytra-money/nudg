# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import frappe

from nudg.integrations import embedded_signup
from nudg.nudg.doctype.wa_signup_settings.wa_signup_settings import WASignupSettings
from nudg.patches.v1_0.restrict_site_and_retired_settings import execute


class TestSiteSettings(unittest.TestCase):
	def test_enabled_signup_requires_well_formed_meta_configuration(self):
		doc = WASignupSettings.__new__(WASignupSettings)
		doc.enabled = 1
		values = {"app_id": "123", "config_id": "456", "graph_api_version": "v26.0"}
		for field in values:
			with self.subTest(field=field):
				doc.__dict__.update(values)
				setattr(doc, field, "invalid")
				with self.assertRaises(frappe.ValidationError):
					doc.validate()
		doc.__dict__.update(values)
		doc.validate()

	def test_restriction_migration_revokes_legacy_document_shares(self):
		with patch.object(frappe.db, "delete") as delete, patch.object(frappe, "clear_cache"):
			execute()

		for doctype in ("WA Settings", "WA Signup Settings", "WA AI Context"):
			with self.subTest(doctype=doctype):
				delete.assert_any_call("DocShare", {"share_doctype": doctype})


class TestEmbeddedSignup(unittest.TestCase):
	def test_redact_hides_token_and_code(self):
		raw = "failed EAAB1234567890 code=abcDEF123"
		cleaned = embedded_signup.redact(raw)
		self.assertNotIn("EAAB1234567890", cleaned)
		self.assertNotIn("abcDEF123", cleaned)
		self.assertIn("EAA[REDACTED]", cleaned)
		self.assertIn("code=[REDACTED]", cleaned)

	def test_user_message_hides_the_graph_sentence(self):
		raw = (
			"Unsupported post request. Object with ID '2436551013419081' does not exist, "
			"cannot be loaded due to missing permissions"
		)
		message = embedded_signup.user_message(raw)
		self.assertNotIn("2436551013419081", message)
		self.assertNotIn("graph", message.lower())
		self.assertIn("permissions", message.lower())

	def test_user_message_for_paid_message_account(self):
		raw = (
			"(#10) Viewer cannot access Paid Message Account 535953692935343 "
			"on POST .../messages"
		)
		message = embedded_signup.user_message(raw)
		self.assertIn("payment", message.lower())
		self.assertNotIn("535953692935343", message)

	def test_user_message_for_payment_method_text(self):
		message = embedded_signup.user_message("Add a valid payment method to your account")
		self.assertEqual(message, embedded_signup.payment_user_message())

	def test_display_meta_phone_status_mapping(self):
		self.assertEqual(embedded_signup.display_meta_phone_status("CONNECTED"), "CONNECTED")
		self.assertEqual(embedded_signup.display_meta_phone_status("PENDING"), "DISCONNECTED")
		self.assertEqual(
			embedded_signup.display_meta_phone_status("CONNECTED", "NOT_VERIFIED"),
			"UNVERIFIED",
		)

	def test_redact_hides_query_access_token(self):
		cleaned = embedded_signup.redact("failed access_token=EAABsupersecret")
		self.assertNotIn("EAABsupersecret", cleaned)
		self.assertIn("access_token=[REDACTED]", cleaned)

	@patch("nudg.integrations.embedded_signup.requests.request")
	def test_permission_error_retries_with_query_token(self, request):
		denied = MagicMock(status_code=400)
		denied.text = "denied"
		denied.json.return_value = {
			"error": {"message": "Unsupported post request. Object does not exist, missing permissions"}
		}
		ok = MagicMock(status_code=200)
		ok.json.return_value = {"success": True}
		request.side_effect = [denied, ok]
		result = embedded_signup._graph(
			"POST",
			"https://graph.facebook.com/v23.0/1/subscribed_apps",
			token="EAABCustomerToken",
		)
		self.assertEqual(result, {"success": True})
		self.assertEqual(request.call_args_list[1].kwargs["params"]["access_token"], "EAABCustomerToken")
		self.assertNotIn("Authorization", request.call_args_list[1].kwargs["headers"])

	def test_mobile_title_uses_the_number(self):
		self.assertEqual(embedded_signup._mobile_title("+1 555-010-6909"), "+15550106909")
		self.assertEqual(embedded_signup._mobile_title("15550106909"), "15550106909")
		self.assertEqual(embedded_signup._mobile_title(""), "")

	def test_pin_is_six_digits(self):
		pin = embedded_signup.make_pin()
		self.assertEqual(len(pin), 6)
		self.assertTrue(pin.isdigit())

	@patch("nudg.integrations.embedded_signup.requests.request")
	def test_exchange_code_returns_token(self, request):
		response = MagicMock(status_code=200)
		response.json.return_value = {"access_token": "EAABCustomerToken"}
		request.return_value = response
		token = embedded_signup.exchange_code("752752485429112", "secret", "one-time", "v23.0")
		self.assertEqual(token, "EAABCustomerToken")
		params = request.call_args.kwargs["params"]
		self.assertEqual(params["code"], "one-time")
		self.assertNotIn("access_token", params)

	@patch("nudg.integrations.embedded_signup.requests.request")
	def test_graph_error_does_not_include_the_code(self, request):
		response = MagicMock(status_code=400)
		response.text = "bad code=supersecret"
		response.json.return_value = {"error": {"message": "Invalid code=supersecret"}}
		request.return_value = response
		with self.assertRaises(embedded_signup.EmbeddedSignupError) as caught:
			embedded_signup.exchange_code("1", "secret", "supersecret", "v23.0")
		self.assertNotIn("supersecret", str(caught.exception))

	@patch("nudg.integrations.embedded_signup.frappe.throw", side_effect=frappe.ValidationError("missing"))
	def test_complete_signup_rejects_a_missing_code(self, _throw):
		with self.assertRaises(frappe.ValidationError):
			embedded_signup.complete_signup("")

	@patch("nudg.integrations.embedded_signup.requests.request")
	def test_check_waba_payment_method_true_without_payment_error(self, request):
		response = MagicMock(status_code=200)
		response.json.return_value = {
			"health_status": {
				"can_send_message": "AVAILABLE",
				"entities": [{"entity_type": "WABA", "can_send_message": "AVAILABLE", "errors": []}],
			}
		}
		request.return_value = response
		self.assertTrue(embedded_signup.check_waba_payment_method("100", "token", "v23.0"))

	@patch("nudg.integrations.embedded_signup.requests.request")
	def test_check_waba_payment_method_false_on_payment_error(self, request):
		response = MagicMock(status_code=200)
		response.json.return_value = {
			"health_status": {
				"entities": [
					{
						"entity_type": "WABA",
						"errors": [
							{
								"error_description": "No valid payment method on file",
								"possible_solution": "Add a valid payment method to your account",
							}
						],
					}
				]
			}
		}
		request.return_value = response
		self.assertFalse(embedded_signup.check_waba_payment_method("100", "token", "v23.0"))

	@patch("nudg.integrations.embedded_signup.requests.request")
	def test_check_waba_payment_method_true_without_waba_entity(self, request):
		response = MagicMock(status_code=200)
		response.json.return_value = {"health_status": {"entities": []}}
		request.return_value = response
		self.assertTrue(embedded_signup.check_waba_payment_method("100", "token", "v23.0"))

	@patch("nudg.integrations.embedded_signup.register_phone")
	@patch("nudg.integrations.embedded_signup.subscribe_app")
	def test_finish_cloud_subscribes_messaging_account_id(self, subscribe, register):
		subscribed, registered, warnings = embedded_signup._finish_cloud(
			"555000111", "200", "token", "123456", "v23.0", skip_register=False
		)
		self.assertTrue(subscribed)
		self.assertTrue(registered)
		self.assertEqual(warnings, [])
		subscribe.assert_called_once_with("555000111", "token", "v23.0")
		register.assert_called_once()

	@patch("nudg.integrations.embedded_signup._upsert_account", return_value="ACC-1")
	@patch("nudg.integrations.embedded_signup.check_waba_payment_method", return_value=True)
	@patch("nudg.integrations.embedded_signup._finish_cloud", return_value=(True, True, []))
	@patch(
		"nudg.integrations.embedded_signup._phone_mode",
		return_value={
			"is_on_biz_app": False,
			"platform_type": "CLOUD_API",
			"display_phone_number": "+1 555-0100",
			"status": "CONNECTED",
			"code_verification_status": "VERIFIED",
		},
	)
	@patch("nudg.integrations.embedded_signup.exchange_code", return_value="EAABToken")
	@patch(
		"nudg.integrations.embedded_signup._require_settings",
		return_value={
			"app_id": "1",
			"config_id": "2",
			"app_secret": "secret",
			"graph_api_version": "v23.0",
		},
	)
	def test_complete_signup_prefers_messaging_account_id(
		self, _settings, _exchange, _phone, finish, payment, upsert
	):
		with patch.object(embedded_signup.frappe.db, "get_value", side_effect=lambda *args: (
			None if args[:1] == ("WA Account",) else "+15550100"
		)):
			result = embedded_signup.complete_signup(
				"code",
				waba_id="100",
				phone_number_id="200",
				messaging_account_id="555000111",
				business_app=0,
			)
		finish.assert_called_once()
		self.assertEqual(finish.call_args.args[0], "555000111")
		self.assertFalse(finish.call_args.kwargs.get("skip_register"))
		payment.assert_called_once_with("555000111", "EAABToken", "v23.0")
		upsert_kwargs = upsert.call_args.kwargs
		self.assertEqual(upsert_kwargs["business_id"], "555000111")
		self.assertEqual(upsert_kwargs["messaging_account_id"], "555000111")
		self.assertEqual(upsert_kwargs["meta_phone_status"], "CONNECTED")
		self.assertTrue(upsert_kwargs["payment_ok"])
		self.assertFalse(result["coexistence"])
		self.assertEqual(result["messaging_account_id"], "555000111")

	@patch("nudg.integrations.coexistence.start_sync", return_value=[])
	@patch("nudg.integrations.embedded_signup._upsert_account", return_value="ACC-1")
	@patch("nudg.integrations.embedded_signup.check_waba_payment_method", return_value=False)
	@patch("nudg.integrations.embedded_signup._finish_cloud", return_value=(True, True, []))
	@patch(
		"nudg.integrations.embedded_signup._phone_mode",
		return_value={
			"is_on_biz_app": True,
			"platform_type": "CLOUD_API",
			"display_phone_number": "+15550100",
			"status": "CONNECTED",
			"code_verification_status": "VERIFIED",
		},
	)
	@patch("nudg.integrations.embedded_signup.exchange_code", return_value="EAABToken")
	@patch(
		"nudg.integrations.embedded_signup._require_settings",
		return_value={
			"app_id": "1",
			"config_id": "2",
			"app_secret": "secret",
			"graph_api_version": "v23.0",
		},
	)
	def test_complete_signup_cloud_default_still_skips_register_on_biz_app(
		self, _settings, _exchange, _phone, finish, payment, upsert, _sync
	):
		with patch.object(embedded_signup.frappe.db, "get_value", side_effect=lambda *args: (
			None if args[:1] == ("WA Account",) else "+15550100"
		)):
			result = embedded_signup.complete_signup(
				"code",
				waba_id="100",
				phone_number_id="200",
				business_app=0,
			)
		self.assertTrue(finish.call_args.kwargs.get("skip_register"))
		self.assertTrue(result["coexistence"])
		self.assertIn("payment", " ".join(result["warnings"]).lower())

	@patch("nudg.integrations.embedded_signup.check_waba_payment_method", return_value=True)
	@patch(
		"nudg.integrations.embedded_signup._phone_mode",
		return_value={
			"status": "CONNECTED",
			"code_verification_status": "VERIFIED",
			"display_phone_number": "+1 555-0100",
			"platform_type": "CLOUD_API",
		},
	)
	def test_refresh_account_meta_status_writes_fields(self, _phone, payment):
		doc = MagicMock()
		doc.name = "ACC-1"
		doc.get_password.return_value = "EAABToken"
		doc.get.side_effect = lambda field, default=None: {
			"phone_id": "200",
			"business_id": "100",
			"messaging_account_id": "555000111",
			"access_token": "",
			"meta_phone_status": "",
			"code_verification_status": "",
			"payment_ok": 0,
			"platform_type": "",
			"display_phone_number": "",
		}.get(field, default)
		meta = MagicMock()
		meta.get_field.return_value = True
		settings = MagicMock()
		settings.graph_api_version = "v23.0"
		with (
			patch.object(embedded_signup.frappe.db, "exists", return_value=True),
			patch.object(embedded_signup.frappe.db, "has_column", return_value=True),
			patch.object(embedded_signup.frappe, "get_doc", return_value=doc),
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe, "get_single", return_value=settings),
			patch.object(embedded_signup.frappe.utils, "now_datetime"),
			patch.object(
				embedded_signup,
				"public_config",
				return_value={"graph_api_version": "v23.0"},
			),
			patch.object(embedded_signup.frappe.db, "commit"),
		):
			result = embedded_signup.refresh_account_meta_status("ACC-1")
		payment.assert_called_once_with("555000111", "EAABToken", "v23.0")
		self.assertEqual(doc.meta_phone_status, "CONNECTED")
		self.assertEqual(doc.payment_ok, 1)
		self.assertEqual(result["display_status"], "CONNECTED")
		doc.save.assert_called_once()

	@patch("nudg.integrations.embedded_signup.check_waba_payment_method", return_value=None)
	@patch("nudg.integrations.embedded_signup._phone_mode", return_value={"status": "CONNECTED"})
	def test_refresh_with_unknown_payment_does_not_mark_it_checked(self, _phone, _payment):
		doc = MagicMock()
		doc.name = "ACC-1"
		doc.get_password.return_value = "EAABToken"
		values = {"phone_id": "200", "business_id": "100", "messaging_account_id": "555000111"}
		doc.get.side_effect = lambda field, default=None: values.get(field, default)
		doc.payment_checked_on = None
		meta = MagicMock()
		meta.get_field.return_value = True
		settings = MagicMock()
		settings.graph_api_version = "v23.0"
		with (
			patch.object(embedded_signup.frappe.db, "exists", return_value=True),
			patch.object(embedded_signup.frappe.db, "has_column", return_value=True),
			patch.object(embedded_signup.frappe, "get_doc", return_value=doc),
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe, "get_single", return_value=settings),
			patch.object(embedded_signup, "public_config", return_value={"graph_api_version": "v23.0"}),
			patch.object(embedded_signup.frappe.db, "commit"),
		):
			result = embedded_signup.refresh_account_meta_status("ACC-1")
		self.assertIsNone(result["payment_ok"])
		self.assertIsNone(doc.payment_checked_on)

	def test_diagnose_account_stores_the_rechecked_payment_state(self):
		doc = MagicMock()
		doc.name = "ACC-1"
		doc.get_password.return_value = "EAABToken"
		values = {"business_id": "100", "messaging_account_id": "555000111", "phone_id": "200"}
		doc.get.side_effect = lambda field, default=None: values.get(field, default)
		meta = MagicMock()
		meta.get_field.return_value = True
		with (
			patch.object(embedded_signup.frappe, "get_doc", return_value=doc),
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe.db, "exists", return_value=False),
			patch.object(embedded_signup.frappe.db, "set_value") as set_value,
			patch.object(embedded_signup, "diagnose_connection", return_value={"ready": True}),
			patch.object(embedded_signup, "check_waba_payment_method", return_value=True) as payment,
		):
			result = embedded_signup.diagnose_account("ACC-1")
		payment.assert_called_once()
		self.assertEqual(payment.call_args.args[0], "555000111")
		self.assertTrue(result["payment_ok"])
		self.assertEqual(set_value.call_args.args[2]["payment_ok"], 1)

	def test_diagnose_account_leaves_payment_state_when_meta_does_not_answer(self):
		doc = MagicMock()
		doc.name = "ACC-1"
		doc.get_password.return_value = "EAABToken"
		values = {"business_id": "100", "phone_id": "200"}
		doc.get.side_effect = lambda field, default=None: values.get(field, default)
		meta = MagicMock()
		meta.get_field.return_value = True
		with (
			patch.object(embedded_signup.frappe, "get_doc", return_value=doc),
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe.db, "exists", return_value=False),
			patch.object(embedded_signup.frappe.db, "set_value") as set_value,
			patch.object(embedded_signup, "diagnose_connection", return_value={"ready": True}),
			patch.object(embedded_signup, "check_waba_payment_method", return_value=None),
		):
			result = embedded_signup.diagnose_account("ACC-1")
		self.assertIsNone(result["payment_ok"])
		set_value.assert_not_called()

	def test_current_app_secret_is_used(self):
		doc = MagicMock()
		doc.doctype = "WA Signup Settings"
		doc.get_password.return_value = "current-secret"
		with patch("frappe.utils.password.get_decrypted_password") as decrypt:
			self.assertEqual(embedded_signup._read_secret(doc), "current-secret")
		decrypt.assert_not_called()

	def test_secret_saved_before_rename_is_copied(self):
		doc = MagicMock()
		doc.doctype = "WA Signup Settings"
		doc.get_password.return_value = None

		def decrypt(doctype, name, fieldname="password", raise_exception=True):
			if doctype == "WhatsApp Signup Settings":
				return "legacy-secret"
			return None

		mock_db = MagicMock()
		mock_db.exists.return_value = True
		with (
			patch("frappe.utils.password.get_decrypted_password", side_effect=decrypt),
			patch("frappe.utils.password.set_encrypted_password") as store,
			patch("frappe.utils.password.remove_encrypted_password") as remove,
			patch.object(embedded_signup.frappe, "db", mock_db),
		):
			secret = embedded_signup._read_secret(doc)
		self.assertEqual(secret, "legacy-secret")
		store.assert_called_once_with("WA Signup Settings", "WA Signup Settings", "legacy-secret", "app_secret")
		remove.assert_called_once_with("WhatsApp Signup Settings", "WhatsApp Signup Settings", "app_secret")


def _locked_account(values: dict):
	doc = MagicMock()
	doc.flags = {}
	doc.is_new.return_value = False
	doc.name = "15551212"
	doc.get.side_effect = lambda field: values.get(field)
	return doc


class TestEmbeddedSignupLock(unittest.TestCase):
	def test_business_id_cannot_change(self):
		doc = _locked_account(
			{
				"embedded_signup": 1,
				"account_name": "15551212",
				"business_id": "999",
				"phone_id": "111",
				"app_id": "222",
				"access_token": "*****",
				"two_step_pin": "*****",
			}
		)
		meta = MagicMock()
		meta.get_field.return_value = True
		previous = {
			"embedded_signup": 1,
			"account_name": "15551212",
			"business_id": "111",
			"phone_id": "111",
			"app_id": "222",
		}
		with (
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe.db, "get_value", return_value=previous),
			patch.object(embedded_signup.frappe, "throw", side_effect=frappe.ValidationError("locked")) as thrown,
		):
			with self.assertRaises(frappe.ValidationError):
				embedded_signup.lock_embedded_signup_account(doc)
		self.assertIn("Business ID", str(thrown.call_args))

	def test_signup_save_may_refresh_credentials(self):
		doc = _locked_account({"embedded_signup": 1, "business_id": "999"})
		doc.flags["allow_embedded_credential_update"] = True
		with patch.object(embedded_signup.frappe, "throw") as thrown:
			embedded_signup.lock_embedded_signup_account(doc)
		thrown.assert_not_called()

	def test_unchanged_embedded_account_saves(self):
		doc = _locked_account(
			{
				"embedded_signup": 1,
				"account_name": "15551212",
				"business_id": "111",
				"phone_id": "111",
				"app_id": "222",
				"access_token": "*****",
				"two_step_pin": "",
			}
		)
		meta = MagicMock()
		meta.get_field.return_value = True
		previous = {
			"embedded_signup": 1,
			"account_name": "15551212",
			"business_id": "111",
			"phone_id": "111",
			"app_id": "222",
		}
		with (
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe.db, "get_value", return_value=previous),
			patch.object(embedded_signup.frappe, "throw") as thrown,
		):
			embedded_signup.lock_embedded_signup_account(doc)
		thrown.assert_not_called()

	def test_new_token_cannot_replace_the_stored_one(self):
		doc = _locked_account(
			{
				"embedded_signup": 1,
				"account_name": "15551212",
				"business_id": "111",
				"phone_id": "111",
				"app_id": "222",
				"access_token": "new-token",
				"two_step_pin": "*****",
			}
		)
		meta = MagicMock()
		meta.get_field.return_value = True
		previous = {
			"embedded_signup": 1,
			"account_name": "15551212",
			"business_id": "111",
			"phone_id": "111",
			"app_id": "222",
		}
		with (
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe.db, "get_value", return_value=previous),
			patch("frappe.utils.password.get_decrypted_password", return_value="stored-token"),
			patch.object(embedded_signup.frappe, "throw", side_effect=frappe.ValidationError("locked")) as thrown,
		):
			with self.assertRaises(frappe.ValidationError):
				embedded_signup.lock_embedded_signup_account(doc)
		self.assertIn("Access token", str(thrown.call_args))

	def test_rename_is_blocked(self):
		doc = _locked_account({"embedded_signup": 1})
		meta = MagicMock()
		meta.get_field.return_value = True
		with (
			patch.object(embedded_signup.frappe, "get_meta", return_value=meta),
			patch.object(embedded_signup.frappe, "throw", side_effect=frappe.ValidationError("locked")),
		):
			with self.assertRaises(frappe.ValidationError):
				embedded_signup.block_embedded_signup_rename(doc, "before_rename", "15551212", "Support")


class TestMetaDiagnostics(unittest.TestCase):
	def test_paid_message_error_gives_actionable_billing_guidance(self):
		exc = embedded_signup.EmbeddedSignupError(
			"generic",
			"(#10) User cannot access paid message account",
			code=10,
		)
		issue = embedded_signup.classify_meta_issue("phone_registration", exc)
		self.assertEqual(issue["code"], 10)
		self.assertIn("Paid message", issue["title"])
		self.assertIn("Billing & Payments", issue["action"])

	@patch("nudg.integrations.embedded_signup._graph")
	def test_diagnose_connection_flags_missing_app_and_override(self, graph):
		graph.side_effect = [
			{"status": "CONNECTED", "quality_rating": "GREEN"},
			{
				"data": [
					{
						"whatsapp_business_api_data": {"id": "999", "name": "OtherApp"},
						"override_callback_uri": "https://other.example/webhook",
					}
				]
			},
		]
		mock_db = MagicMock()
		mock_db.exists.return_value = True
		mock_db.get_single_value.return_value = "verify-tok"
		with (
			patch.object(embedded_signup.frappe, "db", mock_db),
			patch.object(embedded_signup, "_read_webhook_secret", return_value="test-secret"),
		):
			diag = embedded_signup.diagnose_connection(
				waba_id="12345",
				phone_number_id="67890",
				token="EAABtest",
				app_id="752752485429112",
				version="v26.0",
			)
		self.assertFalse(diag["ready"])
		self.assertFalse(diag["checks"]["app_subscribed"])
		steps = {item["step"] for item in diag["issues"]}
		self.assertIn("webhook_subscription", steps)
		self.assertIn("other_app_subscribed", steps)

	@patch("nudg.integrations.embedded_signup._graph")
	def test_diagnose_connection_requires_ids_to_verify_subscription(self, graph):
		graph.return_value = {"status": "CONNECTED"}
		mock_db = MagicMock()
		mock_db.exists.return_value = True
		mock_db.get_single_value.return_value = "configured"
		with (
			patch.object(embedded_signup.frappe, "db", mock_db),
			patch.object(embedded_signup, "_read_webhook_secret", return_value="test-secret"),
		):
			for waba_id, app_id in (("", "123"), ("123", "")):
				with self.subTest(waba_id=waba_id, app_id=app_id):
					diag = embedded_signup.diagnose_connection(
						waba_id=waba_id,
						phone_number_id="67890",
						token="EAABtest",
						app_id=app_id,
						version="v26.0",
					)
					self.assertFalse(diag["ready"])
					self.assertIsNone(diag["checks"]["app_subscribed"])
					self.assertEqual(diag["issues"][0]["step"], "webhook_subscription")

	@patch("nudg.integrations.embedded_signup._graph")
	def test_diagnose_connection_ready_when_subscribed_and_connected(self, graph):
		graph.side_effect = [
			{"status": "CONNECTED", "quality_rating": "GREEN"},
			{"data": [{"whatsapp_business_api_data": {"id": "752752485429112", "name": "Nudg"}}]},
		]
		mock_db = MagicMock()
		mock_db.exists.return_value = True
		mock_db.get_single_value.return_value = "verify-tok"
		with (
			patch.object(embedded_signup.frappe, "db", mock_db),
			patch.object(embedded_signup, "_read_webhook_secret", return_value="test-secret"),
		):
			diag = embedded_signup.diagnose_connection(
				waba_id="12345",
				phone_number_id="67890",
				token="EAABtest",
				app_id="752752485429112",
				version="v26.0",
			)
		self.assertTrue(diag["ready"])
		self.assertEqual(diag["health"], "ready")
		self.assertEqual(diag["issues"], [])

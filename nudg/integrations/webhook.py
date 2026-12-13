# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Add required signature verification and Nudg routing to Frappe WhatsApp."""

from __future__ import annotations

import json

from werkzeug.wrappers import Response

import frappe
from frappe import _

from nudg.integrations.whatsapp.adapter import handle_webhook, verify_webhook_signature


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def handler() -> Response | str:
	"""Let Frappe WhatsApp verify subscriptions and process local events."""
	if frappe.local.request.method == "GET":
		return handle_webhook()

	_verify_meta_signature()
	payload = _peek_payload()
	frappe.flags.nudg_webhook_payload = payload
	from nudg.integrations.coexistence import consume
	from nudg.integrations.site_store import ingest

	consume(payload)
	ingest(payload)
	frappe.response.http_status_code = 200
	frappe.response["content_type"] = "text/plain"
	return "ok"


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def receive() -> Response | str:
	"""Keep the existing Nudg callback alias."""
	return handler()


def _read_webhook_secret() -> str:
	"""The key Meta signs webhooks with.

	An explicit WA Settings secret wins. Otherwise a Tech Provider site uses the Meta
	app secret saved for Embedded Signup, because the same app delivers the webhooks;
	that way nobody has to paste a second copy of it."""
	return _wa_settings_secret() or _signup_app_secret()


def _wa_settings_secret() -> str:
	field = None
	try:
		field = frappe.get_meta("WA Settings").get_field("webhook_secret")
	except Exception:
		field = None
	if getattr(field, "fieldtype", None) == "Password":
		from frappe.utils.password import get_decrypted_password

		secret = get_decrypted_password("WA Settings", "WA Settings", "webhook_secret", raise_exception=False)
		return secret.strip() if isinstance(secret, str) else ""
	secret = frappe.db.get_single_value("WA Settings", "webhook_secret")
	return secret.strip() if isinstance(secret, str) and secret.strip().strip("*") else ""


def _signup_app_secret() -> str:
	from frappe.utils.password import get_decrypted_password

	try:
		secret = get_decrypted_password(
			"WA Signup Settings", "WA Signup Settings", "app_secret", raise_exception=False
		)
	except Exception:
		return ""
	return secret.strip() if isinstance(secret, str) else ""


def _verify_meta_signature() -> None:
	"""Require a valid Meta App Secret signature before processing the payload."""
	secret = _read_webhook_secret()
	if not secret.strip():
		frappe.throw(_("The Meta webhook secret is not configured."), frappe.AuthenticationError)
	header = frappe.get_request_header("X-Hub-Signature-256", "") or ""
	if not header or not header.isascii():
		frappe.throw(_("Invalid signature header"), frappe.AuthenticationError)
	verify_webhook_signature(secret)


def _peek_payload() -> dict:
	"""Read the same cached body that Frappe WhatsApp verified."""
	try:
		payload = json.loads(frappe.local.request.get_data())
	except ValueError:
		frappe.throw(_("Invalid webhook body."))
	if not isinstance(payload, dict):
		frappe.throw(_("Invalid webhook body."))
	return payload

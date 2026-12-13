# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Embedded Signup v4: exchange the popup code and store the customer token."""

from __future__ import annotations

import re
import secrets
from typing import Any

import requests

import frappe
from frappe import _

from nudg.integrations.webhook import _read_webhook_secret

GRAPH_DEFAULT = "v26.0"
SETTINGS_DOCTYPE = "WA Signup Settings"
LEGACY_SETTINGS_DOCTYPE = "WhatsApp Signup Settings"
_TOKEN_RE = re.compile(r"EAA[A-Za-z0-9]+")
_CODE_RE = re.compile(r"(code=)[^&\s]+", re.IGNORECASE)
_ACCESS_RE = re.compile(r"(access_token=)[^&\s]+", re.IGNORECASE)
_PERMISSION_MARKERS = (
	"missing permission",
	"does not exist",
	"unsupported post",
	"does not support this operation",
)


class EmbeddedSignupError(frappe.ValidationError):
	def __init__(
		self,
		message: str,
		detail: str | None = None,
		*,
		code: int | None = None,
		subcode: int | None = None,
		user_msg: str | None = None,
	):
		super().__init__(message)
		self.detail = detail or message
		self.code = code
		self.subcode = subcode
		self.user_msg = user_msg


def redact(text: str | None) -> str:
	if not text:
		return ""
	cleaned = _TOKEN_RE.sub("EAA[REDACTED]", str(text))
	cleaned = _CODE_RE.sub(r"\1[REDACTED]", cleaned)
	return _ACCESS_RE.sub(r"\1[REDACTED]", cleaned)


def user_message(detail: str | None) -> str:
	"""Short text safe to show in the desk. The Graph sentence stays in the log."""
	text = (detail or "").lower()
	if "already registered" in text or "already verified" in text:
		return _("This number is already registered.")
	if _payment_access_error(text):
		return payment_user_message()
	if any(marker in text for marker in _PERMISSION_MARKERS):
		return _("WhatsApp could not finish setup. A Meta app admin needs to grant WhatsApp permissions, then connect again.")
	if "could not reach" in text or "timed out" in text or "timeout" in text:
		return _("Could not reach WhatsApp. Check the connection and try again.")
	return _("WhatsApp could not finish setup. Try connecting again.")


def _payment_access_error(text: str) -> bool:
	"""True for Graph (#10) Paid Message Account / payment-method failures."""
	if "(#10)" in text or "#10" in text or "code\":10" in text or "code': 10" in text:
		return True
	if "paid message account" in text:
		return True
	if "payment method" in text:
		return True
	return False


def payment_user_message() -> str:
	return _(
		"This WhatsApp account needs a payment method in Meta Business Manager, or the app cannot access the Paid Message Account. Add billing in Meta, then refresh status and try again."
	)


def make_pin() -> str:
	return f"{secrets.randbelow(1_000_000):06d}"


def public_config() -> dict[str, Any]:
	"""Values the browser may see. The app secret stays on the server."""
	if not frappe.db.exists("DocType", SETTINGS_DOCTYPE):
		return {
			"enabled": False,
			"ready": False,
			"app_id": "752752485429112",
			"config_id": "",
			"graph_api_version": GRAPH_DEFAULT,
			"has_secret": False,
			"missing": ["enabled", "app_id", "config_id", "app_secret"],
		}
	doc = frappe.get_single(SETTINGS_DOCTYPE)
	app_id = (doc.app_id or "").strip()
	config_id = (doc.config_id or "").strip()
	version = (doc.graph_api_version or GRAPH_DEFAULT).strip() or GRAPH_DEFAULT
	has_secret = bool(_read_secret(doc))
	missing = []
	if not doc.enabled:
		missing.append("enabled")
	if not app_id:
		missing.append("app_id")
	if not config_id:
		missing.append("config_id")
	if not has_secret:
		missing.append("app_secret")
	return {
		"enabled": bool(doc.enabled),
		"ready": not missing,
		"app_id": app_id or "752752485429112",
		"config_id": config_id,
		"graph_api_version": version,
		"has_secret": has_secret,
		"missing": missing,
	}


def complete_signup(
	code: str,
	waba_id: str | None = None,
	phone_number_id: str | None = None,
	account_name: str | None = None,
	business_app: bool | int | str | None = False,
	messaging_account_id: str | None = None,
) -> dict[str, Any]:
	code = (code or "").strip()
	waba_id = (waba_id or "").strip()
	phone_number_id = (phone_number_id or "").strip()
	messaging_account_id = (messaging_account_id or "").strip()
	account_name = (account_name or "").strip()
	if not code:
		frappe.throw(_("Embedded Signup did not return a code."))

	settings = _require_settings()
	token = exchange_code(settings["app_id"], settings["app_secret"], code, settings["graph_api_version"])
	version = settings["graph_api_version"]
	found: dict[str, Any] = {}
	if not waba_id or not phone_number_id:
		found = _discover_or_empty(token, settings["app_id"], settings["app_secret"], version)
		waba_id = waba_id or str(found.get("waba_id") or "")
		phone_number_id = phone_number_id or str(found.get("phone_number_id") or "")
	if not waba_id.isdigit() or not phone_number_id.isdigit():
		frappe.throw(_("Embedded Signup did not return a WhatsApp account ID and phone number ID."))
	if messaging_account_id and not messaging_account_id.isdigit():
		messaging_account_id = ""

	_assert_existing_account_manager(phone_number_id)

	from nudg.integrations.coexistence import on_business_app, start_sync

	phone_mode = _phone_mode(phone_number_id, token, version)
	coexistence = on_business_app(
		phone_mode.get("is_on_biz_app"),
		phone_mode.get("platform_type"),
		signup_event=bool(frappe.utils.cint(business_app)),
	)
	# Prefer Messaging account id for subscribed_apps when Meta returns it (2026 WAAC).
	subscribe_id = messaging_account_id or waba_id
	pin = "" if coexistence else make_pin()
	setup_issues: list[dict[str, Any]] = []
	subscribed, registered, warnings = _finish_cloud(
		subscribe_id,
		phone_number_id,
		token,
		pin,
		version,
		skip_register=coexistence,
		issues=setup_issues,
	)
	if warnings:
		if not found:
			found = _discover_or_empty(token, settings["app_id"], settings["app_secret"], version)
		alt_waba, alt_phone = _alternate_ids(waba_id, phone_number_id, found)
		if alt_waba and alt_phone:
			alt_subscribe = messaging_account_id or alt_waba
			alt_issues: list[dict[str, Any]] = []
			alt_subscribed, alt_registered, alt_warnings = _finish_cloud(
				alt_subscribe,
				alt_phone,
				token,
				pin,
				version,
				skip_register=coexistence,
				issues=alt_issues,
			)
			if not alt_warnings:
				waba_id, phone_number_id = alt_waba, alt_phone
				subscribe_id = alt_subscribe
				subscribed, registered, warnings, setup_issues = (
					alt_subscribed,
					alt_registered,
					alt_warnings,
					alt_issues,
				)

	payment_ok = check_waba_payment_method(subscribe_id, token, version)
	if payment_ok is False:
		warnings.append(payment_user_message())
		setup_issues.append(
			{
				"step": "billing_or_permission",
				"severity": "error",
				"code": None,
				"title": _("Payment method missing on WhatsApp Business Account"),
				"detail": payment_user_message(),
				"action": _(
					"In Meta Business Settings → Billing & Payments, attach a valid payment method to this WABA or ensure your Facebook user has Full Control on its Payment Account."
				),
			}
		)

	title = account_name or _account_title(phone_number_id, token, version, found)
	display = _mobile_title(str(phone_mode.get("display_phone_number") or "")) or (
		_mobile_title(str((found or {}).get("display_phone_number") or "")) if found else ""
	)
	account = _upsert_account(
		account_name=title,
		phone_id=phone_number_id,
		business_id=subscribe_id,
		access_token=token,
		app_id=settings["app_id"],
		pin=pin if registered and not coexistence else "",
		coexistence=coexistence,
		platform_type=str(phone_mode.get("platform_type") or ""),
		messaging_account_id=messaging_account_id,
		payment_ok=payment_ok,
		meta_phone_status=str(phone_mode.get("status") or ""),
		code_verification_status=str(phone_mode.get("code_verification_status") or ""),
		display_phone_number=display,
	)
	sync_warnings: list[str] = []
	if coexistence:
		sync_warnings = start_sync(phone_number_id, token, version, account)
		for sw in sync_warnings:
			setup_issues.append(
				{
					"step": "coexistence_sync",
					"severity": "warning",
					"code": None,
					"title": _("WhatsApp Business history sync warning"),
					"detail": redact(sw),
					"action": _("New messages will still work, though older chat history may need a manual sync."),
				}
			)
	diagnostics = diagnose_connection(
		waba_id=subscribe_id,
		phone_number_id=phone_number_id,
		token=token,
		app_id=settings["app_id"],
		version=version,
		setup_issues=setup_issues,
	)
	stored_name = frappe.db.get_value("WA Account", account, "account_name") or title
	all_warnings = warnings + sync_warnings
	for issue in diagnostics["issues"]:
		if issue["severity"] == "error" and issue["title"] not in all_warnings:
			all_warnings.append(issue["title"])
	return {
		"status": "success",
		"account": account,
		"account_name": stored_name,
		"phone_number_id": phone_number_id,
		"waba_id": waba_id,
		"messaging_account_id": messaging_account_id or "",
		"pin": pin if registered and not coexistence else "",
		"coexistence": coexistence,
		"payment_ok": payment_ok,
		"meta_phone_status": str(phone_mode.get("status") or ""),
		"ready": bool(subscribed and (registered or coexistence) and diagnostics["ready"]),
		"health": diagnostics["health"],
		"issues": diagnostics["issues"],
		"checks": diagnostics["checks"],
		"warnings": all_warnings,
	}


def exchange_code(app_id: str, app_secret: str, code: str, version: str) -> str:
	response = _graph(
		"GET",
		f"https://graph.facebook.com/{version}/oauth/access_token",
		params={"client_id": app_id, "client_secret": app_secret, "code": code},
	)
	token = str((response or {}).get("access_token") or "").strip()
	if not token:
		raise EmbeddedSignupError(_("Meta did not return a business token."))
	return token


def discover_assets(token: str, app_id: str, app_secret: str, version: str) -> dict[str, Any]:
	app_token = f"{app_id}|{app_secret}"
	debug = _graph(
		"GET",
		f"https://graph.facebook.com/{version}/debug_token",
		params={"input_token": token},
		token=app_token,
	)
	data = (debug or {}).get("data") or {}
	waba_id = ""
	for scope in data.get("granular_scopes") or []:
		if scope.get("scope") in ("whatsapp_business_management", "whatsapp_business_messaging"):
			ids = scope.get("target_ids") or []
			if ids:
				waba_id = str(ids[0])
				break
	phone_number_id = ""
	phone_ids: list[str] = []
	if waba_id:
		numbers = _graph(
			"GET",
			f"https://graph.facebook.com/{version}/{waba_id}/phone_numbers",
			token=token,
		)
		rows = (numbers or {}).get("data") or []
		phone_ids = [str(row.get("id") or "") for row in rows if row.get("id")]
		if phone_ids:
			phone_number_id = phone_ids[0]
		for row in rows:
			if str(row.get("id") or "") == phone_number_id:
				display_phone_number = _mobile_title(str(row.get("display_phone_number") or ""))
				break
		else:
			display_phone_number = ""
	else:
		display_phone_number = ""
	return {
		"waba_id": waba_id,
		"phone_number_id": phone_number_id,
		"phone_number_ids": phone_ids,
		"display_phone_number": display_phone_number,
	}


def subscribe_app(waba_id: str, token: str, version: str) -> None:
	_graph(
		"POST",
		f"https://graph.facebook.com/{version}/{waba_id}/subscribed_apps",
		token=token,
	)


def check_waba_payment_method(account_id: str, token: str, version: str) -> bool | None:
	"""Return True/False from health_status, or None when Meta could not be reached.

	Matches the Meta sample: a WABA entity error whose possible_solution mentions
	payment method means no valid payment method is attached.
	"""
	account_id = (account_id or "").strip()
	if not account_id.isdigit():
		return None
	try:
		health_data = _graph(
			"GET",
			f"https://graph.facebook.com/{version}/{account_id}",
			params={"fields": "health_status"},
			token=token,
		)
	except EmbeddedSignupError as exc:
		_log_meta(exc.detail)
		return None
	status = (health_data or {}).get("health_status") or {}
	entities = status.get("entities") or []
	waba_entity = next((row for row in entities if row.get("entity_type") == "WABA"), None)
	if not waba_entity:
		# No WABA entity errors reported — treat as healthy (sample behavior).
		return True
	errors = waba_entity.get("errors") or []
	has_payment_error = any(
		"payment method" in str(err.get("possible_solution") or "").lower() for err in errors
	)
	return not has_payment_error


def register_phone(phone_number_id: str, token: str, pin: str, version: str) -> None:
	try:
		_graph(
			"POST",
			f"https://graph.facebook.com/{version}/{phone_number_id}/register",
			token=token,
			payload={"messaging_product": "whatsapp", "pin": pin},
		)
	except EmbeddedSignupError as exc:
		if _already_registered(exc.detail):
			return
		raise


def _require_settings() -> dict[str, str]:
	if not frappe.db.exists("DocType", SETTINGS_DOCTYPE):
		frappe.throw(_("Embedded Signup settings are not installed. Run bench migrate."))
	doc = frappe.get_single(SETTINGS_DOCTYPE)
	app_id = (doc.app_id or "").strip()
	config_id = (doc.config_id or "").strip()
	secret = _read_secret(doc)
	if not doc.enabled or not app_id or not config_id or not secret:
		frappe.throw(_("Save the Meta App ID, configuration ID, and app secret before connecting."))
	return {
		"app_id": app_id,
		"config_id": config_id,
		"app_secret": secret,
		"graph_api_version": (doc.graph_api_version or GRAPH_DEFAULT).strip() or GRAPH_DEFAULT,
	}


def _read_secret(doc) -> str:
	secret = _password_on_doc(doc)
	if secret:
		return secret
	if getattr(doc, "doctype", SETTINGS_DOCTYPE) != SETTINGS_DOCTYPE:
		return ""
	return adopt_legacy_app_secret()


def adopt_legacy_app_secret() -> str:
	"""Move the app secret saved before the DocType rename onto WA Signup Settings.

	Renaming the Single updated ``tabSingles`` and left ``__Auth`` keyed to
	``WhatsApp Signup Settings``. The form still shows a row of dots, and
	``get_password`` on the new Single finds nothing.
	"""
	current = _decrypt_named(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE, "app_secret")
	if current:
		return current
	secret = _decrypt_named(LEGACY_SETTINGS_DOCTYPE, LEGACY_SETTINGS_DOCTYPE, "app_secret")
	if not secret or not frappe.db.exists("DocType", SETTINGS_DOCTYPE):
		return secret
	try:
		from frappe.utils.password import remove_encrypted_password, set_encrypted_password

		set_encrypted_password(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE, secret, "app_secret")
		remove_encrypted_password(LEGACY_SETTINGS_DOCTYPE, LEGACY_SETTINGS_DOCTYPE, "app_secret")
	except Exception:
		return secret
	return secret


def _password_on_doc(doc) -> str:
	if hasattr(doc, "get_password"):
		try:
			return (doc.get_password("app_secret", raise_exception=False) or "").strip()
		except Exception:
			return ""
	return (getattr(doc, "app_secret", None) or "").strip()


def _decrypt_named(doctype: str, name: str, fieldname: str) -> str:
	from frappe.utils.password import get_decrypted_password

	try:
		value = get_decrypted_password(doctype, name, fieldname, raise_exception=False)
	except Exception:
		return ""
	return (value or "").strip()


def _graph(method: str, url: str, params: dict | None = None, payload: dict | None = None, token: str | None = None) -> dict:
	try:
		return _request_graph(method, url, params, payload, token, query_token=False)
	except EmbeddedSignupError as exc:
		if token and _permission_denied(exc.detail):
			try:
				return _request_graph(method, url, params, payload, token, query_token=True)
			except EmbeddedSignupError as retry_exc:
				_log_meta(retry_exc.detail)
				raise
		_log_meta(exc.detail)
		raise


def _request_graph(
	method: str,
	url: str,
	params: dict | None,
	payload: dict | None,
	token: str | None,
	query_token: bool,
) -> dict:
	query = dict(params or {})
	headers = {}
	if token:
		if query_token:
			query["access_token"] = token
		else:
			headers["Authorization"] = f"Bearer {token}"
	try:
		response = requests.request(method, url, params=query or None, json=payload, headers=headers, timeout=30)
	except requests.RequestException as exc:
		detail = redact(str(exc))
		raise EmbeddedSignupError(user_message(detail), detail) from exc
	try:
		body = response.json()
	except ValueError:
		body = {}
	if response.status_code >= 400 or (isinstance(body, dict) and body.get("error")):
		message = ""
		code = None
		subcode = None
		user_msg = None
		if isinstance(body, dict) and isinstance(body.get("error"), dict):
			err = body["error"]
			message = err.get("message") or ""
			code = _as_int(err.get("code"))
			subcode = _as_int(err.get("error_subcode"))
			raw_user_msg = err.get("error_user_msg") or err.get("error_user_title")
			if raw_user_msg:
				user_msg = redact(str(raw_user_msg))
		if code is not None and f"(#{code})" not in message:
			message = f"(#{code}) {message}".strip()
		detail = redact(message or response.text or f"Meta returned HTTP {response.status_code}")
		raise EmbeddedSignupError(
			user_message(detail),
			detail,
			code=code,
			subcode=subcode,
			user_msg=user_msg,
		)
	return body if isinstance(body, dict) else {}


def _permission_denied(detail: str | None) -> bool:
	text = (detail or "").lower()
	return any(marker in text for marker in _PERMISSION_MARKERS)


def _already_registered(detail: str | None) -> bool:
	text = (detail or "").lower()
	return "already registered" in text or "already verified" in text


def _discover_or_empty(token: str, app_id: str, app_secret: str, version: str) -> dict[str, Any]:
	try:
		return discover_assets(token, app_id, app_secret, version)
	except EmbeddedSignupError as exc:
		_log_meta(exc.detail)
		return {}


def _alternate_ids(waba_id: str, phone_number_id: str, found: dict[str, Any]) -> tuple[str, str]:
	alt_waba = str(found.get("waba_id") or "")
	phones = [str(item) for item in (found.get("phone_number_ids") or []) if item]
	if phone_number_id in phones:
		alt_phone = phone_number_id
	else:
		alt_phone = str(found.get("phone_number_id") or "")
	if not alt_waba.isdigit() or not alt_phone.isdigit():
		return "", ""
	if alt_waba == waba_id and alt_phone == phone_number_id:
		return "", ""
	return alt_waba, alt_phone


def _phone_mode(phone_number_id: str, token: str, version: str) -> dict[str, Any]:
	"""is_on_biz_app true with CLOUD_API means the Business app and Cloud API together."""
	try:
		body = _graph(
			"GET",
			f"https://graph.facebook.com/{version}/{phone_number_id}",
			params={
				"fields": "is_on_biz_app,platform_type,display_phone_number,status,code_verification_status",
			},
			token=token,
		)
	except EmbeddedSignupError as exc:
		_log_meta(exc.detail)
		return {}
	return body or {}


def display_meta_phone_status(status: str | None, code_verification_status: str | None = None) -> str:
	"""Map Meta phone fields to a short desk label (sample PhoneStatus)."""
	code = (code_verification_status or "").strip().upper()
	raw = (status or "").strip().upper()
	if code == "NOT_VERIFIED":
		return "UNVERIFIED"
	if raw == "PENDING":
		return "DISCONNECTED"
	return raw or "UNKNOWN"


def refresh_account_meta_status(account: str) -> dict[str, Any]:
	"""Re-fetch phone connection + payment health for one WA Account."""
	account = (account or "").strip()
	if not account or not frappe.db.exists("WA Account", account):
		frappe.throw(_("WhatsApp account not found."))
	doc = frappe.get_doc("WA Account", account)
	token = ""
	if hasattr(doc, "get_password"):
		try:
			token = (doc.get_password("access_token", raise_exception=False) or "").strip()
		except Exception:
			token = ""
	if not token:
		token = (doc.get("access_token") or "").strip()
	phone_id = (doc.get("phone_id") or "").strip()
	if not token or not phone_id.isdigit():
		frappe.throw(_("This account is missing a Meta access token or phone ID."))

	settings = frappe.get_single("WA Settings") if frappe.db.exists("DocType", "WA Settings") else None
	version = GRAPH_DEFAULT
	if settings:
		version = (getattr(settings, "graph_api_version", None) or GRAPH_DEFAULT).strip() or GRAPH_DEFAULT
	signup = public_config()
	if signup.get("graph_api_version"):
		version = str(signup["graph_api_version"])

	phone_mode = _phone_mode(phone_id, token, version)
	messaging_id = ""
	if frappe.db.has_column("WA Account", "messaging_account_id"):
		messaging_id = (doc.get("messaging_account_id") or "").strip()
	health_id = messaging_id or (doc.get("business_id") or "").strip()
	payment_ok = check_waba_payment_method(health_id, token, version) if health_id else None

	doc.flags.allow_embedded_credential_update = True
	meta = frappe.get_meta("WA Account")
	display = _mobile_title(str(phone_mode.get("display_phone_number") or ""))
	meta_status = str(phone_mode.get("status") or "")
	code_status = str(phone_mode.get("code_verification_status") or "")
	platform_type = str(phone_mode.get("platform_type") or "")
	if display and meta.get_field("display_phone_number"):
		doc.display_phone_number = display
	if meta.get_field("meta_phone_status"):
		doc.meta_phone_status = meta_status
	if meta.get_field("code_verification_status"):
		doc.code_verification_status = code_status
	if meta.get_field("platform_type") and platform_type:
		doc.platform_type = platform_type
	if meta.get_field("payment_ok") and payment_ok is not None:
		doc.payment_ok = 1 if payment_ok else 0
	# Only an answered check counts as "checked"; an unknown result must not arm the send gate.
	if meta.get_field("payment_checked_on") and payment_ok is not None:
		doc.payment_checked_on = frappe.utils.now_datetime()
	doc.save(ignore_permissions=True)
	frappe.db.commit()

	return {
		"account": doc.name,
		"payment_ok": bool(payment_ok) if payment_ok is not None else None,
		"meta_phone_status": meta_status,
		"code_verification_status": code_status,
		"display_status": display_meta_phone_status(meta_status, code_status),
		"platform_type": platform_type or str(doc.get("platform_type") or ""),
		"display_phone_number": display or str(doc.get("display_phone_number") or ""),
	}


def _finish_cloud(
	waba_id: str,
	phone_number_id: str,
	token: str,
	pin: str,
	version: str,
	skip_register: bool = False,
	issues: list[dict[str, Any]] | None = None,
) -> tuple[bool, bool, list[str]]:
	subscribed = False
	registered = False
	warnings: list[str] = []
	try:
		subscribe_app(waba_id, token, version)
		subscribed = True
	except EmbeddedSignupError as exc:
		_log_meta(exc.detail)
		warnings.append(str(exc))
		if issues is not None:
			issues.append(classify_meta_issue("webhook_subscription", exc))
	if skip_register:
		registered = True
	else:
		try:
			register_phone(phone_number_id, token, pin, version)
			registered = True
		except EmbeddedSignupError as exc:
			_log_meta(exc.detail)
			warnings.append(str(exc))
			if issues is not None:
				issues.append(classify_meta_issue("phone_registration", exc))
	unique: list[str] = []
	for warning in warnings:
		if warning not in unique:
			unique.append(warning)
	return subscribed, registered, unique


def _as_int(value: Any) -> int | None:
	try:
		return int(value)
	except (TypeError, ValueError):
		return None


def classify_meta_issue(
	step: str,
	exc: EmbeddedSignupError | None = None,
	*,
	code: int | None = None,
	detail: str = "",
	severity: str = "error",
) -> dict[str, Any]:
	"""Map a live Meta API error into an actionable diagnostic item."""
	err_code = exc.code if exc else code
	raw_detail = (exc.user_msg or exc.detail) if exc else detail
	clean_detail = redact(raw_detail)
	lower = clean_detail.lower()

	if "paid message" in lower or "payment" in lower or err_code == 131042:
		return {
			"step": step,
			"severity": severity,
			"code": err_code,
			"title": _("Paid message / billing permission missing in Meta"),
			"detail": clean_detail or _("Meta blocked access to the paid message account for this WABA."),
			"action": _(
				"In Meta Business Settings → Billing & Payments and Accounts → WhatsApp Accounts, ensure your Facebook user has Full Control on both the WABA and its Payment Account (or attach your own payment method if this WABA uses another provider's credit line)."
			),
		}
	if err_code == 190:
		return {
			"step": "token",
			"severity": severity,
			"code": err_code,
			"title": _("Meta access token expired or invalid"),
			"detail": clean_detail,
			"action": _("Click Reconnect with Facebook to issue a fresh access token."),
		}
	if err_code in (368, 131031):
		return {
			"step": step,
			"severity": severity,
			"code": err_code,
			"title": _("WhatsApp account is restricted or locked by Meta"),
			"detail": clean_detail,
			"action": _("Open WhatsApp Manager → Account Quality in Meta Business Suite to resolve the restriction."),
		}
	if err_code == 133010:
		return {
			"step": step,
			"severity": severity,
			"code": err_code,
			"title": _("Phone number is not registered on WhatsApp Cloud API"),
			"detail": clean_detail,
			"action": _("Re-run Embedded Signup or register the phone number in WhatsApp Manager."),
		}
	if err_code in (3, 10) or (err_code is not None and 200 <= err_code <= 299) or _permission_denied(clean_detail):
		return {
			"step": step,
			"severity": severity,
			"code": err_code,
			"title": _("Missing Meta permissions for this WhatsApp account"),
			"detail": clean_detail,
			"action": _(
				"Ensure your Facebook profile has Full Control on the Business Portfolio and WhatsApp Account in Meta Business Settings, then reconnect."
			),
		}
	if step == "webhook_subscription":
		return {
			"step": step,
			"severity": severity,
			"code": err_code,
			"title": _("Nudg could not subscribe to inbound webhooks"),
			"detail": clean_detail,
			"action": _(
				"Verify that your Meta App has the WhatsApp 'messages' webhook field subscribed and click Re-check Meta Status."
			),
		}
	if step == "phone_registration":
		return {
			"step": step,
			"severity": severity,
			"code": err_code,
			"title": _("Phone number registration failed in Meta"),
			"detail": clean_detail,
			"action": _("Check if this number is still active with another provider or retry registration."),
		}
	return {
		"step": step,
		"severity": severity,
		"code": err_code,
		"title": _("Meta returned an error during setup"),
		"detail": clean_detail,
		"action": _("Review the Meta details above and reconnect once resolved."),
	}


def diagnose_connection(
	*,
	waba_id: str,
	phone_number_id: str,
	token: str,
	app_id: str,
	version: str,
	setup_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
	"""Query Meta live for webhook subscription, phone status, and callback overrides."""
	issues: list[dict[str, Any]] = list(setup_issues or [])
	checks: dict[str, Any] = {
		"app_subscribed": None,
		"phone_status": "",
		"quality_rating": "",
		"code_verification_status": "",
		"override_callback_uri": "",
		"other_subscribed_apps": [],
		"webhook_verify_configured": True,
		"webhook_signature_configured": False,
	}

	try:
		if frappe.db.exists("DocType", "WA Settings"):
			checks["webhook_signature_configured"] = bool(_read_webhook_secret().strip())
			verify_token = frappe.db.get_single_value("WA Settings", "webhook_verify_token")
			if not verify_token:
				checks["webhook_verify_configured"] = False
				issues.append(
					{
						"step": "local_webhook",
						"severity": "warning",
						"code": None,
						"title": _("Webhook Verify Token is not set in WA Settings"),
						"detail": _("WA Settings.webhook_verify_token is empty on this site."),
						"action": _("Ask your site administrator to verify the Meta webhook configuration."),
					}
				)
	except Exception:
		pass
	if not checks["webhook_signature_configured"]:
		issues.append({
			"step": "local_webhook_signature",
			"severity": "error",
			"code": None,
			"title": _("Meta webhook signature verification is unavailable"),
			"detail": _("This site needs the Meta App Secret to accept inbound WhatsApp events."),
			"action": _("Ask your site administrator to configure the Meta App Secret in WA Settings."),
		})

	if token and (not waba_id or not app_id):
		issues.append(
			{
				"step": "webhook_subscription",
				"severity": "error",
				"code": None,
				"title": _("Webhook subscription could not be verified"),
				"detail": _("The WhatsApp Business Account ID or Meta App ID is missing."),
				"action": _("Verify the IDs on the WhatsApp account or reconnect through Embedded Signup."),
			}
		)

	if phone_number_id and token:
		try:
			phone_info = _graph(
				"GET",
				f"https://graph.facebook.com/{version}/{phone_number_id}",
				params={
					"fields": "display_phone_number,status,code_verification_status,quality_rating,name_status,is_on_biz_app,platform_type,webhook_configuration"
				},
				token=token,
			)
			phone_status = str(phone_info.get("status") or "").upper()
			checks["phone_status"] = phone_status
			checks["quality_rating"] = str(phone_info.get("quality_rating") or "")
			checks["code_verification_status"] = str(phone_info.get("code_verification_status") or "")
			webhook_cfg = phone_info.get("webhook_configuration") or {}
			if isinstance(webhook_cfg, dict) and webhook_cfg.get("override_callback_uri"):
				checks["override_callback_uri"] = str(webhook_cfg["override_callback_uri"])
			if phone_status and phone_status != "CONNECTED":
				issues.append(
					{
						"step": "phone_status",
						"severity": "error" if phone_status in ("DISCONNECTED", "BANNED", "UNVERIFIED") else "warning",
						"code": None,
						"title": _("Phone number status in Meta is {0}").format(phone_status),
						"detail": _("Meta reports this phone number is currently {0} instead of CONNECTED.").format(phone_status),
						"action": _(
							"Check WhatsApp Manager → Phone Numbers for verification, display name review, or account restrictions."
						),
					}
				)
		except EmbeddedSignupError as exc:
			_log_meta(exc.detail)
			if not any(i.get("step") == "phone_registration" for i in issues):
				issues.append(classify_meta_issue("phone_status", exc))

	if waba_id and app_id and token:
		try:
			subs = _graph(
				"GET",
				f"https://graph.facebook.com/{version}/{waba_id}/subscribed_apps",
				token=token,
			)
			rows = subs.get("data") or []
			app_found = False
			other_apps: list[str] = []
			for row in rows:
				if not isinstance(row, dict):
					continue
				app_data = row.get("whatsapp_business_api_data") or {}
				sub_id = str(app_data.get("id") or row.get("id") or "")
				sub_name = str(app_data.get("name") or row.get("name") or sub_id)
				override_uri = str(row.get("override_callback_uri") or "")
				if sub_id == str(app_id):
					app_found = True
					if override_uri:
						checks["override_callback_uri"] = override_uri
				elif sub_id:
					other_apps.append(sub_name or sub_id)
			checks["app_subscribed"] = app_found
			checks["other_subscribed_apps"] = other_apps
			if not app_found and not any(i.get("step") == "webhook_subscription" for i in issues):
				issues.append(
					{
						"step": "webhook_subscription",
						"severity": "error",
						"code": None,
						"title": _("Nudg Meta App is not subscribed to this WABA"),
						"detail": _(
							"Meta's subscribed_apps list for WABA {0} does not include Nudg's App ID ({1})."
						).format(waba_id, app_id or "unset"),
						"action": _(
							"Click Retry Webhook Subscription or reconnect via Embedded Signup. Also verify your Meta App Dashboard has the 'messages' webhook field subscribed."
						),
					}
				)
			if checks["override_callback_uri"]:
				issues.append(
					{
						"step": "webhook_override",
						"severity": "warning",
						"code": None,
						"title": _("Webhook URL override is set in Meta"),
						"detail": _("Meta has an override_callback_uri configured: {0}").format(
							checks["override_callback_uri"]
						),
						"action": _(
							"If inbound messages are going to another system (e.g. ERPNext or Interakt), remove or update the override URL in Meta so webhooks reach Nudg."
						),
					}
				)
			elif other_apps and not app_found:
				issues.append(
					{
						"step": "other_app_subscribed",
						"severity": "warning",
						"code": None,
						"title": _("WABA is currently subscribed to another Meta app"),
						"detail": _("Currently subscribed app(s): {0}").format(", ".join(other_apps)),
						"action": _(
							"Subscribe Nudg's Meta App to this WABA, or remove conflicting app subscriptions if using the same Meta App."
						),
					}
				)
		except EmbeddedSignupError as exc:
			_log_meta(exc.detail)
			if not any(i.get("step") == "webhook_subscription" for i in issues):
				issues.append(classify_meta_issue("webhook_subscription", exc))

	deduped: list[dict[str, Any]] = []
	seen: set[tuple[str, str]] = set()
	for item in issues:
		key = (str(item.get("step") or ""), str(item.get("title") or ""))
		if key not in seen:
			seen.add(key)
			deduped.append(item)

	has_error = any(item.get("severity") == "error" for item in deduped)
	has_warning = any(item.get("severity") == "warning" for item in deduped)
	health = "error" if has_error else ("warning" if has_warning else "ready")
	return {
		"ready": not has_error,
		"health": health,
		"issues": deduped,
		"checks": checks,
	}


def diagnose_account(account_name: str, retry_subscribe: bool = False) -> dict[str, Any]:
	"""Run live Meta diagnostics for a saved WA Account and optionally retry webhook subscription."""
	doc = frappe.get_doc("WA Account", account_name)
	token = ""
	if hasattr(doc, "get_password"):
		token = (doc.get_password("access_token", raise_exception=False) or "").strip()
	waba_id = str(doc.get("business_id") or "").strip()
	phone_number_id = str(doc.get("phone_id") or "").strip()
	app_id = str(doc.get("app_id") or "").strip()
	if not app_id and frappe.db.exists("DocType", SETTINGS_DOCTYPE):
		app_id = str(frappe.db.get_single_value(SETTINGS_DOCTYPE, "app_id") or "").strip()
	version = GRAPH_DEFAULT
	if frappe.db.exists("DocType", SETTINGS_DOCTYPE):
		version = str(frappe.db.get_single_value(SETTINGS_DOCTYPE, "graph_api_version") or GRAPH_DEFAULT).strip() or GRAPH_DEFAULT

	setup_issues: list[dict[str, Any]] = []
	if not token:
		setup_issues.append(
			{
				"step": "token",
				"severity": "error",
				"code": None,
				"title": _("Access token is missing on this WA Account"),
				"detail": _("No Meta access token is stored for {0}.").format(doc.name),
				"action": _("Reconnect the number via Embedded Signup or paste a valid permanent token."),
			}
		)
	elif retry_subscribe and waba_id:
		try:
			subscribe_app(waba_id, token, version)
		except EmbeddedSignupError as exc:
			_log_meta(exc.detail)
			setup_issues.append(classify_meta_issue("webhook_subscription", exc))

	result = diagnose_connection(
		waba_id=waba_id,
		phone_number_id=phone_number_id,
		token=token,
		app_id=app_id,
		version=version,
		setup_issues=setup_issues,
	)
	result["account"] = doc.name
	result["account_name"] = doc.get("account_name") or doc.name
	result["payment_ok"] = _refresh_payment_status(doc, token, version)
	return result


def _refresh_payment_status(doc, token: str, version: str) -> bool | None:
	"""Re-check payment health and store it, so a stale send block can be cleared.

	An unanswered check (None) leaves the stored state untouched."""
	if not token:
		return None
	meta = frappe.get_meta("WA Account")
	if not meta.get_field("payment_ok"):
		return None
	health_id = str(doc.get("messaging_account_id") or doc.get("business_id") or "").strip()
	payment_ok = check_waba_payment_method(health_id, token, version) if health_id else None
	if payment_ok is None:
		return None
	updates = {"payment_ok": 1 if payment_ok else 0}
	if meta.get_field("payment_checked_on"):
		updates["payment_checked_on"] = frappe.utils.now_datetime()
	frappe.db.set_value("WA Account", doc.name, updates, update_modified=False)
	return payment_ok


def _mobile_title(display: str | None) -> str:
	"""Turn Meta's display phone number into the WA Account title."""
	text = (display or "").strip()
	digits = re.sub(r"\D", "", text)
	if not digits:
		return ""
	if text.startswith("+"):
		return f"+{digits}"
	return digits


def _display_phone_number(phone_number_id: str, token: str, version: str) -> str:
	try:
		body = _graph(
			"GET",
			f"https://graph.facebook.com/{version}/{phone_number_id}",
			params={"fields": "display_phone_number"},
			token=token,
		)
	except EmbeddedSignupError as exc:
		_log_meta(exc.detail)
		return ""
	return _mobile_title(str((body or {}).get("display_phone_number") or ""))


def _account_title(phone_number_id: str, token: str, version: str, found: dict[str, Any] | None) -> str:
	"""Name a new account after the mobile number, never `WhatsApp` plus the phone-id suffix."""
	title = _display_phone_number(phone_number_id, token, version)
	if not title and found:
		title = _mobile_title(str(found.get("display_phone_number") or ""))
	return title or phone_number_id


def _log_meta(detail: str) -> None:
	try:
		frappe.log_error(message=redact(detail)[:14000], title="WhatsApp setup")
	except Exception:
		return


# Meta returns these. After Embedded Signup they stay as stored.
_LOCKED_ACCOUNT_FIELDS = ("account_name", "business_id", "phone_id", "app_id")
_LOCKED_ACCOUNT_SECRETS = ("access_token", "two_step_pin")
_LOCKED_ACCOUNT_LABELS = {
	"account_name": "Account name",
	"business_id": "Business ID",
	"phone_id": "Phone ID",
	"app_id": "App ID",
	"access_token": "Access token",
	"two_step_pin": "Two-step PIN",
}


def meta_has_embedded_signup() -> bool:
	try:
		return bool(frappe.get_meta("WA Account").get_field("embedded_signup"))
	except Exception:
		return False


def lock_embedded_signup_account(doc, method=None):
	"""Refuse edits to the Meta details Embedded Signup stored."""
	if doc.flags.get("allow_embedded_credential_update") or doc.is_new():
		return
	if not meta_has_embedded_signup() or not frappe.utils.cint(doc.get("embedded_signup")):
		return
	previous = frappe.db.get_value(
		"WA Account",
		doc.name,
		["embedded_signup", *_LOCKED_ACCOUNT_FIELDS],
		as_dict=True,
	)
	if not previous or not frappe.utils.cint(previous.get("embedded_signup")):
		return
	doc.embedded_signup = 1
	meta = frappe.get_meta("WA Account")
	changed = [
		_(_LOCKED_ACCOUNT_LABELS[field])
		for field in _LOCKED_ACCOUNT_FIELDS
		if (doc.get(field) or "") != (previous.get(field) or "")
	]
	for field in _LOCKED_ACCOUNT_SECRETS:
		if meta.get_field(field) and _secret_changed(doc, field):
			changed.append(_(_LOCKED_ACCOUNT_LABELS[field]))
	if changed:
		frappe.throw(
			_("This number was connected with Embedded Signup. {0} cannot be changed.").format(", ".join(changed))
		)


def block_embedded_signup_rename(doc, method=None, old=None, new=None, merge=False):
	"""The account name is the mobile number Embedded Signup stored."""
	if doc.flags.get("allow_embedded_credential_update"):
		return
	if not meta_has_embedded_signup() or not frappe.utils.cint(doc.get("embedded_signup")):
		return
	if old and new and str(old) != str(new):
		frappe.throw(_("This number was connected with Embedded Signup. Its name cannot be changed."))


def _secret_changed(doc, fieldname: str) -> bool:
	incoming = doc.get(fieldname)
	if incoming in (None, "") or set(str(incoming)) == {"*"}:
		return False
	from frappe.utils.password import get_decrypted_password

	stored = get_decrypted_password("WA Account", doc.name, fieldname, raise_exception=False) or ""
	return str(incoming) != str(stored)


def _assert_existing_account_manager(phone_id: str) -> None:
	from nudg.security import is_account_manager

	existing = frappe.db.get_value("WA Account", {"phone_id": phone_id}, "name")
	if existing and not is_account_manager(existing):
		frappe.throw(_("You do not have permission to reconnect this WhatsApp number."), frappe.PermissionError)


def _upsert_account(
	account_name: str,
	phone_id: str,
	business_id: str,
	access_token: str,
	app_id: str,
	pin: str,
	coexistence: bool = False,
	platform_type: str = "",
	messaging_account_id: str = "",
	payment_ok: bool | None = None,
	meta_phone_status: str = "",
	code_verification_status: str = "",
	display_phone_number: str = "",
) -> str:
	existing = frappe.db.get_value("WA Account", {"phone_id": phone_id}, "name")
	if existing:
		_assert_existing_account_manager(phone_id)
		doc = frappe.get_doc("WA Account", existing)
	else:
		title = account_name
		if title and frappe.db.exists("WA Account", title):
			title = f"{account_name} {phone_id}"
		doc = frappe.get_doc({"doctype": "WA Account", "account_name": title, "status": "Active"})
	doc.account_name = doc.account_name or account_name
	doc.phone_id = phone_id
	doc.business_id = business_id
	doc.access_token = access_token
	doc.app_id = app_id
	doc.status = "Active"
	# Embedded Signup is the only writer of these Meta fields after this save.
	doc.flags.allow_embedded_credential_update = True
	meta = frappe.get_meta("WA Account")
	if meta.get_field("app") and not doc.get("app"):
		doc.app = "nudg" if "nudg" in frappe.get_installed_apps() else "whatsapp"
	if meta.get_field("disabled"):
		doc.disabled = 0
	if meta.get_field("embedded_signup"):
		doc.embedded_signup = 1
	if pin and meta.get_field("two_step_pin"):
		doc.two_step_pin = pin
	if meta.get_field("coexistence"):
		doc.coexistence = 1 if coexistence else 0
	if platform_type and meta.get_field("platform_type"):
		doc.platform_type = platform_type
	if messaging_account_id and meta.get_field("messaging_account_id"):
		doc.messaging_account_id = messaging_account_id
	if meta.get_field("payment_ok") and payment_ok is not None:
		doc.payment_ok = 1 if payment_ok else 0
	if meta.get_field("payment_checked_on") and payment_ok is not None:
		doc.payment_checked_on = frappe.utils.now_datetime()
	if meta_phone_status and meta.get_field("meta_phone_status"):
		doc.meta_phone_status = meta_phone_status
	if code_verification_status and meta.get_field("code_verification_status"):
		doc.code_verification_status = code_verification_status
	if display_phone_number and meta.get_field("display_phone_number"):
		doc.display_phone_number = display_phone_number
	if existing:
		doc.save(ignore_permissions=True)
	else:
		doc.insert(ignore_permissions=True)
	from nudg.security import ensure_account_user_permission

	ensure_account_user_permission(doc.name, frappe.session.user)
	frappe.db.commit()
	return doc.name

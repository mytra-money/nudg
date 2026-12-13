# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import re
import secrets
from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.model.document import Document


def _domain_host(value: str) -> str:
	try:
		parsed = urlparse(value if "://" in value else f"//{value}")
	except ValueError:
		return ""
	host = (parsed.hostname or "").lower().rstrip(".")
	return host if re.fullmatch(r"[a-z0-9.-]+", host) else ""


class NudgInbox(Document):
	def before_insert(self) -> None:
		self._ensure_tokens()

	def validate(self) -> None:
		self._ensure_tokens()
		account = self.get("whatsapp_fallback_account")
		if account and (
			self.is_new()
			or self.has_value_changed("whatsapp_fallback_account")
			or self.has_value_changed("nudg_company")
		):
			from nudg.security import get_user_wa_accounts
			from nudg.services.widget_handoff import handoff_url

			if account not in get_user_wa_accounts():
				frappe.throw(_("You do not have access to this WhatsApp account."), frappe.PermissionError)
			if not handoff_url(account, self.get("nudg_company")):
				frappe.throw(_("Choose an active WhatsApp number with a display phone number from this company."))

	def _ensure_tokens(self) -> None:
		if not self.website_token:
			self.website_token = f"wgt_{secrets.token_urlsafe(18)}"
		if not self.hmac_secret:
			self.hmac_secret = secrets.token_urlsafe(32)

	def allowed_origins(self) -> list[str]:
		raw = (self.allowed_domains or "").replace(",", "\n").splitlines()
		return [line.strip().lower() for line in raw if line.strip()]

	def allows_origin(self, origin: str | None) -> bool:
		domains = self.allowed_origins()
		if not domains:
			return True
		if not origin:
			return False
		host = _domain_host(origin)
		for allowed in domains:
			allowed_host = _domain_host(allowed)
			if allowed_host and (host == allowed_host or host.endswith(f".{allowed_host}")):
				return True
		return False

	def frame_ancestors(self) -> str:
		"""Allow this site and the configured embedding hosts."""
		domains = self.allowed_origins()
		if not domains:
			return ""
		sources = ["'self'"]
		for allowed in domains:
			host = _domain_host(allowed)
			if host:
				sources.append(host + ":*")
				if "." in host and not re.fullmatch(r"[0-9.]+", host):
					sources.append("*." + host + ":*")
		return "frame-ancestors " + " ".join(sources)

	def to_public_config(self) -> dict:
		from nudg.services.widget_handoff import handoff_url

		whatsapp_url = handoff_url(self.get("whatsapp_fallback_account"), self.get("nudg_company"))
		return {
			"inbox_name": self.inbox_name,
			"welcome_title": self.welcome_title or self.inbox_name,
			"welcome_tagline": self.welcome_tagline or "Ask us anything. We typically reply in a few minutes.",
			"widget_color": self.widget_color or "#16a34a",
			"pre_chat_enabled": bool(self.pre_chat_enabled),
			"whatsapp_enabled": bool(whatsapp_url),
			"whatsapp_url": whatsapp_url,
		}

# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import secrets

import frappe
from frappe.model.document import Document

from nudg.integrations.erpnext.safety import SiteURLError, validate_site_url
from nudg.services.channel_addons import validate_channel_links


class NudgExternalSite(Document):
	def before_insert(self) -> None:
		if not self.inbound_secret:
			self.inbound_secret = secrets.token_urlsafe(24)

	def validate(self) -> None:
		if self.site_url:
			allow_http = bool(frappe.conf.get("developer_mode") or frappe.in_test)
			try:
				self.site_url = validate_site_url(
					self.site_url,
					allow_http=allow_http,
					allow_loopback=allow_http,
				)
			except SiteURLError as exc:
				frappe.throw(str(exc), frappe.ValidationError)

		validate_channel_links(self)

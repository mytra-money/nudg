# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document


class WASignupSettings(Document):
	def before_validate(self) -> None:
		if not self.enabled:
			self.flags.ignore_mandatory = True

	def validate(self) -> None:
		if not self.enabled:
			return

		self.app_id = (self.app_id or "").strip()
		self.config_id = (self.config_id or "").strip()
		self.graph_api_version = (self.graph_api_version or "").strip()
		if not re.fullmatch(r"[0-9]+", self.app_id):
			frappe.throw(_("Enter the numeric Meta App ID."))
		if not re.fullmatch(r"[0-9]+", self.config_id):
			frappe.throw(_("Enter the numeric Embedded Signup configuration ID."))
		if not re.fullmatch(r"v[0-9]+\.[0-9]+", self.graph_api_version):
			frappe.throw(_("Graph API version should look like v26.0."))

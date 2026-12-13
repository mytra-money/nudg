# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import secrets

import frappe
from frappe import _
from frappe.model.document import Document


class NudgConversation(Document):
	def before_insert(self) -> None:
		if not self.pubsub_token:
			self.pubsub_token = f"pt_{secrets.token_urlsafe(24)}"

	def validate(self) -> None:
		if self.csat_rating is not None and self.csat_rating != 0:
			rating = int(self.csat_rating)
			if rating < 1 or rating > 5:
				frappe.throw(_("CSAT rating must be between 1 and 5."), frappe.ValidationError)

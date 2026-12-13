# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document


class NudgCompany(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		company_name: DF.Data
		country: DF.Link | None
		currency: DF.Link | None
		industry: DF.Data | None
		owner_user: DF.Link | None
		status: DF.Literal["Active", "Suspended"]
		timezone: DF.Data | None
	# end: auto-generated types

	def validate(self) -> None:
		self.company_name = (self.company_name or "").strip()
		if not self.company_name:
			frappe.throw(_("Company Name is required."))
		if not self.owner_user and frappe.session.user not in ("Guest", None):
			self.owner_user = frappe.session.user

	def after_insert(self) -> None:
		if self.owner_user and self.owner_user != "Administrator":
			from nudg.security import ensure_company_user_permission

			ensure_company_user_permission(self.name, self.owner_user)

	def on_update(self) -> None:
		from nudg.security import clear_company_caches

		clear_company_caches()

	def on_trash(self) -> None:
		from nudg.security import clear_company_caches

		clear_company_caches()

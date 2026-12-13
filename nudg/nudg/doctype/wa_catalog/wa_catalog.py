# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class WACatalog(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		catalog_name: DF.Data
		description: DF.SmallText | None
		is_cart_enabled: DF.Check
		is_catalog_visible: DF.Check
		is_connected: DF.Check
		last_synced_on: DF.Datetime | None
		meta_catalog_id: DF.Data | None
		status: DF.Literal["Draft", "Active", "Archived"]
		sync_error: DF.SmallText | None
		sync_status: DF.Literal["Not Synced", "Pending", "Synced", "Error"]
		whatsapp_account: DF.Link
	# end: auto-generated types

	def validate(self):
		if not self.is_new() and self.has_value_changed("whatsapp_account"):
			frappe.throw(
				_(
					"WhatsApp Account cannot be changed after a catalog is created. Create a new catalog for {0} instead."
				).format(self.whatsapp_account)
			)
		self.meta_catalog_id = (self.meta_catalog_id or "").strip() or None
		if self.meta_catalog_id and not self.meta_catalog_id.isdigit():
			frappe.throw(
				_("Meta Catalog ID must be the numeric id from Meta Commerce Manager, not {0}.").format(
					self.meta_catalog_id
				)
			)
		if self.meta_catalog_id:
			duplicate = frappe.db.get_value(
				"WA Catalog",
				{
					"meta_catalog_id": self.meta_catalog_id,
					"whatsapp_account": self.whatsapp_account,
					"name": ["!=", self.name or ""],
				},
				"name",
			)
			if duplicate:
				frappe.throw(
					_("Catalog {0} already uses Meta Catalog ID {1} on this WhatsApp account.").format(
						duplicate, self.meta_catalog_id
					)
				)

	def on_update(self):
		if self.has_value_changed("whatsapp_account"):
			# User Permission filters products by their own account column.
			frappe.db.set_value(
				"WA Catalog Item",
				{"catalog": self.name},
				"whatsapp_account",
				self.whatsapp_account,
				update_modified=False,
			)

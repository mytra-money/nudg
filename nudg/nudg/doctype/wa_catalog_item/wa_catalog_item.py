# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

# Changing any of these makes the Meta copy stale until the next push.
META_FIELDS = (
	"item_name",
	"meta_retailer_id",
	"description",
	"price",
	"currency",
	"availability",
	"condition",
	"brand",
	"product_url",
	"image",
	"image_url",
	"status",
)


class WACatalogItem(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		availability: DF.Literal["in stock", "out of stock", "preorder", "available for order", "discontinued"]
		brand: DF.Data | None
		catalog: DF.Link
		condition: DF.Literal["new", "refurbished", "used"]
		currency: DF.Link | None
		description: DF.SmallText | None
		image: DF.AttachImage | None
		image_url: DF.Data | None
		item_name: DF.Data
		last_synced_on: DF.Datetime | None
		meta_product_id: DF.Data | None
		meta_retailer_id: DF.Data | None
		price: DF.Currency
		product_url: DF.Data | None
		sku: DF.Data | None
		sort_order: DF.Int
		status: DF.Literal["Active", "Inactive"]
		sync_error: DF.SmallText | None
		sync_status: DF.Literal["Not Synced", "Synced", "Error", "Removed from Meta"]
		whatsapp_account: DF.Link | None
	# end: auto-generated types

	def validate(self):
		self._set_whatsapp_account()
		self._set_retailer_id()
		self._sync_from_erpnext_item()
		self._mark_stale()

	def _set_whatsapp_account(self):
		"""Keep the item on the same WhatsApp account as its catalog."""
		catalog = getattr(self, "catalog", None)
		if not catalog:
			return
		self.whatsapp_account = frappe.db.get_value("WA Catalog", catalog, "whatsapp_account") or None

	def _set_retailer_id(self):
		retailer_id = (getattr(self, "meta_retailer_id", None) or getattr(self, "sku", None) or "").strip()
		if not retailer_id:
			return
		self.meta_retailer_id = retailer_id
		duplicate = frappe.db.get_value(
			"WA Catalog Item",
			{"catalog": self.catalog, "meta_retailer_id": retailer_id, "name": ["!=", self.name or ""]},
			"item_name",
		)
		if duplicate:
			frappe.throw(
				_("Retailer ID {0} is already used by {1} in this catalog.").format(retailer_id, duplicate)
			)

	def _mark_stale(self):
		before = getattr(self, "_doc_before_save", None)
		if before is None or self.flags.from_meta:
			return
		if any(before.get(field) != self.get(field) for field in META_FIELDS):
			self.sync_status = "Not Synced"
			self.sync_error = None

	def _sync_from_erpnext_item(self):
		"""Fill empty fields from a linked ERPNext Item when the optional link is set."""
		item_ref = getattr(self, "erpnext_item", None) or getattr(self, "item_code", None)
		if not item_ref or not frappe.db.exists("DocType", "Item") or not frappe.db.exists("Item", item_ref):
			return

		item = frappe.db.get_value("Item", item_ref, ["item_code", "item_name", "description", "image"], as_dict=True)
		self.item_name = self.item_name or item.item_name or item.item_code
		self.description = self.description or item.description
		self.image = self.image or item.image
		self.sku = self.sku or item.item_code
		if not self.meta_retailer_id:
			self.meta_retailer_id = self.sku

		if not self.price and frappe.db.exists("DocType", "Item Price"):
			price_row = frappe.db.get_value(
				"Item Price",
				{"item_code": item_ref, "selling": 1},
				["price_list_rate", "currency"],
				as_dict=True,
			)
			if price_row:
				self.price = price_row.price_list_rate
				self.currency = price_row.currency or self.currency

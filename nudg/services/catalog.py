# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Catalog management, SPM/MPM interactive builders, and inbound cart order parsing."""

from __future__ import annotations

import logging
import re
from typing import Any

import frappe
import requests
from frappe import _

from nudg.integrations.whatsapp import catalog_adapter

# Meta refused the call, or the data is not ready for Meta. Both carry a readable message.
SYNC_ERRORS = (catalog_adapter.CatalogSyncError, requests.RequestException)

logger = logging.getLogger("nudg.services.catalog")

CATALOG_FIELDS = [
	"name",
	"catalog_name",
	"whatsapp_account",
	"status",
	"meta_catalog_id",
	"is_connected",
	"is_catalog_visible",
	"is_cart_enabled",
	"sync_status",
	"sync_error",
	"last_synced_on",
	"description",
	"modified",
]
ITEM_FIELDS = [
	"name",
	"catalog",
	"whatsapp_account",
	"item_name",
	"meta_retailer_id",
	"sku",
	"description",
	"price",
	"currency",
	"availability",
	"condition",
	"brand",
	"product_url",
	"image",
	"image_url",
	"meta_product_id",
	"status",
	"sync_status",
	"sync_error",
	"last_synced_on",
	"sort_order",
]
CATALOG_STATUSES = ("Draft", "Active", "Archived")
ITEM_STATUSES = ("Active", "Inactive")
# Text fields an update may change. A value of None leaves the field as it is.
ITEM_TEXT_FIELDS = (
	"item_name",
	"meta_retailer_id",
	"sku",
	"description",
	"currency",
	"availability",
	"condition",
	"brand",
	"product_url",
	"image",
	"image_url",
)


def _truthy(value: Any) -> bool:
	if isinstance(value, str):
		return value.strip().lower() not in ("", "0", "false", "no")
	return bool(value)


def _clean(value: Any) -> str:
	return "" if value is None else str(value).strip()


def _price(value: Any) -> float:
	if value in (None, ""):
		return 0.0
	try:
		amount = float(value)
	except (TypeError, ValueError):
		frappe.throw(_("Price must be a number."))
	if amount < 0:
		frappe.throw(_("Price cannot be negative."))
	return amount


def assert_account_access(account: str | None) -> str:
	"""Catalog changes need manager rights on the WhatsApp account."""
	from nudg.security import is_account_manager

	account = _clean(account)
	if not account:
		frappe.throw(_("Choose a WhatsApp account for this catalog."))
	if not frappe.db.exists("WA Account", account):
		frappe.throw(_("WhatsApp Account {0} was not found.").format(account))
	if not is_account_manager(account):
		frappe.throw(_("You cannot change WhatsApp Account {0}.").format(account), frappe.PermissionError)
	return account


def list_catalogs(account: str | None = None, start: int | None = 0, limit: int | None = None) -> list[dict]:
	from nudg.paging import page_limit, page_start

	frappe.has_permission("WA Catalog", "read", throw=True)
	filters = {"whatsapp_account": account} if account else {}
	return frappe.get_list(
		"WA Catalog",
		filters=filters,
		fields=CATALOG_FIELDS,
		order_by="modified desc",
		limit_start=page_start(start),
		limit_page_length=page_limit(limit, default=50, maximum=50),
	)


def list_items(
	catalog: str | None = None,
	status: str | None = "Active",
	start: int | None = 0,
	limit: int | None = None,
	account: str | None = None,
) -> list[dict]:
	from nudg.paging import page_limit, page_start

	frappe.has_permission("WA Catalog Item", "read", throw=True)
	filters: dict = {"whatsapp_account": account} if account else {}
	if catalog:
		filters["catalog"] = catalog
	if status:
		filters["status"] = status
	rows = frappe.get_list(
		"WA Catalog Item",
		filters=filters,
		fields=ITEM_FIELDS,
		order_by="sort_order asc, modified desc",
		limit_start=page_start(start),
		limit_page_length=page_limit(limit, default=200, maximum=500),
	)
	catalog_names = list({row.get("catalog") for row in rows if row.get("catalog")})
	catalogs: dict[str, dict] = {}
	if catalog_names:
		for catalog_row in frappe.get_list(
			"WA Catalog",
			filters={"name": ["in", catalog_names]},
			fields=["name", "catalog_name", "meta_catalog_id", "whatsapp_account"],
			limit_page_length=len(catalog_names),
		):
			catalogs[catalog_row.name] = catalog_row
	visible = []
	for row in rows:
		catalog_row = catalogs.get(row.get("catalog"))
		if not catalog_row or catalog_row.get("whatsapp_account") != row.get("whatsapp_account"):
			continue
		row["catalog_name"] = catalog_row.get("catalog_name")
		row["meta_catalog_id"] = catalog_row.get("meta_catalog_id")
		visible.append(row)
	return visible


def request_sync(catalog: str) -> dict:
	if not catalog:
		frappe.throw(_("Catalog is required."))
	account = frappe.db.get_value("WA Catalog", catalog, "whatsapp_account")
	if account:
		assert_account_access(account)
	return catalog_adapter.sync_catalog(catalog)


def pull_from_meta(account: str) -> dict:
	"""Import the catalogs connected to this account on Meta, with their products."""
	assert_account_access(account)
	frappe.has_permission("WA Catalog", "create", throw=True)
	try:
		return catalog_adapter.pull_account(account)
	except SYNC_ERRORS as exc:
		frappe.log_error(title="WhatsApp catalog pull failed", message=frappe.get_traceback())
		frappe.throw(catalog_adapter._error_text(exc), title=_("Catalogs were not pulled from Meta"))


def _catalog_dict(name: str, sync: dict | None = None) -> dict:
	row = frappe.db.get_value("WA Catalog", name, CATALOG_FIELDS, as_dict=True) or {"name": name}
	if sync is not None:
		row["sync"] = sync
	return row


def create_catalog(
	catalog_name: str,
	whatsapp_account: str | None = None,
	description: str | None = None,
	status: str | None = None,
	meta_catalog_id: str | None = None,
	is_catalog_visible: Any = 1,
	is_cart_enabled: Any = 1,
	submit_to_meta: Any = 1,
) -> dict:
	"""Create a catalog. With submit_to_meta it is created or connected on Meta right away."""
	frappe.has_permission("WA Catalog", "create", throw=True)
	catalog_name = _clean(catalog_name)
	if not catalog_name:
		frappe.throw(_("Catalog name is required."))
	if frappe.db.exists("WA Catalog", catalog_name):
		frappe.throw(_("A catalog named {0} already exists.").format(catalog_name))
	doc = frappe.get_doc(
		{
			"doctype": "WA Catalog",
			"catalog_name": catalog_name,
			"whatsapp_account": assert_account_access(whatsapp_account),
			"description": _clean(description),
			"status": status if status in CATALOG_STATUSES else "Draft",
			"meta_catalog_id": _clean(meta_catalog_id) or None,
			"is_catalog_visible": 1 if _truthy(is_catalog_visible) else 0,
			"is_cart_enabled": 1 if _truthy(is_cart_enabled) else 0,
		}
	)
	doc.insert()
	sync = catalog_adapter.sync_catalog(doc.name) if _truthy(submit_to_meta) else None
	return _catalog_dict(doc.name, sync)


def update_catalog(
	name: str,
	catalog_name: str | None = None,
	whatsapp_account: str | None = None,
	description: str | None = None,
	status: str | None = None,
	meta_catalog_id: str | None = None,
	is_catalog_visible: Any = None,
	is_cart_enabled: Any = None,
	submit_to_meta: Any = 1,
) -> dict:
	"""Change only the fields that were sent. None leaves a field as it is."""
	doc = frappe.get_doc("WA Catalog", name)
	frappe.has_permission("WA Catalog", "write", doc=doc, throw=True)
	assert_account_access(doc.whatsapp_account)

	new_name = _clean(catalog_name)
	if new_name and new_name != doc.name:
		if frappe.db.exists("WA Catalog", new_name):
			frappe.throw(_("A catalog named {0} already exists.").format(new_name))
		from frappe.model.rename_doc import rename_doc

		rename_doc("WA Catalog", doc.name, new_name, show_alert=False)
		doc = frappe.get_doc("WA Catalog", new_name)

	if whatsapp_account is not None and _clean(whatsapp_account) != doc.whatsapp_account:
		frappe.throw(
			_(
				"WhatsApp Account cannot be changed after a catalog is created. Create a new catalog for {0} instead."
			).format(_clean(whatsapp_account))
		)
	if description is not None:
		doc.description = _clean(description)
	if status in CATALOG_STATUSES:
		doc.status = status
	if meta_catalog_id is not None:
		doc.meta_catalog_id = _clean(meta_catalog_id) or None
	if is_catalog_visible is not None:
		doc.is_catalog_visible = 1 if _truthy(is_catalog_visible) else 0
	if is_cart_enabled is not None:
		doc.is_cart_enabled = 1 if _truthy(is_cart_enabled) else 0
	doc.save()
	sync = catalog_adapter.sync_catalog(doc.name) if _truthy(submit_to_meta) else None
	return _catalog_dict(doc.name, sync)


def delete_catalog(name: str) -> dict:
	"""Unlink the catalog from WhatsApp on Meta, then delete it and its products here."""
	doc = frappe.get_doc("WA Catalog", name)
	frappe.has_permission("WA Catalog", "delete", doc=doc, throw=True)
	assert_account_access(doc.whatsapp_account)
	try:
		catalog_adapter.disconnect_catalog(doc)
	except SYNC_ERRORS as exc:
		frappe.throw(
			_("Meta did not unlink this catalog, so it was not deleted: {0}").format(catalog_adapter._error_text(exc)),
			title=_("Catalog was not deleted"),
		)
	for item in frappe.get_all("WA Catalog Item", filters={"catalog": doc.name}, pluck="name"):
		frappe.delete_doc("WA Catalog Item", item, ignore_permissions=True, force=True)
	frappe.delete_doc("WA Catalog", doc.name, ignore_permissions=True, force=True)
	return {"name": doc.name, "deleted": True}


def _item_dict(name: str) -> dict:
	return frappe.db.get_value("WA Catalog Item", name, ITEM_FIELDS, as_dict=True) or {"name": name}


def _push_if_linked(doc, submit_to_meta: Any) -> dict:
	if not _truthy(submit_to_meta):
		return _item_dict(doc.name)
	if not frappe.db.get_value("WA Catalog", doc.catalog, "meta_catalog_id"):
		return _item_dict(doc.name)
	catalog_adapter.push_item(doc.name)
	frappe.db.commit()
	return _item_dict(doc.name)


def _apply_item_values(doc, values: dict) -> None:
	for field in ITEM_TEXT_FIELDS:
		if values.get(field) is not None:
			doc.set(field, _clean(values[field]))
	if values.get("price") is not None:
		doc.price = _price(values["price"])
	if values.get("status") in ITEM_STATUSES:
		doc.status = values["status"]
	if not doc.currency:
		doc.currency = "INR"


def create_catalog_item(catalog: str, item_name: str, submit_to_meta: Any = 1, **values: Any) -> dict:
	frappe.has_permission("WA Catalog Item", "create", throw=True)
	catalog = _clean(catalog)
	if not catalog or not frappe.db.exists("WA Catalog", catalog):
		frappe.throw(_("Choose a catalog first."))
	catalog_doc = frappe.get_doc("WA Catalog", catalog)
	frappe.has_permission("WA Catalog", "write", doc=catalog_doc, throw=True)
	assert_account_access(catalog_doc.whatsapp_account)
	if not _clean(item_name):
		frappe.throw(_("Item name is required."))

	doc = frappe.new_doc("WA Catalog Item")
	doc.catalog = catalog
	_apply_item_values(doc, {**values, "item_name": item_name})
	doc.insert()
	return _push_if_linked(doc, submit_to_meta)


def update_catalog_item(name: str, submit_to_meta: Any = 1, **values: Any) -> dict:
	doc = frappe.get_doc("WA Catalog Item", name)
	frappe.has_permission("WA Catalog Item", "write", doc=doc, throw=True)
	assert_account_access(doc.whatsapp_account or frappe.db.get_value("WA Catalog", doc.catalog, "whatsapp_account"))
	if values.get("item_name") is not None and not _clean(values["item_name"]):
		frappe.throw(_("Item name is required."))
	_apply_item_values(doc, values)
	doc.save()
	return _push_if_linked(doc, submit_to_meta)


def delete_catalog_item(name: str) -> dict:
	"""Delete the product on Meta first, so the next pull does not bring it back."""
	doc = frappe.get_doc("WA Catalog Item", name)
	frappe.has_permission("WA Catalog Item", "delete", doc=doc, throw=True)
	assert_account_access(doc.whatsapp_account or frappe.db.get_value("WA Catalog", doc.catalog, "whatsapp_account"))
	try:
		catalog_adapter.delete_remote_item(doc)
	except SYNC_ERRORS as exc:
		frappe.throw(
			_("Meta did not delete this product, so it was kept: {0}").format(catalog_adapter._error_text(exc)),
			title=_("Item was not deleted"),
		)
	frappe.delete_doc("WA Catalog Item", doc.name, ignore_permissions=True, force=True)
	return {"name": doc.name, "deleted": True}

# -----------------------------------------------------------------------------
# Interactive Commerce Message Builders (SPM & MPM)
# -----------------------------------------------------------------------------

def build_spm_payload(
	catalog_id: str,
	product_retailer_id: str,
	body_text: str | None = None,
	footer_text: str | None = None,
) -> dict[str, Any]:
	"""Build Meta Single-Product Message (SPM) interactive payload.

	Args:
		catalog_id: Meta Catalog ID (E.g. "9876543210").
		product_retailer_id: Product SKU or retailer ID in Meta Commerce Manager.
		body_text: Optional text describing the featured product.
		footer_text: Optional footer message (e.g. shipping policy).

	Returns:
		dict: Valid Meta Interactive Product specification dict.
	"""
	if not catalog_id:
		frappe.throw(_("Single-Product Message requires a valid catalog_id."))
	if not product_retailer_id:
		frappe.throw(_("Single-Product Message requires a product_retailer_id."))

	payload: dict[str, Any] = {
		"type": "product",
		"action": {
			"catalog_id": str(catalog_id),
			"product_retailer_id": str(product_retailer_id),
		},
	}
	if body_text:
		payload["body"] = {"text": _limited(body_text, MAX_BODY, _("Message body"))}
	if footer_text:
		payload["footer"] = {"text": _limited(footer_text, MAX_FOOTER, _("Footer"))}

	return payload


# Alias for explicit naming
build_single_product_message = build_spm_payload

# Meta's limits for interactive product messages.
MAX_BODY = 1024
MAX_HEADER = 60
MAX_FOOTER = 60
MAX_SECTION_TITLE = 24


def _limited(text: Any, limit: int, label: str) -> str:
	value = str(text).strip()
	if len(value) > limit:
		frappe.throw(_("{0} can be at most {1} characters for WhatsApp ({2} given).").format(label, limit, len(value)))
	return value


def build_mpm_payload(
	catalog_id: str,
	sections: list[dict[str, Any]],
	body_text: str,
	header_text: str | None = None,
	footer_text: str | None = None,
) -> dict[str, Any]:
	"""Build Meta Multi-Product Message (MPM) interactive payload.

	Args:
		catalog_id: Meta Catalog ID.
		sections: List of section dicts. Each section must have 'title' and
		          either 'product_items' ([{"product_retailer_id": "SKU"}]) or
		          'product_retailer_ids' (["SKU1", "SKU2"]).
		body_text: Main catalog introduction text.
		header_text: Text header. Meta requires it for Multi-Product Messages.
		footer_text: Optional footer text.

	Returns:
		dict: Valid Meta Interactive Product List specification dict.

	Raises:
		frappe.ValidationError if section/item count constraints are violated.
	"""
	if not catalog_id:
		frappe.throw(_("Multi-Product Message requires a valid catalog_id."))
	if not sections:
		frappe.throw(_("Multi-Product Message requires at least one product section."))
	if len(sections) > 10:
		frappe.throw(_("Meta limits Multi-Product Messages to at most 10 sections."))

	total_items = 0
	formatted_sections: list[dict[str, Any]] = []

	for sec in sections:
		title = (sec.get("title") or "").strip()
		if not title and len(sections) > 1:
			frappe.throw(_("Each section needs a title when a Multi-Product Message has more than one section."))
		title = _limited(title or "Products", MAX_SECTION_TITLE, _("Section title"))

		items: list[dict[str, str]] = []
		if "product_items" in sec and isinstance(sec["product_items"], list):
			for it in sec["product_items"]:
				pid = it.get("product_retailer_id") if isinstance(it, dict) else str(it)
				if pid:
					items.append({"product_retailer_id": str(pid)})
		elif "product_retailer_ids" in sec and isinstance(sec["product_retailer_ids"], list):
			for pid in sec["product_retailer_ids"]:
				if pid:
					items.append({"product_retailer_id": str(pid)})

		if not items:
			continue

		total_items += len(items)
		formatted_sections.append({
			"title": title,
			"product_items": items,
		})

	if not formatted_sections:
		frappe.throw(_("No valid products found in sections for Multi-Product Message."))
	if total_items > 30:
		frappe.throw(_("Meta Multi-Product Messages can contain at most 30 products (found {0}).").format(total_items))

	if not (header_text or "").strip():
		frappe.throw(_("Multi-Product Messages need a header. Meta rejects them without one."))

	payload: dict[str, Any] = {
		"type": "product_list",
		"header": {"type": "text", "text": _limited(header_text, MAX_HEADER, _("Header"))},
		"body": {"text": _limited(body_text or "Check out our product catalog", MAX_BODY, _("Message body"))},
		"action": {
			"catalog_id": str(catalog_id),
			"sections": formatted_sections,
		},
	}
	if footer_text:
		payload["footer"] = {"text": _limited(footer_text, MAX_FOOTER, _("Footer"))}

	return payload


# Alias for explicit naming
build_multi_product_message = build_mpm_payload


def send_single_product(
	channel: Any,
	to: str,
	catalog_id: str,
	product_retailer_id: str,
	body_text: str | None = None,
	footer_text: str | None = None,
) -> dict[str, Any]:
	"""Dispatch a Single-Product Message to a customer."""
	payload = build_spm_payload(catalog_id, product_retailer_id, body_text, footer_text)
	channel_doc = _resolve_channel_doc(channel)

	from nudg.integrations.connector.factory import get_connector
	connector = get_connector(channel_doc)
	return connector.send_interactive(channel_doc, to=to, interactive_payload=payload)


def send_multi_product(
	channel: Any,
	to: str,
	catalog_id: str,
	sections: list[dict[str, Any]],
	body_text: str,
	header_text: str | None = None,
	footer_text: str | None = None,
) -> dict[str, Any]:
	"""Dispatch a Multi-Product Message to a customer."""
	payload = build_mpm_payload(catalog_id, sections, body_text, header_text, footer_text)
	channel_doc = _resolve_channel_doc(channel)

	from nudg.integrations.connector.factory import get_connector
	connector = get_connector(channel_doc)
	return connector.send_interactive(channel_doc, to=to, interactive_payload=payload)


# -----------------------------------------------------------------------------
# Inbound Cart / Order Webhook Parser
# -----------------------------------------------------------------------------

def parse_inbound_order(order_data: dict[str, Any]) -> dict[str, Any]:
	"""Parse an incoming Meta 'order' webhook payload into structured cart data.

	Extracts:
	- catalog_id
	- customer_text
	- product_items (product_retailer_id, quantity, item_price, currency, line_total)
	- total_price
	- currency
	- summary_text (markdown formatted chat card representation)
	"""
	catalog_id = str(order_data.get("catalog_id") or "")
	customer_text = (order_data.get("text") or "").strip()
	raw_items = order_data.get("product_items") or []

	parsed_items: list[dict[str, Any]] = []
	total_price = 0.0
	currency = ""

	for item in raw_items:
		if not isinstance(item, dict):
			continue
		ret_id = str(item.get("product_retailer_id") or "")
		try:
			qty = float(item.get("quantity") or 1)
		except (ValueError, TypeError):
			qty = 1.0
		try:
			price = float(item.get("item_price") or 0.0)
		except (ValueError, TypeError):
			price = 0.0

		curr = str(item.get("currency") or "").upper()
		if curr and not currency:
			currency = curr

		line_total = qty * price
		total_price += line_total

		parsed_items.append({
			"product_retailer_id": ret_id,
			"quantity": qty,
			"item_price": price,
			"currency": curr,
			"line_total": line_total,
		})

	# Generate a readable markdown transcript representation
	clean_curr = re.sub(r"[\r\n\t]+", " ", str(currency)).strip()
	summary_lines = [
		f"🛒 Order Placed ({len(parsed_items)} item{'s' if len(parsed_items) != 1 else ''})"
	]
	if catalog_id:
		summary_lines.append(f"Catalog ID: {catalog_id}")

	for it in parsed_items:
		qty_str = str(int(it["quantity"])) if it["quantity"].is_integer() else f"{it['quantity']:.2f}"
		curr_symbol = it["currency"] or clean_curr
		summary_lines.append(f"  • {it['product_retailer_id']} × {qty_str} @ {curr_symbol} {it['item_price']:.2f} = {curr_symbol} {it['line_total']:.2f}")

	curr_total = clean_curr or ""
	summary_lines.append(f"Total: {curr_total} {total_price:.2f}".strip())

	if customer_text:
		summary_lines.append(f"Customer Note: {customer_text}")

	return {
		"catalog_id": catalog_id,
		"customer_text": customer_text,
		"product_items": parsed_items,
		"total_price": total_price,
		"currency": currency,
		"item_count": len(parsed_items),
		"summary_text": "\n".join(summary_lines),
	}


def _resolve_channel_doc(channel: Any) -> Any:
	if isinstance(channel, dict):
		return channel
	if hasattr(channel, "name") or hasattr(channel, "phone_number_id"):
		return channel
	try:
		if isinstance(channel, str) and frappe.db and frappe.db.exists("WA Account", channel):
			return frappe.get_doc("WA Account", channel)
	except Exception:
		pass
	return channel

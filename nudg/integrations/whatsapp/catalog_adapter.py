"""Two-way sync between WA Catalog and Meta Commerce catalogs.

Pull reads the catalogs connected to the WhatsApp Business Account, their
products, and the phone number's commerce settings. Push creates or connects
the catalog, writes commerce settings, and creates or updates products.

All Graph calls go through the official app's client, so they are logged to
WA Log like template calls. Local product edits that are not pushed yet are
never overwritten by a pull.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from urllib.parse import urlparse

import frappe
import requests
from frappe import _
from frappe.utils import flt, get_url, now_datetime

from nudg.integrations.whatsapp import adapter

PRODUCT_FIELDS = (
	"id,retailer_id,name,description,price,currency,availability,condition,brand,url,image_url,visibility"
)
AVAILABILITY = ("in stock", "out of stock", "preorder", "available for order", "discontinued")
CONDITIONS = ("new", "refurbished", "used")
# Meta takes prices in the smallest unit; these currencies have no minor unit.
ZERO_DECIMAL_CURRENCIES = frozenset(
	{"BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "MGA", "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF"}
)
PENDING_PUSH = ("Not Synced", "Error")


class CatalogSyncError(Exception):
	"""A catalog or product is not ready for Meta. The message is shown to the user."""


def _client(account: str):
	return adapter.graph_client(account)


PERMISSION_ERRORS = ("missing permission", "permission missing", "not been approved", "(#200)", "(#10)")


def _error_text(exc: Exception) -> str:
	text = str(getattr(exc, "message", None) or exc or "").strip()
	text = re.sub(r"EAA\w+", "EAA[REDACTED]", text)
	if any(marker in text.lower() for marker in PERMISSION_ERRORS):
		text += " " + _(
			"Catalogs need the catalog_management permission: add it to the Meta app, generate a new "
			"access token with it, and give that user or system user access to the catalog."
		)
	return text[:1000] or _("Meta did not accept the request.")


def _paged(client, endpoint: str, params: dict) -> Iterator[dict]:
	params = dict(params)
	while True:
		result = client._request("GET", endpoint, params=params) or {}
		yield from result.get("data") or []
		paging = result.get("paging") or {}
		after = (paging.get("cursors") or {}).get("after")
		if not paging.get("next") or not after:
			return
		params["after"] = after


def _account_ids(account: str) -> tuple[str, str]:
	row = frappe.db.get_value("WA Account", account, ["business_id", "phone_id"], as_dict=True)
	if not row or not row.business_id:
		raise CatalogSyncError(
			_("WhatsApp Account {0} has no WhatsApp Business Account ID.").format(account)
		)
	return str(row.business_id), str(row.phone_id or "")


def _set_catalog_status(name: str, status: str, error: str | None = None) -> None:
	values = {"sync_status": status, "sync_error": error}
	if status == "Synced":
		values["last_synced_on"] = now_datetime()
	frappe.db.set_value("WA Catalog", name, values, update_modified=False)


# -----------------------------------------------------------------------------
# Commerce settings (stored per phone number on Meta)
# -----------------------------------------------------------------------------


def _read_commerce_settings(client, phone: str) -> dict | None:
	if not phone:
		return None
	rows = (client._request("GET", f"{phone}/whatsapp_commerce_settings") or {}).get("data") or []
	return rows[0] if rows else None


def _store_commerce_settings(account: str, settings: dict) -> None:
	values = {
		"is_cart_enabled": 1 if settings.get("is_cart_enabled") else 0,
		"is_catalog_visible": 1 if settings.get("is_catalog_visible") else 0,
	}
	for name in frappe.get_all("WA Catalog", filters={"whatsapp_account": account}, pluck="name"):
		frappe.db.set_value("WA Catalog", name, values, update_modified=False)


def _push_commerce_settings(client, phone: str, catalog_doc) -> None:
	if not phone:
		return
	client._request(
		"POST",
		f"{phone}/whatsapp_commerce_settings",
		params={
			"is_cart_enabled": "true" if catalog_doc.is_cart_enabled else "false",
			"is_catalog_visible": "true" if catalog_doc.is_catalog_visible else "false",
		},
	)
	_store_commerce_settings(
		catalog_doc.whatsapp_account,
		{"is_cart_enabled": catalog_doc.is_cart_enabled, "is_catalog_visible": catalog_doc.is_catalog_visible},
	)


# -----------------------------------------------------------------------------
# Pull
# -----------------------------------------------------------------------------


def pull_account(account: str) -> dict:
	"""Import every catalog connected to the account's WhatsApp Business Account, with products."""
	client = _client(account)
	waba, phone = _account_ids(account)
	remote = list(_paged(client, f"{waba}/product_catalogs", {"fields": "id,name", "limit": 100}))

	connected: set[str] = set()
	names: list[str] = []
	for row in remote:
		meta_id = str(row.get("id") or "").strip()
		if not meta_id:
			continue
		connected.add(meta_id)
		names.append(_upsert_catalog(account, meta_id, (row.get("name") or meta_id).strip()))
	_mark_disconnected(account, connected)

	warnings: list[str] = []
	try:
		settings = _read_commerce_settings(client, phone)
		if settings:
			_store_commerce_settings(account, settings)
	except requests.RequestException as exc:
		warnings.append(_("Could not read commerce settings: {0}").format(_error_text(exc)))

	results = []
	for name in names:
		try:
			results.append({"catalog": name, **pull_products(name, client=client)})
		except (CatalogSyncError, requests.RequestException) as exc:
			_set_catalog_status(name, "Error", _error_text(exc))
			results.append({"catalog": name, "error": _error_text(exc)})
	frappe.db.commit()
	return {"account": account, "catalogs": results, "total_catalogs": len(names), "warnings": warnings}


def _upsert_catalog(account: str, meta_id: str, meta_name: str) -> str:
	name = frappe.db.get_value("WA Catalog", {"whatsapp_account": account, "meta_catalog_id": meta_id}, "name")
	if not name:
		# Adopt a local catalog of the same name that was never linked to Meta.
		name = frappe.db.get_value(
			"WA Catalog",
			{"whatsapp_account": account, "catalog_name": meta_name, "meta_catalog_id": ["is", "not set"]},
			"name",
		)
	if name:
		doc = frappe.get_doc("WA Catalog", name)
	else:
		doc = frappe.new_doc("WA Catalog")
		doc.catalog_name = meta_name if not frappe.db.exists("WA Catalog", meta_name) else f"{meta_name} ({meta_id})"
		doc.whatsapp_account = account
		doc.status = "Active"
	doc.meta_catalog_id = meta_id
	doc.is_connected = 1
	doc.flags.from_meta = True
	doc.save(ignore_permissions=True)
	return doc.name


def _mark_disconnected(account: str, connected: set[str]) -> None:
	rows = frappe.get_all(
		"WA Catalog",
		filters={"whatsapp_account": account, "is_connected": 1, "meta_catalog_id": ["is", "set"]},
		fields=["name", "meta_catalog_id"],
	)
	for row in rows:
		if row.meta_catalog_id not in connected:
			frappe.db.set_value("WA Catalog", row.name, "is_connected", 0, update_modified=False)


def pull_products(catalog_name: str, client=None) -> dict:
	"""Import products of one Meta catalog. Local edits waiting to be pushed are kept."""
	doc = frappe.get_doc("WA Catalog", catalog_name)
	if not doc.meta_catalog_id:
		raise CatalogSyncError(_("Catalog {0} has no Meta Catalog ID yet.").format(doc.catalog_name))
	client = client or _client(doc.whatsapp_account)

	seen: set[str] = set()
	counts = {"created": 0, "updated": 0, "kept": 0}
	for row in _paged(client, f"{doc.meta_catalog_id}/products", {"fields": PRODUCT_FIELDS, "limit": 100}):
		product_id = str(row.get("id") or "").strip()
		if not product_id:
			continue
		seen.add(product_id)
		counts[_upsert_item(doc, row)] += 1
	counts["removed"] = _mark_removed(doc.name, seen)
	_set_catalog_status(doc.name, "Synced")
	return counts


def _upsert_item(catalog_doc, row: dict) -> str:
	product_id = str(row["id"]).strip()
	retailer_id = str(row.get("retailer_id") or "").strip() or product_id
	name = frappe.db.get_value(
		"WA Catalog Item", {"catalog": catalog_doc.name, "meta_product_id": product_id}, "name"
	) or frappe.db.get_value("WA Catalog Item", {"catalog": catalog_doc.name, "meta_retailer_id": retailer_id}, "name")

	if name:
		doc = frappe.get_doc("WA Catalog Item", name)
		if doc.meta_product_id and doc.sync_status in PENDING_PUSH:
			return "kept"
		outcome = "updated"
	else:
		doc = frappe.new_doc("WA Catalog Item")
		doc.catalog = catalog_doc.name
		outcome = "created"

	currency = str(row.get("currency") or "").upper()
	availability = row.get("availability")
	condition = row.get("condition")
	doc.update(
		{
			"item_name": row.get("name") or retailer_id,
			"meta_retailer_id": retailer_id,
			"sku": doc.sku or retailer_id,
			"description": row.get("description") or doc.description,
			"price": parse_meta_price(row.get("price")),
			"currency": currency if currency and frappe.db.exists("Currency", currency) else doc.currency,
			"availability": availability if availability in AVAILABILITY else doc.availability,
			"condition": condition if condition in CONDITIONS else doc.condition,
			"brand": row.get("brand") or doc.brand,
			"product_url": row.get("url") or doc.product_url,
			"image_url": row.get("image_url") or doc.image_url,
			"status": "Active" if row.get("visibility") in (None, "", "published") else "Inactive",
			"meta_product_id": product_id,
			"sync_status": "Synced",
			"sync_error": None,
			"last_synced_on": now_datetime(),
		}
	)
	doc.flags.from_meta = True
	doc.save(ignore_permissions=True)
	return outcome


def _mark_removed(catalog_name: str, seen: set[str]) -> int:
	rows = frappe.get_all(
		"WA Catalog Item",
		filters={"catalog": catalog_name, "meta_product_id": ["is", "set"]},
		fields=["name", "meta_product_id"],
	)
	removed = 0
	for row in rows:
		if row.meta_product_id in seen:
			continue
		frappe.db.set_value(
			"WA Catalog Item",
			row.name,
			{"meta_product_id": None, "sync_status": "Removed from Meta", "status": "Inactive", "sync_error": None},
			update_modified=False,
		)
		removed += 1
	return removed


def parse_meta_price(value) -> float:
	"""Meta returns a formatted price such as "₹1,23,456.00" or "1.234,56 €"."""
	if value in (None, ""):
		return 0.0
	if isinstance(value, int | float):
		return float(value)
	text = re.sub(r"[^\d.,]", "", str(value))
	if not text:
		return 0.0
	if "," in text and "." in text:
		if text.rfind(",") > text.rfind("."):
			text = text.replace(".", "").replace(",", ".")
		else:
			text = text.replace(",", "")
	elif "," in text:
		head, _sep, tail = text.rpartition(",")
		text = f"{head.replace(',', '')}.{tail}" if len(tail) == 2 else text.replace(",", "")
	return flt(text)


# -----------------------------------------------------------------------------
# Push
# -----------------------------------------------------------------------------


def push_catalog(catalog_name: str) -> dict:
	"""Create or connect the catalog on Meta, push commerce settings, then push pending products."""
	doc = frappe.get_doc("WA Catalog", catalog_name)
	client = _client(doc.whatsapp_account)
	waba, phone = _account_ids(doc.whatsapp_account)

	if not doc.meta_catalog_id:
		# Keep the new id even if a later step fails, or the next sync makes a second catalog.
		doc.db_set("meta_catalog_id", _create_remote_catalog(client, waba, doc.catalog_name))
		frappe.db.commit()
	connected = {str(row.get("id")) for row in _paged(client, f"{waba}/product_catalogs", {"fields": "id", "limit": 100})}
	if doc.meta_catalog_id not in connected:
		client._request("POST", f"{waba}/product_catalogs", json={"catalog_id": doc.meta_catalog_id})
	doc.is_connected = 1
	doc.flags.from_meta = True
	doc.save(ignore_permissions=True)

	warnings: list[str] = []
	try:
		_push_commerce_settings(client, phone, doc)
	except requests.RequestException as exc:
		warnings.append(_("Commerce settings were not saved on Meta: {0}").format(_error_text(exc)))

	errors: list[str] = []
	pushed = 0
	pending = frappe.get_all(
		"WA Catalog Item",
		filters={"catalog": doc.name, "sync_status": ["in", list(PENDING_PUSH)]},
		pluck="name",
	)
	for item in pending:
		result = push_item(item, client=client, catalog_doc=doc)
		if result["sync_error"]:
			errors.append(f"{result['item_name']}: {result['sync_error']}")
		else:
			pushed += 1
	return {"meta_catalog_id": doc.meta_catalog_id, "pushed": pushed, "errors": errors, "warnings": warnings}


def _create_remote_catalog(client, waba: str, catalog_name: str) -> str:
	owner = (client._request("GET", waba, params={"fields": "owner_business_info"}) or {}).get(
		"owner_business_info"
	) or {}
	business = owner.get("id")
	if not business:
		raise CatalogSyncError(
			_(
				"Meta did not return the business that owns this WhatsApp Business Account. "
				"Create the catalog in Commerce Manager and enter its Meta Catalog ID."
			)
		)
	created = client._request("POST", f"{business}/owned_product_catalogs", json={"name": catalog_name}) or {}
	meta_id = str(created.get("id") or "").strip()
	if not meta_id:
		raise CatalogSyncError(_("Meta did not return an id for the new catalog."))
	return meta_id


def push_item(item_name: str, client=None, catalog_doc=None) -> dict:
	"""Create or update one product on Meta. Failures are stored on the item, not raised."""
	doc = frappe.get_doc("WA Catalog Item", item_name)
	catalog_doc = catalog_doc or frappe.get_doc("WA Catalog", doc.catalog)
	try:
		if not catalog_doc.meta_catalog_id:
			raise CatalogSyncError(_("Sync the catalog to Meta before pushing its products."))
		data = product_payload(doc)
		client = client or _client(catalog_doc.whatsapp_account)
		if doc.meta_product_id:
			client._request("POST", doc.meta_product_id, json=data)
		else:
			created = client._request("POST", f"{catalog_doc.meta_catalog_id}/products", json=data) or {}
			doc.meta_product_id = str(created.get("id") or "").strip() or None
		doc.sync_status, doc.sync_error, doc.last_synced_on = "Synced", None, now_datetime()
	except (CatalogSyncError, requests.RequestException) as exc:
		doc.sync_status, doc.sync_error = "Error", _error_text(exc)
	doc.flags.from_meta = True
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "item_name": doc.item_name, "sync_status": doc.sync_status, "sync_error": doc.sync_error}


def product_payload(doc) -> dict:
	retailer_id = (doc.meta_retailer_id or doc.sku or "").strip()
	if not retailer_id:
		raise CatalogSyncError(_("Add a SKU or Retailer ID. WhatsApp finds products by it."))
	currency = (doc.currency or "INR").upper()
	payload = {
		"retailer_id": retailer_id,
		"name": doc.item_name,
		"description": doc.description or doc.item_name,
		"price": to_minor_units(doc.price, currency),
		"currency": currency,
		"availability": doc.availability or "in stock",
		"condition": doc.condition or "new",
		"url": _public_url(doc.product_url, _("Product URL")) if doc.product_url else get_url(),
		"image_url": _public_image_url(doc),
		"visibility": "published" if doc.status == "Active" else "staging",
	}
	if doc.brand:
		payload["brand"] = doc.brand
	return payload


def to_minor_units(price, currency: str) -> int:
	factor = 1 if currency.upper() in ZERO_DECIMAL_CURRENCIES else 100
	return round(flt(price) * factor)


def _public_image_url(doc) -> str:
	candidate = (doc.image or "").strip() or (doc.image_url or "").strip()
	if not candidate:
		raise CatalogSyncError(_("Add an image. Meta does not accept products without one."))
	if "/private/files/" in candidate:
		raise CatalogSyncError(
			_("The image is a private file. Make it public, or use a public Image URL, so Meta can download it.")
		)
	if candidate.startswith("/"):
		candidate = get_url(candidate)
	return _public_url(candidate, _("Image"))


def _public_url(url: str, label: str) -> str:
	url = (url or "").strip()
	parsed = urlparse(url)
	host = (parsed.hostname or "").lower()
	if parsed.scheme not in ("http", "https") or not host:
		raise CatalogSyncError(_("{0} must be a full http(s) link, not {1}.").format(label, url))
	if host in ("localhost", "0.0.0.0") or host.startswith("127.") or host.endswith(".localhost"):
		raise CatalogSyncError(
			_("Meta cannot reach {0} at {1}. Use a public link, or open this site on its public domain.").format(
				label, url
			)
		)
	return url


# -----------------------------------------------------------------------------
# Remove
# -----------------------------------------------------------------------------


def delete_remote_item(item_doc) -> None:
	if not item_doc.meta_product_id:
		return
	catalog_account = frappe.db.get_value("WA Catalog", item_doc.catalog, "whatsapp_account")
	_client(catalog_account)._request("DELETE", item_doc.meta_product_id)


def disconnect_catalog(catalog_doc) -> None:
	"""Unlink the catalog from the WhatsApp Business Account. The Meta catalog itself is kept,
	because Facebook and Instagram shops may use it too."""
	if not catalog_doc.meta_catalog_id or not catalog_doc.is_connected:
		return
	waba, _phone = _account_ids(catalog_doc.whatsapp_account)
	_client(catalog_doc.whatsapp_account)._request(
		"DELETE", f"{waba}/product_catalogs", params={"catalog_id": catalog_doc.meta_catalog_id}
	)


# -----------------------------------------------------------------------------
# Entry points
# -----------------------------------------------------------------------------


def sync_catalog(catalog_name: str) -> dict:
	"""Push local changes to Meta, then pull Meta's products back."""
	if not frappe.db.exists("WA Catalog", catalog_name):
		frappe.throw(_("Catalog {0} does not exist.").format(catalog_name), frappe.DoesNotExistError)
	doc = frappe.get_doc("WA Catalog", catalog_name)
	frappe.has_permission("WA Catalog", "write", doc=doc, throw=True)
	_set_catalog_status(doc.name, "Pending")

	summary: dict = {"pushed": 0, "errors": [], "warnings": []}
	try:
		summary.update(push_catalog(doc.name))
		summary["pulled"] = pull_products(doc.name)
		problems = summary["errors"] + summary["warnings"]
		if problems:
			_set_catalog_status(doc.name, "Error", "\n".join(problems)[:2000])
	except (CatalogSyncError, requests.RequestException) as exc:
		_set_catalog_status(doc.name, "Error", _error_text(exc))
	frappe.db.commit()

	row = frappe.db.get_value(
		"WA Catalog",
		doc.name,
		["name", "sync_status", "sync_error", "meta_catalog_id", "is_connected", "last_synced_on"],
		as_dict=True,
	)
	return {**row, **summary}


def pull_all_accounts() -> None:
	"""Scheduled pull for accounts that already have a catalog linked to Meta."""
	accounts = frappe.get_all(
		"WA Catalog",
		filters={"meta_catalog_id": ["is", "set"]},
		pluck="whatsapp_account",
		distinct=True,
	)
	for account in {a for a in accounts if a}:
		try:
			pull_account(account)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"WhatsApp catalog pull failed for {account}")

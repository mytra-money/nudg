# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Two-way catalog sync against a fake Meta Graph client."""

from __future__ import annotations

from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase

from nudg.integrations.whatsapp import catalog_adapter
from nudg.services import catalog as catalog_service

WABA = "100200300400"
PHONE = "500600700800"
META_CATALOG = "880000000000001"


class FakeGraph:
	"""Answers Graph calls from a route table and records every call."""

	def __init__(self, routes: dict):
		self.routes = routes
		self.calls: list[tuple[str, str, dict]] = []

	def _request(self, method, endpoint, **kwargs):
		self.calls.append((method, endpoint, kwargs))
		key = (method, endpoint)
		if key not in self.routes:
			raise AssertionError(f"Unexpected Graph call {key}")
		value = self.routes[key]
		if isinstance(value, Exception):
			raise value
		return value(kwargs) if callable(value) else value

	def called(self, method, endpoint) -> list[dict]:
		return [kwargs for m, e, kwargs in self.calls if (m, e) == (method, endpoint)]


def _product(product_id, retailer_id, name, price="₹850.00", **extra):
	return {
		"id": product_id,
		"retailer_id": retailer_id,
		"name": name,
		"description": f"{name} description",
		"price": price,
		"currency": "INR",
		"availability": "in stock",
		"condition": "new",
		"image_url": f"https://cdn.example.com/{retailer_id}.jpg",
		"url": f"https://shop.example.com/{retailer_id}",
		"visibility": "published",
		**extra,
	}


class IntegrationTestCatalogSync(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		# The adapter commits like template sync does; keep test data inside the rollback.
		commit = patch.object(frappe.local.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		frappe.db.savepoint("catalog_test")
		self.addCleanup(frappe.db.rollback, save_point="catalog_test")
		if not frappe.db.exists("Currency", "INR"):
			frappe.get_doc({"doctype": "Currency", "currency_name": "INR", "enabled": 1}).insert()
		# Profile refresh belongs to the upstream account lifecycle and is unrelated to catalog sync.
		with patch.object(frappe, "enqueue_doc"):
			self.account = frappe.get_doc(
				doctype="WA Account",
				account_name=f"_Test Catalog {self._testMethodName}",
				status="Active",
				app="nudg",
				business_id=WABA,
				phone_id=PHONE,
				access_token="test_token",
			).insert(ignore_permissions=True)

	def _use(self, routes: dict) -> FakeGraph:
		graph = FakeGraph(routes)
		client = patch.object(catalog_adapter, "_client", return_value=graph)
		client.start()
		self.addCleanup(client.stop)
		return graph

	def _catalog(self, **values):
		return frappe.get_doc(
			{
				"doctype": "WA Catalog",
				"catalog_name": f"_Test {self._testMethodName}",
				"whatsapp_account": self.account.name,
				**values,
			}
		).insert()

	def _item(self, catalog, **values):
		return frappe.get_doc(
			{
				"doctype": "WA Catalog Item",
				"catalog": catalog,
				"item_name": "Cardamom",
				"sku": "CRD-1",
				"price": 850,
				"currency": "INR",
				"image_url": "https://cdn.example.com/crd.jpg",
				**values,
			}
		).insert()

	def _pull_routes(self, products: list[dict]) -> dict:
		return {
			("GET", f"{WABA}/product_catalogs"): {"data": [{"id": META_CATALOG, "name": "Spices"}]},
			("GET", f"{PHONE}/whatsapp_commerce_settings"): {
				"data": [{"is_cart_enabled": False, "is_catalog_visible": True}]
			},
			("GET", f"{META_CATALOG}/products"): {"data": products},
		}

	# -------------------------------------------------------------------------
	# Pull
	# -------------------------------------------------------------------------

	def test_pull_imports_connected_catalog_products_and_settings(self):
		self._use(self._pull_routes([_product("p1", "CRD-1", "Cardamom", price="₹1,23,456.50")]))

		result = catalog_adapter.pull_account(self.account.name)

		self.assertEqual(result["total_catalogs"], 1)
		catalog = frappe.get_doc("WA Catalog", {"meta_catalog_id": META_CATALOG, "whatsapp_account": self.account.name})
		self.assertEqual(catalog.sync_status, "Synced")
		self.assertTrue(catalog.is_connected)
		self.assertFalse(catalog.is_cart_enabled)
		self.assertTrue(catalog.is_catalog_visible)
		item = frappe.get_doc("WA Catalog Item", {"catalog": catalog.name, "meta_product_id": "p1"})
		self.assertEqual(item.meta_retailer_id, "CRD-1")
		self.assertEqual(item.price, 123456.5)
		self.assertEqual(item.whatsapp_account, self.account.name)
		self.assertEqual(item.sync_status, "Synced")

	def test_pull_keeps_local_edits_that_are_not_pushed(self):
		catalog = self._catalog(meta_catalog_id=META_CATALOG, is_connected=1)
		item = self._item(catalog.name, meta_product_id="p1", sync_status="Synced")
		item.reload()
		item.price = 999
		item.save()
		self.assertEqual(item.sync_status, "Not Synced")
		self._use(self._pull_routes([_product("p1", "CRD-1", "Cardamom", price="₹850.00")]))

		counts = catalog_adapter.pull_products(catalog.name)

		self.assertEqual(counts["kept"], 1)
		self.assertEqual(frappe.db.get_value("WA Catalog Item", item.name, "price"), 999)

	def test_pull_marks_products_deleted_on_meta(self):
		catalog = self._catalog(meta_catalog_id=META_CATALOG, is_connected=1)
		item = self._item(catalog.name, meta_product_id="gone", sync_status="Synced")
		self._use(self._pull_routes([]))

		counts = catalog_adapter.pull_products(catalog.name)

		self.assertEqual(counts["removed"], 1)
		row = frappe.db.get_value("WA Catalog Item", item.name, ["sync_status", "status", "meta_product_id"], as_dict=True)
		self.assertEqual(row.sync_status, "Removed from Meta")
		self.assertEqual(row.status, "Inactive")
		self.assertIsNone(row.meta_product_id)

	# -------------------------------------------------------------------------
	# Push
	# -------------------------------------------------------------------------

	def test_sync_creates_catalog_on_meta_connects_it_and_pushes_products(self):
		catalog = self._catalog()
		self._item(catalog.name)
		graph = self._use(
			{
				("GET", WABA): {"owner_business_info": {"id": "777"}},
				("POST", "777/owned_product_catalogs"): {"id": META_CATALOG},
				("GET", f"{WABA}/product_catalogs"): {"data": []},
				("POST", f"{WABA}/product_catalogs"): {"success": True},
				("POST", f"{PHONE}/whatsapp_commerce_settings"): {"success": True},
				("POST", f"{META_CATALOG}/products"): {"id": "p-new"},
				("GET", f"{META_CATALOG}/products"): {"data": [_product("p-new", "CRD-1", "Cardamom")]},
			}
		)

		result = catalog_adapter.sync_catalog(catalog.name)

		self.assertEqual(result["sync_status"], "Synced", result.get("sync_error"))
		self.assertEqual(result["meta_catalog_id"], META_CATALOG)
		self.assertEqual(graph.called("POST", f"{WABA}/product_catalogs"), [{"json": {"catalog_id": META_CATALOG}}])
		sent = graph.called("POST", f"{META_CATALOG}/products")[0]["json"]
		self.assertEqual(sent["retailer_id"], "CRD-1")
		self.assertEqual(sent["price"], 85000)
		self.assertEqual(sent["visibility"], "published")
		self.assertEqual(frappe.db.get_value("WA Catalog Item", {"catalog": catalog.name}, "meta_product_id"), "p-new")

	def test_meta_rejection_is_stored_on_the_item(self):
		catalog = self._catalog(meta_catalog_id=META_CATALOG, is_connected=1)
		item = self._item(catalog.name)
		self._use({("POST", f"{META_CATALOG}/products"): requests.HTTPError("(#100) Invalid image URL")})

		result = catalog_adapter.push_item(item.name)

		self.assertEqual(result["sync_status"], "Error")
		self.assertIn("Invalid image URL", frappe.db.get_value("WA Catalog Item", item.name, "sync_error"))

	def test_product_payload_refuses_images_meta_cannot_download(self):
		catalog = self._catalog()
		item = self._item(catalog.name, image_url="", image="/private/files/crd.jpg")
		with self.assertRaises(catalog_adapter.CatalogSyncError):
			catalog_adapter.product_payload(item)
		item.image = "http://whatsdesk.localhost:8000/files/crd.jpg"
		with self.assertRaises(catalog_adapter.CatalogSyncError):
			catalog_adapter.product_payload(item)

	def test_delete_item_removes_it_on_meta_first(self):
		catalog = self._catalog(meta_catalog_id=META_CATALOG, is_connected=1)
		item = self._item(catalog.name, meta_product_id="p1", sync_status="Synced")

		def delete_product(_request_options):
			self.assertTrue(frappe.db.exists("WA Catalog Item", item.name))
			return {"success": True}

		graph = self._use({("DELETE", "p1"): delete_product})

		catalog_service.delete_catalog_item(item.name)

		self.assertEqual(len(graph.called("DELETE", "p1")), 1)
		self.assertFalse(frappe.db.exists("WA Catalog Item", item.name))

	# -------------------------------------------------------------------------
	# Local rules
	# -------------------------------------------------------------------------

	def test_partial_update_keeps_fields_that_were_not_sent(self):
		catalog = self._catalog(description="Whole spices")
		item = self._item(catalog.name, description="Green pods")

		catalog_service.update_catalog(catalog.name, status="Active", submit_to_meta=0)
		catalog_service.update_catalog_item(item.name, item_name="Cardamom 500g", submit_to_meta=0)

		catalog.reload()
		item.reload()
		self.assertEqual(catalog.whatsapp_account, self.account.name)
		self.assertEqual(catalog.description, "Whole spices")
		self.assertEqual(item.description, "Green pods")
		self.assertEqual(item.price, 850)
		self.assertEqual(item.sku, "CRD-1")

	def test_retailer_id_defaults_to_sku_and_must_be_unique(self):
		catalog = self._catalog()
		item = self._item(catalog.name)
		self.assertEqual(item.meta_retailer_id, "CRD-1")
		with self.assertRaises(frappe.ValidationError):
			self._item(catalog.name, item_name="Copy")

	def test_meta_catalog_id_must_be_numeric(self):
		with self.assertRaises(frappe.ValidationError):
			self._catalog(meta_catalog_id="meta_cat_123")


class TestCatalogHelpers(IntegrationTestCase):
	def test_parse_meta_price_formats(self):
		self.assertEqual(catalog_adapter.parse_meta_price("₹1,23,456.00"), 123456.0)
		self.assertEqual(catalog_adapter.parse_meta_price("$10.50"), 10.5)
		self.assertEqual(catalog_adapter.parse_meta_price("1.234,56 €"), 1234.56)
		self.assertEqual(catalog_adapter.parse_meta_price("¥1,200"), 1200.0)
		self.assertEqual(catalog_adapter.parse_meta_price(None), 0.0)

	def test_minor_units(self):
		self.assertEqual(catalog_adapter.to_minor_units(850, "INR"), 85000)
		self.assertEqual(catalog_adapter.to_minor_units(1200, "JPY"), 1200)

	def test_multi_product_message_needs_a_header(self):
		with self.assertRaises(frappe.ValidationError):
			catalog_service.build_mpm_payload(
				catalog_id="1", sections=[{"title": "A", "product_retailer_ids": ["X"]}], body_text="Hi"
			)

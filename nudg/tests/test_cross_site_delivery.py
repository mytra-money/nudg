# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from nudg.integrations import coexistence, site_store, site_sync
from nudg.integrations.erpnext.client import ERPNextClientError
from nudg.integrations.whatsapp.adapter import apply_local_delivery_status


class TestCrossSiteAuthorization(unittest.TestCase):
	def test_mirror_rejects_other_doctypes_before_loading_a_document(self):
		with patch.object(frappe, "new_doc") as new_doc, self.assertRaises(frappe.ValidationError):
			coexistence.save_on_client({"doctype": "ToDo", "message_id": "reference"})
		new_doc.assert_not_called()

	def test_account_manager_cannot_mirror_to_another_accounts_profile(self):
		message = frappe._dict(whatsapp_account="ACCOUNT-A", to="PROFILE-B")
		with (
			patch("nudg.security.is_account_manager", return_value=True),
			patch.object(frappe.local.db, "get_value", return_value="ACCOUNT-B"),
			patch.object(frappe, "has_permission") as has_permission,
			self.assertRaises(frappe.PermissionError),
		):
			site_store.check_client_message_scope(message, "create")
		has_permission.assert_not_called()

	def test_unassigned_caller_cannot_update_delivery_fields(self):
		message = frappe._dict(whatsapp_account="ACCOUNT-B", to="PROFILE-B", status="Sent")
		with (
			patch("nudg.security.is_account_manager", return_value=False),
			patch.object(frappe, "get_doc", return_value=message),
			patch.object(frappe.local.db, "set_value") as set_value,
			self.assertRaises(frappe.PermissionError),
		):
			site_store.update_message_fields("MESSAGE-B", {"status": "Read"})
		set_value.assert_not_called()

	def test_authorized_update_keeps_later_delivery_status(self):
		message = frappe._dict(whatsapp_account="ACCOUNT-A", to="PROFILE-A", status="Read")
		with (
			patch("nudg.security.is_account_manager", return_value=True),
			patch.object(frappe, "get_doc", return_value=message),
			patch.object(frappe.local.db, "get_value", return_value="ACCOUNT-A"),
			patch.object(frappe, "has_permission") as has_permission,
			patch.object(frappe.local.db, "set_value") as set_value,
		):
			site_store.update_message_fields("MESSAGE-A", {"status": "Delivered"})
			set_value.assert_not_called()
			site_store.update_message_fields("MESSAGE-A", {"message": "Updated media caption", "docstatus": 2})
		has_permission.assert_called_with(
			"WA Message", "write", doc=message, throw=True, ignore_share_permissions=True,
		)
		set_value.assert_called_once_with(
			"WA Message", "MESSAGE-A", {"message": "Updated media caption"}, update_modified=False,
		)

	def test_remote_permission_denial_never_falls_back_to_a_generic_write(self):
		client = MagicMock()
		client.call_method.side_effect = ERPNextClientError("Denied", status_code=403)
		with self.assertRaises(ERPNextClientError):
			site_store._set_remote_values(client, "MESSAGE-B", {"status": "Read"})
		client.call_method.assert_called_once()


class TestDeliveryRouting(unittest.TestCase):
	def test_remote_error_account_queues_receipt_without_inserting_a_message(self):
		status = {"id": "wamid.example", "status": "read"}
		value = {"metadata": {"phone_number_id": "123"}, "statuses": [status]}
		site = frappe._dict(status="Error", site_url="https://client.example", whatsapp_storage="Supported")
		with (
			patch.object(site_store, "account_for_phone", return_value="ACCOUNT-A"),
			patch.object(site_store, "resolve_site", return_value=(site, ())),
			patch.object(site_sync, "queue_delivery_update") as queue,
			patch("nudg.integrations.whatsapp.adapter.apply_local_webhook") as local,
			patch.object(site_store, "_deliver_remote") as deliver,
		):
			site_store.ingest({"entry": [{"changes": [{"field": "messages", "value": value}]}]})
		queue.assert_called_once_with("ACCOUNT-A", status)
		local.assert_not_called()
		deliver.assert_not_called()

	def test_local_delivery_uses_upstream_and_skips_an_out_of_order_status(self):
		read = {"id": "wamid.example", "status": "read"}
		delivered = {"id": "wamid.example", "status": "delivered"}
		message = frappe._dict(whatsapp_account="ACCOUNT-A", to="PROFILE-A", status="Sent")
		with (
			patch.object(frappe.local.db, "get_value", return_value=message),
			patch("whatsapp.whatsapp.webhook._update_message_status") as update,
		):
			self.assertTrue(apply_local_delivery_status("ACCOUNT-A", read))
			message.status = "Read"
			self.assertTrue(apply_local_delivery_status("ACCOUNT-A", delivered))
		update.assert_called_once_with({**read, "conversation": {}, "errors": []}, "ACCOUNT-A")

	def test_remote_delivery_lookup_is_account_scoped(self):
		client = MagicMock()
		client.get_resources.return_value = [{"name": "MESSAGE-A", "status": "Sent"}]
		store = site_store.RemoteStore("ACCOUNT-A", object(), client)
		with patch.object(store, "remote_account", return_value="REMOTE-A"):
			self.assertTrue(store.apply_delivery_status({"id": "wamid.example", "status": "read"}))
		self.assertEqual(
			client.get_resources.call_args.kwargs["filters"],
			{"message_id": "wamid.example", "whatsapp_account": "REMOTE-A"},
		)
		client.call_method.assert_called_once()


class IntegrationTestDeliveryRetry(IntegrationTestCase):
	def test_authorized_mirror_is_idempotent_and_cannot_set_document_metadata(self):
		frappe.db.savepoint("mirror_test")
		self.addCleanup(frappe.db.rollback, save_point="mirror_test")
		account = frappe.get_doc(
			doctype="WA Account", account_name="Mirror test", app="nudg", status="Active", phone_id="123456789012346",
		).insert()
		profile = frappe.get_doc(
			doctype="WA Profile", phone_number="+12025550123", whatsapp_account=account.name,
		).insert()
		data = {
			"doctype": "WA Message", "to": profile.name, "whatsapp_account": account.name,
			"message_id": "wamid.mirror-test", "message": "Mirror check", "direction": "Incoming",
			"status": "Sent", "docstatus": 2,
		}
		name = coexistence.save_on_client(data)
		self.assertEqual(coexistence.save_on_client(data), name)
		message = frappe.get_doc("WA Message", name)
		self.assertEqual(message.whatsapp_account, account.name)
		self.assertEqual(message.docstatus, 0)

	def test_duplicate_receipt_survives_failed_attempt_and_replays(self):
		frappe.db.savepoint("delivery_retry_test")
		self.addCleanup(frappe.db.rollback, save_point="delivery_retry_test")
		with patch.object(frappe, "enqueue_doc"):
			account = frappe.get_doc(
				doctype="WA Account", account_name="Delivery retry test", app="nudg",
				status="Active", phone_id="123456789012345",
			).insert()
		receipt = {"id": "wamid.retry-test", "status": "read", "conversation": {"id": "conversation-1"}}
		site_sync.queue_delivery_update(account.name, receipt)
		site_sync.queue_delivery_update(account.name, receipt)
		filters = {"whatsapp_account": account.name}
		self.assertEqual(frappe.db.count("Nudg Delivery Update", filters), 1)
		update = frappe.db.get_value("Nudg Delivery Update", filters, "name")

		store = MagicMock()
		store.apply_delivery_status.side_effect = [False, True]
		original_get_all = frappe.get_all

		def list_test_updates(doctype, **kwargs):
			kwargs["filters"].update(filters)
			return original_get_all(doctype, **kwargs)

		with (
			patch.object(site_store, "_client_delivery", return_value=True),
			patch.object(site_sync, "recently_unreachable", return_value=False),
			patch.object(frappe, "get_all", side_effect=list_test_updates),
			patch.object(site_store.RemoteStore, "for_delivery", return_value=store),
		):
			site_sync.retry_delivery_updates()
			self.assertEqual(frappe.db.get_value("Nudg Delivery Update", update, "attempts"), 1)
			self.assertGreater(frappe.db.get_value("Nudg Delivery Update", update, "next_attempt"), now_datetime())
			frappe.db.set_value("Nudg Delivery Update", update, "next_attempt", now_datetime())
			site_sync.retry_delivery_updates()
		self.assertEqual(store.apply_delivery_status.call_count, 2)
		store.apply_delivery_status.assert_called_with(receipt)
		self.assertFalse(frappe.db.exists("Nudg Delivery Update", update))

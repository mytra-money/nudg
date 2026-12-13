# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.file_manager import save_file
from pypdf import PdfWriter

from nudg.integrations import site_store, site_sync
from nudg.integrations.erpnext.client import ERPNextClient, ERPNextClientError
from nudg.integrations.whatsapp import scoped_api
from nudg.security import ensure_account_user_permission, is_account_manager


class TestConnectedReplyTransport(unittest.TestCase):
	def test_connected_upload_uses_frappe_and_keeps_file_private(self):
		transport = MagicMock()
		transport.return_value.status_code = 200
		transport.return_value.json.return_value = {
			"message": {"name": "FILE", "file_url": "/private/files/answer.pdf"},
		}
		with patch("nudg.integrations.erpnext.client.validate_site_url", side_effect=lambda url, **_: url):
			client = ERPNextClient("https://client.example", "test-key", "test-secret", transport=transport)
			client.upload_profile_file("REMOTE-PROFILE", "answer.pdf", b"pdf")

		self.assertEqual(transport.call_args.args, ("POST", "https://client.example/api/method/upload_file"))
		self.assertEqual(transport.call_args.kwargs["files"], {"file": ("answer.pdf", b"pdf")})
		self.assertEqual(transport.call_args.kwargs["data"], {
			"doctype": "WA Profile", "docname": "REMOTE-PROFILE", "is_private": "1",
		})

	def test_remote_quote_lookup_is_limited_to_the_selected_conversation(self):
		store = site_store.RemoteStore("SOURCE-ACCOUNT", object(), MagicMock())
		with (
			patch.object(store, "remote_account", return_value="REMOTE-ACCOUNT"),
			patch.object(store, "_profile_name", return_value="REMOTE-PROFILE"),
			patch.object(store, "_first", return_value=None) as lookup,
		):
			self.assertIsNone(store.quoted_message("+12025550123", "ANOTHER-CONVERSATION"))
		self.assertEqual(lookup.call_args.args[2], {
			"name": "ANOTHER-CONVERSATION", "whatsapp_account": "REMOTE-ACCOUNT", "to": "REMOTE-PROFILE",
		})

	def test_record_only_connection_keeps_whatsapp_storage_local(self):
		site = frappe._dict(status="Connected", site_url="https://client.example", whatsapp_storage="Unsupported")
		with patch.object(site_store, "resolve_site", return_value=(site, ("Lead",))):
			self.assertFalse(site_store._client_delivery("SOURCE-ACCOUNT"))


class IntegrationTestConnectedReplies(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("connected_reply_test")
		self.addCleanup(frappe.db.rollback, save_point="connected_reply_test")
		self.addCleanup(frappe.set_user, "Administrator")
		search_queue = patch("frappe.utils.global_search.sync_value_in_queue")
		search_queue.start()
		self.addCleanup(search_queue.stop)
		suffix = frappe.generate_hash(length=10)
		with patch.object(frappe, "enqueue"):
			self.agent = frappe.get_doc(
				doctype="User", email=f"test-wa-agent-{suffix}@example.test", first_name="WA Agent",
				send_welcome_email=0, user_type="System User", roles=[{"role": "WhatsApp User"}],
			).insert()
		self.account = frappe.get_doc(
			doctype="WA Account", account_name=f"Connected Reply {suffix}", app="whatsapp", status="Active",
			phone_id="123456789012378",
		).insert()
		self.site = frappe.get_doc(
			doctype="Nudg External Site", site_name=f"Connected reply site {suffix}",
			nudg_company=self.account.nudg_company, site_url="http://127.0.0.1:8091",
			status="Connected", whatsapp_storage="Supported",
			channels=[{"channel_doctype": "WA Account", "channel_name": self.account.name}],
		).insert()
		ensure_account_user_permission(self.account.name, self.agent.name)
		self.profile = frappe.get_doc(
			doctype="WA Profile", whatsapp_account=self.account.name, phone_number="+12025550731",
		).insert()
		self.reference = frappe.get_doc(
			doctype="ToDo", description="Connected reply case", allocated_to=self.agent.name,
		).insert()
		writer = PdfWriter()
		writer.add_blank_page(width=72, height=72)
		writer.add_metadata({"/Title": suffix})
		buffer = BytesIO()
		writer.write(buffer)
		self.file_content = buffer.getvalue()
		self.file = save_file(f"{suffix}.pdf", self.file_content, "WA Profile", self.profile.name, is_private=1)
		self.addCleanup(Path(self.file.get_full_path()).unlink, missing_ok=True)
		self.remote = MagicMock()
		self.remote.get_resources.return_value = []
		self.remote.get_resource.return_value = {"name": self.reference.name}
		self.remote.upload_profile_file.return_value = {"name": "REMOTE-FILE", "file_url": "/private/files/remote.pdf"}
		self.remote.call_method.side_effect = ERPNextClientError("App nudg is not installed", status_code=417)
		self.remote.insert_resource.side_effect = lambda doctype, doc: {"name": "REMOTE-MESSAGE", **doc}
		self.store = site_store.RemoteStore(self.account.name, object(), self.remote)
		self.store.site = self.site
		self.store._remote_account = "REMOTE-ACCOUNT"
		self.meta_client = MagicMock()
		self.meta_client.upload_media.return_value = {"id": "meta-media-1"}
		self.meta_client.send_message.return_value = {"messages": [{"id": f"wamid.{suffix}"}]}

	def _send(self, **kwargs):
		frappe.set_user(self.agent.name)
		self.assertFalse(is_account_manager(self.account.name))
		self.assertTrue(site_store._client_delivery(self.account.name))
		with (
			patch.object(site_store.RemoteStore, "for_account", return_value=self.store),
			patch.object(self.store, "_profile_name", return_value="REMOTE-PROFILE"),
			patch.object(self.store, "ensure_profile", return_value="REMOTE-PROFILE"),
			patch.object(scoped_api, "_require_open_window"),
			patch("whatsapp.whatsapp.doctype.wa_message.wa_message._get_whatsapp_client", return_value=self.meta_client),
		):
			name = scoped_api.send_message(self.profile.name, "Agent reply", account=self.account.name, **kwargs)
		row = frappe.db.get_value("WA Message", name, ["status", "error_message"], as_dict=True)
		self.assertEqual(row.status, "Sent", row.error_message)
		return name

	def test_agent_stores_quote_attachment_and_document_reference_externally(self):
		def remote_rows(doctype, *, filters, **kwargs):
			if doctype == "WA Message" and filters.get("name") == "REMOTE-QUOTE":
				return [{"name": "REMOTE-QUOTE", "message_id": "wamid.quoted", "status": "Sent"}]
			return []

		self.remote.get_resources.side_effect = remote_rows
		name = self._send(
			reply_to="REMOTE-QUOTE", attach=self.file.file_url, content_type="document",
			reference_doctype="ToDo", reference_docname=self.reference.name,
		)

		self.meta_client.send_message.assert_called_once()
		self.assertEqual(
			self.meta_client.send_message.call_args.args[0]["context"]["message_id"], "wamid.quoted",
		)
		self.remote.upload_profile_file.assert_called_once_with("REMOTE-PROFILE", self.file.file_name, self.file_content)
		saved = self.remote.insert_resource.call_args.args[1]
		self.assertEqual(saved["context_message_id"], "wamid.quoted")
		self.assertEqual(saved["attach"], "REMOTE-FILE")
		self.assertEqual(saved["media_url"], "/private/files/remote.pdf")
		self.assertEqual(saved["media_id"], "meta-media-1")
		self.assertEqual((saved["reference_doctype"], saved["reference_docname"]), ("ToDo", self.reference.name))
		self.assertEqual(frappe.db.get_value("WA Message", name, "client_sync"), "Synced")
		self.assertEqual([call.args[0] for call in self.remote.call_method.call_args_list], [
			"nudg.integrations.coexistence.save_on_client",
		])

	def test_attachment_retries_storage_without_resending_to_meta(self):
		def remote_rows(doctype, **kwargs):
			return [self.remote.upload_profile_file.return_value] if (
				doctype == "File" and self.remote.upload_profile_file.called
			) else []

		self.remote.get_resources.side_effect = remote_rows
		self.remote.insert_resource.side_effect = ERPNextClientError("Temporary outage", status_code=503)
		name = self._send(attach=self.file.file_url, content_type="document")
		self.assertEqual(frappe.db.get_value("WA Message", name, "client_sync"), "Pending")
		frappe.set_user("Administrator")
		self.assertIn(self.account.name, site_sync._linked_client_accounts())
		self.remote.insert_resource.side_effect = lambda doctype, doc: {"name": "REMOTE-MESSAGE", **doc}
		with (
			patch.object(site_store.RemoteStore, "for_delivery", return_value=self.store),
			patch.object(self.store, "ensure_profile", return_value="REMOTE-PROFILE"),
		):
			site_sync.flush_account(self.account.name)

		self.assertEqual(frappe.db.get_value("WA Message", name, "client_sync"), "Synced")
		self.assertEqual(self.remote.insert_resource.call_args.args[1]["attach"], "REMOTE-FILE")
		self.remote.upload_profile_file.assert_called_once()
		self.meta_client.send_message.assert_called_once()

	def test_missing_destination_document_does_not_block_reply_storage(self):
		self.remote.get_resource.return_value = None
		name = self._send(reference_doctype="ToDo", reference_docname=self.reference.name)

		saved = self.remote.insert_resource.call_args.args[1]
		self.assertNotIn("reference_docname", saved)
		self.assertEqual(frappe.db.get_value("WA Message", name, "reference_docname"), self.reference.name)
		self.assertEqual(frappe.db.get_value("WA Message", name, "client_sync"), "Synced")

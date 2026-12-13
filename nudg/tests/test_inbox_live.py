# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

import frappe

from nudg import api, security


class TestInboxLivePublish(unittest.TestCase):
	@patch("nudg.api.publish_account_event")
	@patch("nudg.api.frappe.db.exists", return_value=True)
	@patch("nudg.api._visible_message", return_value={"name": "MSG-1", "direction": "Incoming", "to": "PROF-1"})
	@patch("nudg.api._conversation_card", return_value={"profile": {"name": "PROF-1", "whatsapp_account": "WA-1"}})
	def test_publish_sends_one_card(self, _card, _message, _exists, publish):
		api.publish_inbox_change("PROF-1", "MSG-1", bump=True)
		publish.assert_called_once()
		args, kwargs = publish.call_args
		self.assertEqual(args[:2], ("WA-1", "nudg_inbox"))
		self.assertEqual(args[2]["profile"], "PROF-1")
		self.assertTrue(args[2]["bump"])
		self.assertEqual(args[2]["message"]["name"], "MSG-1")
		self.assertTrue(kwargs["after_commit"])

	@patch("nudg.api.frappe.log_error")
	@patch("nudg.api.publish_account_event")
	@patch("nudg.api.frappe.db.exists", return_value=True)
	@patch("nudg.api._conversation_card", side_effect=RuntimeError("db down"))
	def test_publish_never_raises(self, _card, _exists, publish, _log):
		api.publish_inbox_change("PROF-1", "MSG-1", bump=True)
		publish.assert_not_called()


class TestAccountScope(unittest.TestCase):
	def test_requested_account_is_part_of_the_thread_lookup(self):
		with patch.object(api, "_ready", return_value=True), \
			patch.object(api, "_assert_account_allowed"), \
			patch("frappe.get_list", return_value=[]) as get_list, \
			patch("frappe.throw", side_effect=frappe.PermissionError), \
			patch("nudg.integrations.site_store.thread_messages") as load_remote:
			with self.assertRaises(frappe.PermissionError):
				api.get_thread("PROFILE-B", account="WA-A")
		self.assertEqual(get_list.call_args.kwargs["filters"], {"name": "PROFILE-B", "whatsapp_account": "WA-A"})
		load_remote.assert_not_called()

	def test_unassigned_user_does_not_receive_account_event(self):
		publish = Mock()
		with patch.object(security.frappe, "publish_realtime", publish), \
			patch("frappe.get_all", side_effect=[
				["member@example.com", "revoked@example.com"], [], ["member@example.com", "revoked@example.com"],
			]), \
			patch("frappe.db.get_value", return_value=None), \
			patch.object(security, "get_user_wa_accounts", side_effect=lambda user: (
				["WA-A"] if user == "member@example.com" else ["WA-B"]
			)), \
			patch("frappe.has_permission", return_value=True):
			security.publish_account_event("WA-A", "nudg_inbox", {"profile": "PROFILE-A"}, after_commit=False)
		publish.assert_called_once_with("nudg_inbox", {"profile": "PROFILE-A"}, user="member@example.com")

	def test_message_account_must_agree_with_its_profile(self):
		with patch.object(security, "_get_roles", return_value={"WhatsApp User"}), \
			patch.object(security, "get_user_wa_accounts", return_value=["WA-A", "WA-B"]), \
			patch("frappe.db.get_value", return_value="WA-A"):
			different = frappe._dict(to="PROFILE-A", whatsapp_account="WA-B")
			legacy = frappe._dict(to="PROFILE-A")
			self.assertFalse(security.has_message_permission(different, user="agent@example.com"))
			self.assertTrue(security.has_message_permission(legacy, user="agent@example.com"))


if __name__ == "__main__":
	unittest.main()

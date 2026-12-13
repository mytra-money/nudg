# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

from __future__ import annotations

import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import now_datetime

from nudg import api, channels, desk_api
from nudg.services import assignments


class TestInboxAndPresenceParity(unittest.TestCase):
	"""Hermetic unit tests for Notes, Tags, Presence, and Round-Robin routing."""

	def setUp(self):
		super().setUp()
		self._saved = {}
		for name in ("flags", "session", "db", "site", "cache"):
			self._saved[name] = getattr(frappe.local, name, None) if name != "cache" else getattr(frappe, "cache", None)

		self._saved_client_cache = getattr(frappe, "client_cache", None)
		self.mock_client_cache = MagicMock()
		frappe.client_cache = self.mock_client_cache

		frappe.local.flags = frappe._dict(mute_messages=True, in_test=True)
		frappe.local.session = frappe._dict(user="test_agent@example.com", data=frappe._dict())
		frappe.local.site = "test.local"
		self.mock_db = MagicMock()
		self.mock_db.get_values.return_value = []
		frappe.local.db = self.mock_db

		self.mock_cache = MagicMock()
		self.mock_cache.get_value.return_value = 0
		self._redis: dict[str, dict] = {}

		def _hset(name, key, value, **kwargs):
			self._redis.setdefault(name, {})[key] = value

		def _hgetall(name):
			return dict(self._redis.get(name) or {})

		self.mock_cache.hset.side_effect = _hset
		self.mock_cache.hgetall.side_effect = _hgetall
		frappe.cache = MagicMock(return_value=self.mock_cache)

	def tearDown(self):
		frappe.cache = self._saved.get("cache")
		frappe.client_cache = self._saved_client_cache
		for name in ("flags", "session", "db", "site"):
			val = self._saved.get(name)
			if val is not None:
				setattr(frappe.local, name, val)
			else:
				try:
					delattr(frappe.local, name)
				except AttributeError:
					pass
		super().tearDown()

	# -------------------------------------------------------------------------
	# 1. Internal Notes Tests
	# -------------------------------------------------------------------------

	def test_note_doctype_schema_structure(self):
		"""Assignment and tags are fields on WA Profile, not a conversation DocType."""
		from nudg.install import account_site_fields, profile_inbox_fields

		profile_fields = {field["fieldname"]: field for field in profile_inbox_fields()}
		for removed in (
			"assignee",
			"assignment_status",
			"tags",
			"priority",
			"last_assigned_on",
			"assignment_source",
			"conversation_status",
		):
			self.assertNotIn(removed, profile_fields)

		site_fields = {field["fieldname"]: field for field in account_site_fields()}
		self.assertIn("nudg_company", site_fields)
		self.assertEqual(site_fields["nudg_company"]["options"], "Nudg Company")
		self.assertNotIn("erp_site_url", site_fields)

	def test_agent_sees_assigned_channel_without_account_settings_access(self):
		self.mock_db.exists.side_effect = lambda doctype, name: name == "WA Account"
		with (
			patch.object(frappe, "has_permission", side_effect=lambda doctype, perm: doctype == "WA Message"),
			patch.object(api, "_accounts", return_value=[{"name": "Assigned", "account_name": "Sales", "status": "Active"}]),
		):
			workspace = channels.get_workspace_channels()
		self.assertTrue(workspace["capabilities"]["whatsapp"])
		self.assertEqual([entry["id"] for entry in workspace["channels"]], ["Assigned"])

	# -------------------------------------------------------------------------
	# 2. Conversation Tags Tests
	# -------------------------------------------------------------------------

	def test_tag_normalization(self):
		"""Verify string, list, and JSON inputs are normalized properly."""
		str_val, list_val = assignments._normalize_tags("VIP, Billing, Urgent")
		self.assertEqual(str_val, "VIP, Billing, Urgent")
		self.assertEqual(list_val, ["VIP", "Billing", "Urgent"])

		str_val2, list_val2 = assignments._normalize_tags(["High Priority", "Escalated"])
		self.assertEqual(str_val2, "High Priority, Escalated")
		self.assertEqual(list_val2, ["High Priority", "Escalated"])

		str_val3, list_val3 = assignments._normalize_tags('["Tier1", "Sales"]')
		self.assertEqual(str_val3, "Tier1, Sales")
		self.assertEqual(list_val3, ["Tier1", "Sales"])

	@patch("nudg.services.assignments._notify_inbox")
	@patch("nudg.services.assignments.publish_account_event")
	@patch("nudg.services.assignments.ensure_conversation", return_value="CONV-001")
	@patch("frappe.has_permission", return_value=True)
	def test_set_conversation_tags(self, mock_perm, mock_ensure, mock_publish, _mock_notify):
		"""Verify setting tags updates conversation and publishes event."""
		mock_conv = MagicMock()
		mock_conv.name = "CONV-001"
		mock_conv.profile = "profile_1"
		mock_conv.tags = ""
		mock_conv.assignment_status = "Unassigned"
		mock_conv.assignee = None
		mock_conv.priority = "Medium"
		mock_conv.last_assigned_on = None
		mock_conv.assignment_source = "Manual"
		mock_conv.whatsapp_account = "WA-ACC-1"

		with patch("frappe.get_doc", return_value=mock_conv), \
			 patch("frappe.desk.doctype.tag.tag.add_tag") as add_tag, \
			 patch("frappe.desk.doctype.tag.tag.remove_tag") as remove_tag:
			res = desk_api.set_conversation_tags("profile_1", ["VIP", "Urgent"])
			self.assertEqual(res["tags"], ["VIP", "Urgent"])
			self.assertEqual(add_tag.call_count, 2)
			remove_tag.assert_not_called()
			mock_publish.assert_called_once()
			self.assertEqual(mock_publish.call_args[0][1], "nudg_conversation_tags_updated")

	# -------------------------------------------------------------------------
	# 3. Collision Detection & Live Presence Tests
	# -------------------------------------------------------------------------

	def test_publish_presence_guest_denied(self):
		"""Guest cannot publish presence."""
		frappe.local.session.user = "Guest"
		with self.assertRaises(frappe.PermissionError):
			api.publish_presence("CONV-001", "viewing")

	@patch("nudg.api._assert_profile_allowed", return_value="WA-1")
	@patch("nudg.api.publish_account_event")
	def test_publish_presence_viewing(self, mock_publish, _allowed):
		"""Verify viewing action broadcasts nudg_agent_viewing."""
		res = api.publish_presence("CONV-001", "viewing")
		self.assertEqual(res["status"], "published")
		self.assertEqual(res["event"], "nudg_agent_viewing")
		mock_publish.assert_called_once()
		self.assertEqual(mock_publish.call_args.args[1], "nudg_agent_viewing")
		self.assertEqual(mock_publish.call_args.args[2]["conversation_id"], "CONV-001")
		self.assertTrue(mock_publish.call_args.args[2]["active"])

	@patch("nudg.api._assert_profile_allowed", return_value="WA-1")
	@patch("nudg.api.publish_account_event")
	def test_publish_presence_typing(self, mock_publish, _allowed):
		"""Verify typing action broadcasts nudg_agent_typing."""
		res = api.publish_presence("CONV-001", "typing")
		self.assertEqual(res["event"], "nudg_agent_typing")
		self.assertTrue(res["payload"]["active"])

		# Stopped typing
		res_stop = api.publish_presence("CONV-001", "stopped_typing")
		self.assertEqual(res_stop["event"], "nudg_agent_typing")
		self.assertFalse(res_stop["payload"]["active"])

	def test_sync_todo_adds_without_clearing_other_assignees(self):
		"""A new assignee gets a ToDo and people already assigned stay assigned."""
		doc = frappe._dict(name="PROF-1", assignee="agent_a@example.com", priority="Medium", flags=frappe._dict())
		with patch("nudg.services.assignments._has_open_todo", return_value=False), \
			 patch("nudg.services.assignments._close_todos") as close, \
			 patch("frappe.desk.form.assign_to.add") as add:
			assignments._sync_todo(doc, user="agent_b@example.com")
		close.assert_not_called()
		add.assert_called_once()
		self.assertEqual(add.call_args.args[0]["assign_to"], ["agent_b@example.com"])
		self.assertEqual(add.call_args.args[0]["doctype"], "WA Profile")
		self.assertNotIn("notify", add.call_args.args[0])

	# -------------------------------------------------------------------------
	# 4. Round-Robin Auto-Routing Tests
	# -------------------------------------------------------------------------

	@patch("nudg.services.assignments.get_eligible_desk_agents")
	def test_auto_assign_round_robin_fair_distribution(self, mock_agents):
		"""Test round-robin routes across agents sequentially."""
		mock_agents.return_value = ["agent_a@example.com", "agent_b@example.com", "agent_c@example.com"]

		with patch("nudg.services.assignments.ensure_conversation") as mock_ensure, \
			 patch("nudg.services.assignments._notify_inbox"), \
			 patch("frappe.publish_realtime"), \
			 patch("nudg.services.assignments._sync_todo"), \
			 patch("nudg.services.assignments.get_user_wa_accounts", return_value=["WA-1"]):

			conv_docs = []
			for i in range(4):
				c = MagicMock()
				c.name = f"CONV-{i+1}"
				c.profile = f"profile_{i+1}"
				c.assignee = None
				c.get.side_effect = lambda field: "WA-1" if field == "whatsapp_account" else None
				c.assignment_status = "Unassigned"
				c.assignment_source = "Manual"
				c.last_assigned_on = None
				conv_docs.append(c)

			res1 = assignments.auto_assign_round_robin(conv_docs[0])
			self.assertEqual(res1["assignee"], "agent_a@example.com")
			self.assertEqual(res1["assignment_source"], "Round Robin")
			self.assertEqual(res1["assignment_status"], "Assigned")

			res2 = assignments.auto_assign_round_robin(conv_docs[1])
			self.assertEqual(res2["assignee"], "agent_b@example.com")

			res3 = assignments.auto_assign_round_robin(conv_docs[2])
			self.assertEqual(res3["assignee"], "agent_c@example.com")

	@patch("nudg.services.assignments.get_eligible_desk_agents")
	def test_auto_assign_skips_already_assigned(self, mock_agents):
		"""Already assigned conversations are not modified."""
		mock_agents.return_value = ["agent_a@example.com", "agent_b@example.com"]
		c = MagicMock()
		c.name = "CONV-LOCKED"
		c.profile = "profile_locked"
		c._assign = '["agent_assigned@example.com"]'

		res = assignments.auto_assign_round_robin(c)
		self.assertEqual(res["assignee"], "agent_assigned@example.com")
		c.save.assert_not_called()

	@patch("frappe.has_permission", return_value=True)
	@patch("nudg.api._ready", return_value=True)
	@patch("frappe.get_list")
	def test_get_inbox_tag_filtering(self, mock_get_list, mock_ready, mock_perm):
		"""Verify get_inbox filters conversations by tag."""
		profiles = [
			frappe._dict({"name": "prof_vip", "whatsapp_account": "WA-1", "phone_number": "+111"}),
			frappe._dict({"name": "prof_regular", "whatsapp_account": "WA-1", "phone_number": "+222"}),
		]
		mock_get_list.side_effect = lambda dt, **kwargs: profiles if dt == "WA Profile" else []

		with patch("nudg.services.assignments.get_conversation_map") as mock_map, \
		     patch("nudg.services.assignments.ensure_conversation"):
			mock_map.return_value = {
				"prof_vip": {"name": "c1", "tags": "VIP, Priority", "assignment_status": "Unassigned"},
				"prof_regular": {"name": "c2", "tags": "Support", "assignment_status": "Unassigned"},
			}
			res = api.get_inbox(tag="VIP")
			convs = res["conversations"]
			self.assertEqual(len(convs), 1)
			self.assertEqual(convs[0]["profile"]["name"], "prof_vip")


if __name__ == "__main__":
	unittest.main()

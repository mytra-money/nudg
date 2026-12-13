# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""Realtime events must reach only the people who may see the conversation.

``frappe.publish_realtime`` with neither ``user`` nor ``room`` goes to every desk user on
the site, which on a shared site means every company.
"""

from __future__ import annotations

import ast
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from nudg import widget_api

PACKAGE = pathlib.Path(widget_api.__file__).resolve().parent


def _inbox(members: list[str], owner: str = "owner@example.com"):
	return SimpleNamespace(
		name="INBOX-1",
		owner=owner,
		members=[SimpleNamespace(user=user) for user in members],
	)


class TestRealtimeScope(unittest.TestCase):
	def test_every_publish_realtime_call_names_a_user_or_a_room(self):
		offenders = []
		for path in PACKAGE.rglob("*.py"):
			if "tests" in path.parts or "patches" in path.parts:
				continue
			tree = ast.parse(path.read_text(encoding="utf-8"))
			for node in ast.walk(tree):
				if not isinstance(node, ast.Call):
					continue
				func = node.func
				name = getattr(func, "attr", getattr(func, "id", ""))
				if name != "publish_realtime":
					continue
				keywords = {kw.arg for kw in node.keywords}
				if not keywords & {"user", "room"}:
					offenders.append(f"{path.relative_to(PACKAGE)}:{node.lineno}")
		self.assertEqual(offenders, [], "site-wide realtime broadcast")

	def test_inbox_update_goes_to_members_and_owner_only(self):
		inbox = _inbox(["a@example.com", "b@example.com"])
		conv = SimpleNamespace(name="CONV-1", status="Open")
		with patch.object(widget_api.frappe, "publish_realtime") as publish:
			widget_api._publish_inbox_update(inbox, conv, {"name": "MSG-1", "body": "hi"})
		users = sorted(call.kwargs["user"] for call in publish.call_args_list)
		self.assertEqual(users, ["a@example.com", "b@example.com", "owner@example.com"])

	def test_unread_reset_goes_to_the_inbox_members_only(self):
		inbox = _inbox(["a@example.com"])
		conv = SimpleNamespace(name="CONV-1", inbox="INBOX-1")
		with (
			patch.object(widget_api.frappe, "get_cached_doc", return_value=inbox),
			patch.object(widget_api.frappe, "publish_realtime") as publish,
		):
			widget_api._publish_unread_reset(conv)
		users = sorted(call.kwargs["user"] for call in publish.call_args_list)
		self.assertEqual(users, ["a@example.com", "owner@example.com"])
		for call in publish.call_args_list:
			self.assertEqual(call.args[1]["unread_count"], 0)

	def test_no_visitor_session_token_is_published(self):
		source = (PACKAGE / "widget_api.py").read_text(encoding="utf-8")
		self.assertNotIn("pubsub_token}", source)

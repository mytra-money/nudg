# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

"""The visitor's widget is told about new replies over the socket instead of asking for them.

Each conversation has a secret room named after its ``pubsub_token``. Only the visitor's
signed-session calls ever reveal that token, so only that visitor can listen in.
"""

from __future__ import annotations

import pathlib
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from nudg import widget_api

WIDGET_PAGE = pathlib.Path(widget_api.__file__).resolve().parent / "www" / "nudg_widget.html"


def _room_events(publish) -> list[tuple[str, dict]]:
	"""(room, payload) for every ``nudg_widget`` event published."""
	return [
		(call.kwargs["room"], call.args[1])
		for call in publish.call_args_list
		if call.args and call.args[0] == "nudg_widget"
	]


class IntegrationTestVisitorRealtime(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("visitor_realtime_test")
		self.addCleanup(frappe.db.rollback, save_point="visitor_realtime_test")
		self.addCleanup(frappe.set_user, "Administrator")
		self.inbox = frappe.get_doc(
			doctype="Nudg Inbox",
			inbox_name=f"Realtime {frappe.generate_hash(length=6)}",
			status="Active",
		).insert()
		self.token = self.inbox.website_token
		self.session = widget_api.create_or_resume_session(self.token)["session_token"]

	def _visitor_says(self, text: str) -> dict:
		return widget_api.send_message(self.token, self.session, text)

	def test_a_visitor_message_is_pushed_to_that_conversations_room_only(self):
		with patch.object(frappe, "publish_realtime") as publish:
			sent = self._visitor_says("hello")
		pubsub_token = sent["pubsub_token"]
		events = _room_events(publish)
		self.assertEqual(len(events), 1)
		room, payload = events[0]
		self.assertEqual(room, f"task_progress:{pubsub_token}")
		self.assertEqual(payload["type"], "message")
		self.assertEqual(payload["message"]["content"], "hello")

	def test_an_agent_reply_reaches_the_visitor_without_private_fields(self):
		conv = self._visitor_says("hello")
		conversation = frappe.db.get_value("Nudg Message", conv["message"]["name"], "conversation")
		with patch.object(frappe, "publish_realtime") as publish:
			widget_api.send_widget_reply(conversation, "on it")
		room, payload = _room_events(publish)[0]
		self.assertEqual(room, f"task_progress:{conv['pubsub_token']}")
		self.assertEqual(payload["message"]["content"], "on it")
		self.assertEqual(payload["message"]["sent_or_received"], "Sent")
		self.assertEqual(
			set(payload["message"]),
			{"name", "content", "sent_or_received", "sender_full_name", "content_type", "creation"},
		)

	def test_status_changes_reach_the_visitor(self):
		sent = self._visitor_says("hello")
		conversation = frappe.db.get_value("Nudg Message", sent["message"]["name"], "conversation")
		with patch.object(frappe, "publish_realtime") as publish:
			widget_api.update_widget_conversation_status(conversation, "Resolved")
		room, payload = _room_events(publish)[0]
		self.assertEqual(room, f"task_progress:{sent['pubsub_token']}")
		self.assertEqual(payload["type"], "status")
		self.assertEqual(payload["status"], "Resolved")

	def test_csat_updates_the_visitors_other_tabs(self):
		sent = self._visitor_says("hello")
		conversation = frappe.db.get_value("Nudg Message", sent["message"]["name"], "conversation")
		widget_api.update_widget_conversation_status(conversation, "Resolved")
		with patch.object(frappe, "publish_realtime") as publish:
			widget_api.submit_csat(self.token, self.session, 5)
		_, payload = _room_events(publish)[0]
		self.assertEqual(payload["csat_rating"], 5)

	def test_two_visitors_never_share_a_room(self):
		first = self._visitor_says("one")
		other_session = widget_api.create_or_resume_session(self.token)["session_token"]
		second = widget_api.send_message(self.token, other_session, "two")
		self.assertNotEqual(first["pubsub_token"], second["pubsub_token"])

	def test_a_reply_without_a_token_is_not_broadcast(self):
		class Anonymous:
			pubsub_token = None

		with patch.object(frappe, "publish_realtime") as publish:
			widget_api._publish_visitor_message(Anonymous(), {"name": "MSG"})
		publish.assert_not_called()

	def test_a_fresh_load_returns_the_latest_messages_oldest_first(self):
		sent = self._visitor_says("m1")
		conversation = frappe.db.get_value("Nudg Message", sent["message"]["name"], "conversation")
		for text in ("m2", "m3", "m4"):
			widget_api.send_widget_reply(conversation, text)
		latest = widget_api.get_messages(self.token, self.session, limit=2)["messages"]
		self.assertEqual([m["content"] for m in latest], ["m3", "m4"])
		everything = widget_api.get_messages(self.token, self.session)["messages"]
		self.assertEqual([m["content"] for m in everything], ["m1", "m2", "m3", "m4"])

	def test_private_notes_are_never_returned_to_the_visitor(self):
		sent = self._visitor_says("hello")
		conversation = frappe.db.get_value("Nudg Message", sent["message"]["name"], "conversation")
		frappe.get_doc(
			doctype="Nudg Message",
			conversation=conversation,
			inbox=self.inbox.name,
			direction="Outgoing",
			content_type="text",
			sender_type="User",
			sender_name="Agent",
			delivery_status="Sent",
			is_private=1,
			body="internal only",
		).insert(ignore_permissions=True)
		contents = [m["content"] for m in widget_api.get_messages(self.token, self.session)["messages"]]
		self.assertNotIn("internal only", contents)


class TestWidgetPageDoesNotPoll(IntegrationTestCase):
	"""The page must stay quiet between events; a timer here would put polling back."""

	def test_no_timers_in_the_widget_page(self):
		source = WIDGET_PAGE.read_text(encoding="utf-8")
		self.assertNotIn("setInterval", source)
		self.assertNotIn("setTimeout", source)

	def test_the_widget_listens_on_the_conversation_room(self):
		source = WIDGET_PAGE.read_text(encoding="utf-8")
		self.assertIn('"nudg_widget"', source)
		self.assertIn("task_subscribe", source)

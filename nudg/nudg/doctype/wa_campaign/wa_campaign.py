# Copyright (c) 2026, Nudg and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, today

from nudg.services.campaign_schedules import end_date_for


class WACampaign(Document):
	def validate(self):
		self._set_account()
		self._validate_audience_account()
		self._set_dates()
		self._load_recipients()
		self._set_status()

	def _set_account(self):
		source = (self.schedule_source or "Campaign").strip() or "Campaign"
		self.schedule_source = "Template" if source == "Template" else "Campaign"
		if self.schedule_source == "Template":
			if not self.whatsapp_template or not frappe.db.exists("WA Template", self.whatsapp_template):
				frappe.throw(_("Select a WhatsApp template."))
			template_account = frappe.db.get_value("WA Template", self.whatsapp_template, "whatsapp_account")
			if not template_account or (self.whatsapp_account and self.whatsapp_account != template_account):
				frappe.throw(_("Choose a template from this WhatsApp account."), frappe.PermissionError)
			self.whatsapp_account = template_account
			self.campaign = None
			return
		if not self.campaign:
			frappe.throw(_("Select a campaign."))
		if not frappe.db.exists("UTM Campaign", self.campaign):
			frappe.throw(_("Campaign {0} was not found.").format(self.campaign))
		self.whatsapp_account = frappe.db.get_value("UTM Campaign", self.campaign, "whatsapp_account")
		self.whatsapp_template = None

	def _validate_audience_account(self) -> None:
		from nudg.security import get_user_wa_accounts

		if not self.whatsapp_account or self.whatsapp_account not in get_user_wa_accounts():
			frappe.throw(_("You cannot schedule messages for this WhatsApp account."), frappe.PermissionError)
		if self.recipient_type in ("WA Profile", "WA Recipient List") and self.recipient:
			account = frappe.db.get_value(self.recipient_type, self.recipient, "whatsapp_account")
			if account != self.whatsapp_account:
				frappe.throw(_("Choose recipients from this WhatsApp account."), frappe.PermissionError)

	def _set_dates(self):
		"""End date is calculated the same way as an Email Campaign."""
		if not self.start_date:
			frappe.throw(_("Start Date is required."))
		if self.trigger_time in (None, ""):
			frappe.throw(_("Trigger Time is required."))
		previous = self.get_doc_before_save()
		start_changed = previous is None or str(getattr(previous, "start_date", "") or "") != str(self.start_date)
		if start_changed and getdate(self.start_date) < getdate(today()):
			frappe.throw(_("Start Date cannot be before the current date."))
		end = end_date_for(self.start_date, self._schedule_days())
		if not end:
			if self.schedule_source == "Template":
				frappe.throw(_("Select a WhatsApp template."))
			frappe.throw(_("Please set up the Campaign Schedule in the Campaign {0}").format(self.campaign))
		self.end_date = end

	def _schedule_days(self) -> list[int]:
		if (self.schedule_source or "Campaign") == "Template":
			return [0]
		if not self.campaign or not frappe.db.exists("DocType", "WA Campaign Schedule"):
			return []
		rows = frappe.get_all(
			"WA Campaign Schedule",
			filters={"parent": self.campaign, "parenttype": "UTM Campaign"},
			fields=["send_after_days"],
			limit_page_length=0,
		)
		if not isinstance(rows, list):
			return []
		return [int(row.get("send_after_days") or 0) for row in rows]

	def _load_recipients(self):
		from nudg.services.campaign_replies import apply_unsubscribe, remembered_unsubscribed, set_audience_unsubscribed

		submitted = list(self.recipients or [])
		previous = self.get_doc_before_save()
		previous_rows = list(getattr(previous, "recipients", None) or []) if previous else None
		rows = recipient_rows(self.recipient_type, self.recipient)
		if not rows:
			frappe.throw(_("This profile or recipient list has no phone numbers."))
		merged, edits = apply_unsubscribe(rows, submitted, remembered_unsubscribed(self.name), previous_rows)
		for phone, flag in edits:
			set_audience_unsubscribed(phone, flag, self.whatsapp_account)
		self.set("recipients", [])
		for row in merged:
			self.append("recipients", row)

	def _set_status(self):
		if self.status == "Cancelled":
			return
		on = getdate(today())
		start = getdate(self.start_date)
		end = getdate(self.end_date) if self.end_date else start
		if on < start:
			self.status = "Scheduled"
		elif on <= end:
			self.status = "In Progress"
		else:
			self.status = "Completed"


def recipient_rows(recipient_type: str | None, recipient: str | None) -> list[dict]:
	"""People from a WhatsApp profile or a recipient list."""
	recipient_type = (recipient_type or "").strip()
	recipient = (recipient or "").strip()
	if recipient_type not in ("WA Profile", "WA Recipient List"):
		frappe.throw(_("Recipient type must be WA Profile or WA Recipient List."))
	if not recipient:
		frappe.throw(_("Select a recipient."))
	if recipient_type == "WA Recipient List":
		return _rows_from_list(recipient)
	return _rows_from_profile(recipient)


def _rows_from_list(list_name: str) -> list[dict]:
	if not frappe.db.exists("WA Recipient List", list_name):
		frappe.throw(_("Recipient List {0} was not found.").format(list_name))
	fields = ["mobile_number", "recipient_name", "recipient_data"]
	if frappe.db.has_column("WA Recipient", "unsubscribed"):
		fields.append("unsubscribed")
	people = frappe.get_all(
		"WA Recipient",
		filters={"parent": list_name, "parenttype": "WA Recipient List"},
		fields=fields,
		limit_page_length=0,
	)
	if not isinstance(people, list):
		return []
	return [
		{
			"mobile_number": person.get("mobile_number"),
			"recipient_name": person.get("recipient_name"),
			"recipient_data": person.get("recipient_data"),
			"unsubscribed": 1 if person.get("unsubscribed") else 0,
		}
		for person in people
		if person.get("mobile_number")
	]


def _rows_from_profile(profile: str) -> list[dict]:
	if not frappe.db.exists("WA Profile", profile):
		frappe.throw(_("Profile {0} was not found.").format(profile))
	row = frappe.db.get_value("WA Profile", profile, ["profile_name", "phone_number"], as_dict=True) or {}
	phone = (row.get("phone_number") or "").strip()
	if not phone:
		frappe.throw(_("Profile {0} has no phone number.").format(profile))
	return [
		{
			"mobile_number": phone,
			"recipient_name": row.get("profile_name") or profile,
			"unsubscribed": 0,
		}
	]


@frappe.whitelist()
def preview_recipients(recipient_type: str | None = None, recipient: str | None = None) -> list[dict]:
	"""Fill the recipient grid when the profile or list changes."""
	frappe.has_permission("WA Campaign", "read", throw=True)
	if not (recipient_type or "").strip() or not (recipient or "").strip():
		return []
	return recipient_rows(recipient_type, recipient)

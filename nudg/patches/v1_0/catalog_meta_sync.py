"""Prepare catalogs for two-way Meta sync.

- A catalog must belong to a WhatsApp account to sync, so catalogs without one
  move to the default account.
- WhatsApp matches products by retailer id, which used to fall back to the SKU
  at send time. Store that fallback.
- Earlier builds wrote a placeholder "sync is not enabled" error on every
  catalog. Clear it so the real sync status shows.
- Meta catalog ids are numeric. A typed placeholder such as "meta_cat_1" can
  never match a Meta catalog and would now block every save, so clear it.
"""

import frappe

OLD_PLACEHOLDER = "Meta Commerce Catalog sync is not enabled in this build.%"


def execute():
	if not frappe.db.table_exists("WA Catalog") or not frappe.db.table_exists("WA Catalog Item"):
		return

	default_account = frappe.db.get_value("WA Account", {"is_default": 1}, "name")
	if default_account:
		frappe.db.sql(
			"""
			UPDATE `tabWA Catalog`
			SET whatsapp_account = %s
			WHERE IFNULL(whatsapp_account, '') = ''
			""",
			default_account,
		)
		frappe.db.sql(
			"""
			UPDATE `tabWA Catalog Item` item
			INNER JOIN `tabWA Catalog` catalog ON catalog.name = item.catalog
			SET item.whatsapp_account = catalog.whatsapp_account
			WHERE IFNULL(item.whatsapp_account, '') != IFNULL(catalog.whatsapp_account, '')
			"""
		)

	frappe.db.sql(
		"""
		UPDATE `tabWA Catalog Item`
		SET meta_retailer_id = TRIM(sku)
		WHERE IFNULL(meta_retailer_id, '') = '' AND IFNULL(TRIM(sku), '') != ''
		"""
	)

	frappe.db.sql(
		"""
		UPDATE `tabWA Catalog`
		SET sync_status = 'Not Synced', sync_error = NULL
		WHERE sync_error LIKE %s
		""",
		OLD_PLACEHOLDER,
	)

	frappe.db.sql(
		"""
		UPDATE `tabWA Catalog`
		SET sync_error = CONCAT('Cleared Meta Catalog ID "', meta_catalog_id, '" because it is not a numeric Meta id.'),
			meta_catalog_id = NULL, is_connected = 0, sync_status = 'Not Synced'
		WHERE IFNULL(meta_catalog_id, '') != '' AND meta_catalog_id NOT REGEXP '^[0-9]+$'
		"""
	)

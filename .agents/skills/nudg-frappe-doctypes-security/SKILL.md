---
name: nudg-frappe-doctypes-security
description: Create and update Nudg DocTypes, custom fields in install.py, hooks, and multi-tenant company/account isolation in nudg/security.py.
---

# Nudg DocTypes & Multi-Tenant Security Skill

Use this skill when adding or modifying DocTypes (`nudg/nudg/doctype/`), custom fields (`nudg/install.py`), or permission rules (`nudg/security.py`, `nudg/hooks.py`).

## DocType Rules

- Never manually edit `# begin: auto-generated types` blocks in DocType `.py` files.
- Follow standard lifecycle order: `validate`, `before_insert` / `after_insert`, `before_save`, `on_update`, `on_trash`.
- Keep DocType `.json` `module` set to `"Nudg"` and configure role permissions (`System Manager`, `WhatsApp Manager`, `WhatsApp User`).
- Add unit/integration tests inside the DocType folder (`test_<doctype>.py`).

## Multi-Tenant Isolation (`nudg/security.py`)

- **Account-scoped DocTypes:** Filtered by `WA Account` via `User Permission` (`get_user_wa_accounts`, `ensure_account_user_permission`).
- **Company-scoped DocTypes (`Nudg Company`, `Nudg External Site`):**
  - `NudgCompany.after_insert` grants `User Permission` for `Nudg Company` to non-Administrator `owner_user`.
  - `bind_company_on_create` auto-populates `nudg_company` from `default_user_company()` on insert.
  - `has_company_permission` / `has_external_site_permission` and `get_tenant_company_query` enforce tenant boundaries while letting `Administrator` / `System Manager` bypass.
  - Always call `clear_company_caches()` on `on_update` / `on_trash` / `User Permission` changes.
- **Custom Fields:** Define in `nudg/install.py` and register hooks in `nudg/hooks.py` (`doc_events`, `permission_query_conditions`, `has_permission`).

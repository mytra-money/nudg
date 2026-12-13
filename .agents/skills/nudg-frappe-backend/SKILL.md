---
name: nudg-frappe-backend
description: Write and maintain Frappe Framework v15 Python backend code, whitelisted APIs, DocType controllers, and services in Nudg following repo conventions.
---

# Nudg Frappe Backend Skill

Use this skill when writing or editing Python modules under `nudg/`.

## Core Conventions

1. **Formatting & Typing:**
   - Python `>=3.10`, **tab indentation**, `line-length = 110`, double quotes (`pyproject.toml`).
   - All `@frappe.whitelist()` methods MUST have full parameter and return type annotations (`require_type_annotated_api_methods = True` in `nudg/hooks.py`).
   - Put type-only imports inside `if TYPE_CHECKING:`.
   - Start every `.py` file with:
     ```python
     # Copyright (c) 2026, Nudg and contributors
     # For license information, please see license.txt
     ```
2. **API & Security Guards:**
   - User-facing desk/inbox APIs live in `nudg/desk_api.py` and `nudg/api.py`.
   - Always call `_require_login()` or `_require_manager()` and verify account/company access before reading or mutating tenant records.
   - Use `frappe.get_list` for all user-facing queries (never `frappe.get_all` to bypass permissions).
3. **Zero Tight Coupling:**
   - Core domain modules (`nudg/services/`, `nudg/chatbot/`) must not import `whatsapp.*`, `raven.*`, or `erpnext.*` directly; use guarded adapter modules under `nudg/integrations/`.
4. **Secrets & Logging:**
   - Store tokens/secrets in `Password` fields (`get_password` / `set_encrypted_password`).
   - Redact tokens (`EAA...`), OAuth codes, and secrets before calling `frappe.log_error(...)` or returning errors to the client.
5. **Frappe Reference:**
   - Check `/home/nagaraju/Mytra/frappe-v15/apps/frappe/` when verifying any Frappe ORM, DocType, or hook behavior.

## Validation

```bash
python3 -m py_compile <file>.py
```

---
name: nudg-testing-verification
description: Run and write backend Python tests and frontend Vitest + Vite builds for Nudg without breaking site config or mocking assumptions.
---

# Nudg Testing & Verification Skill

Use this skill to verify backend and frontend changes in Nudg before committing.

## Backend Tests

If `bench run-tests --app nudg` reports `Testing is disabled for the site!`, run `unittest` directly using bench's virtualenv with `frappe.init('whatsdesk.localhost')`:

```bash
cd /home/nagaraju/Mytra/frappe-v15/sites
PYTHONPATH=/home/nagaraju/Mytra/frappe-v15/apps/frappe:/home/nagaraju/Mytra/frappe-v15/apps/nudg \
  /home/nagaraju/Mytra/frappe-v15/env/bin/python -c "
import frappe, unittest
frappe.init('whatsdesk.localhost')
frappe.connect()
suite = unittest.defaultTestLoader.loadTestsFromName('nudg.tests.test_embedded_signup')
res = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if res.wasSuccessful() else 1)
"
```

Also run syntax checks:

```bash
python3 -m py_compile nudg/<changed_file>.py
```

### Mocking Guidelines
- When mocking `frappe.db.get_value` in `unittest.TestCase`, guard any `frappe.db.get_single_value` calls in code under test or mock them explicitly (since `get_single_value` calls `get_meta`, which reads `frappe.db.get_value`).

## Frontend Tests & Build

Vitest 5 and Rolldown require Node 24 (`node:util.styleText`):

```bash
cd /home/nagaraju/Mytra/frappe-v15/apps/nudg/frontend
PATH="/home/nagaraju/.nvm/versions/node/v24.21.0/bin:$PATH" npx vitest run
PATH="/home/nagaraju/.nvm/versions/node/v24.21.0/bin:$PATH" npm run build
```

---
name: nudg-meta-whatsapp-integrations
description: Implement and debug Meta WhatsApp Cloud API integrations in Nudg, including Embedded Signup v4, Coexistence, live Meta diagnostics, and inbound webhooks.
---

# Nudg Meta & WhatsApp Integrations Skill

Use this skill when working on `nudg/integrations/embedded_signup.py`, `nudg/integrations/coexistence.py`, `nudg/integrations/webhook.py`, or WhatsApp adapters.

## Key Flows

1. **Embedded Signup v4 (`nudg/integrations/embedded_signup.py`):**
   - `complete_signup()` exchanges the OAuth `code` for a customer token (`exchange_code`), detects Coexistence (`_phone_mode`), prefers `messaging_account_id` over `waba_id` for `/{id}/subscribed_apps`, registers Cloud API numbers (`register_phone`), checks `check_waba_payment_method()`, and upserts `WA Account` with `embedded_signup = 1`.
   - `_request_graph()` extracts Meta `code`, `error_subcode`, and `error_user_msg` / `error_user_title` and redacts tokens/codes.
   - `diagnose_connection()` and `diagnose_account()` query Meta live (`GET /{phone_number_id}`, `GET /{waba_id}/subscribed_apps`) and `WA Settings.webhook_verify_token` to return `{ready, health, issues, checks}` with actionable `How to fix` guidance.
2. **Inbound Webhooks (`nudg/integrations/webhook.py`):**
   - Endpoint: `/api/method/nudg.integrations.webhook.handler` (alias `.receive`).
   - `GET`: verifies `hub.verify_token` against `WA Settings.webhook_verify_token`.
   - `POST`: verifies `X-Hub-Signature-256` against `WA Settings.webhook_secret` when set, handles remote sites (`site_store`), or delegates to `whatsapp.whatsapp.webhook.handler` with fallback to `_handle_event()`.
3. **Meta Error Handling:**
   - Never swallow Meta permission/billing errors (e.g. `#10 User cannot access paid message account`) behind generic success messages; classify them via `classify_meta_issue()`.

---
name: nudg-frontend-design
description: Design and build Vue 3 + TypeScript + frappe-ui pages, dialogs, and components in Nudg's frontend SPA with Espresso tokens, proper error handling, and Vitest coverage.
---

# Nudg Frontend & Design Skill

Use this skill when designing or modifying UI components, pages, stores, or styles in `frontend/src/`.

## Stack & Layout

- **Framework:** Vue 3 (`<script setup lang="ts">`), TypeScript, Tailwind CSS, `frappe-ui`
- **Entry & Routing:** `frontend/src/App.vue`, `frontend/src/router.ts`
- **Stores:** `frontend/src/stores/desk.ts` (`useDesk()`), `frontend/src/stores/channels.ts`
- **Build output:** `nudg/public/frontend/` and `nudg/www/nudg.html` (via `npm run build` in `frontend/`)

## Design & UX Conventions

1. **Use `frappe-ui` primitives & Espresso tokens:**
   - Prefer `Button`, `Dialog`, `FormControl`, `Checkbox`, `Password`, `Alert`, `Badge`, `toast`, and `call` from `frappe-ui`.
   - Use semantic Espresso tokens (`bg-surface-gray-1`, `bg-surface-white`, `text-ink-gray-9`, `text-ink-gray-6`, `border-outline-gray-2`, `bg-surface-amber-1`, `border-outline-red-2`, etc.) rather than hardcoded hex colors.
2. **Error & Status Feedback:**
   - Always format backend/Meta errors using `errorText(err, fallback)` from `@/utils/errors` (never `userFacingError` or raw tracebacks).
   - Never show a green "Connected" success state if Meta setup returned warnings or `ready === false`; render actionable diagnostics (`title`, `detail`, `action`, and retry controls).
3. **Multi-Account Context:**
   - Read the active WhatsApp account and account list from `useDesk()`.
   - Refresh `desk.load()` after account creation, updates, or permission changes.

## Validation

Run with Node 24 (`~/.nvm/versions/node/v24.21.0/bin` in `PATH` if default `node` is v18):

```bash
cd frontend
npx vitest run
npm run build
```

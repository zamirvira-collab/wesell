# WE-SELL Cars and Dealerships • 12 December 2026

**Hold production and Apple submission.** Local release candidate d76cc92 passed the scoped regressions. No deployment performed. DealerCenter excluded.

## Provenance and change

The original clean staging/inquiry-hardening checkout was cc9096e. Verified fix/staging-integrated-20261212 pointed to 0905df8317abd58b91bae27739c1cb9e25838a42. Created staging/release-audit-0905df8 in an independent local clone at that exact baseline. Deployment provenance supplied by the owner. No remote hosting record verified. Used separate WESELL-review/Cars and Dealers sources and the local iOS manifest because the web commit contains no Xcode projects.

One reproduced defect caused four failing assertions. A synthetic active vehicle with an unknown condition was hidden by mobile inventory and search but could still be viewed, saved, linked from account saves and inquired about on the web. app.py now requires new or used on those paths. Existing saves remain removable. No data edits, schema migration or visual redesign. Confirm staging counts by condition before rollout and review any nonstandard values with inventory owners.

## Final evidence

| Check | Result and boundary |
|---|---|
| SQLite | 18 existing and 13 expanded scenarios passed, zero failures |
| PostgreSQL 18 | Same 31 passed using a private Unix socket, synthetic schemas and fresh connections. Schema replay preserved rows. Public fixture dump, restore, rows, sequences, transaction rollback and restored inventory API passed |
| Customer | Registration, consent receipt, login, recovery, simulated social session, logout, session invalidation and deletion code rejection and confirmation passed |
| Marketplace | New and used inventory, hidden listings, ZIP, sorting, paging, filters, detail, account save isolation and removal, seller consent, storage and repeat submission limit passed |
| Dealership | Registration pending approval, dashboard tabs, vehicle creation, billing isolation, staff restrictions, revocation and closure request checks passed |
| Inquiries | Agreement, routing, private access, appointment response and confirmation passed. Mock SMTP captured recipient, reply address and both message formats with consent off and on |
| AI Tools | Node simulation passed shopper paging, comparison, cost, fallback and clearing, dealer median, reply and ad templates, simulated model output and cleanup |
| Policies and permissions | Terms, privacy, cookies and AI routes, dealer policy gate, stale consent rejection, receipt deduplication, CSRF, secure cookie attributes, role checks, API validation and limits passed. No legal certification or live database grant review |
| Web | 26 in-process smoke assertions and 60 local link targets passed. 41 Python and 51 template syntax checks and selected JS syntax checks passed |
| Layout and performance | 12 rendered pages at 320, 390, 768 and 1440 CSS pixels in headless Chrome, 48/48 without page horizontal overflow. Static HTML, local styles, page scripts removed. Median of 11 Flask test-client requests per page ranged from 0.20 to 23.27 ms with 30 synthetic vehicles. Slowest was dealer inventory. No network, browser paint or load prediction |
| iOS | Both unsigned generic iOS Release builds passed under Xcode 27.2. Swift fixture decoding, routing, directory, ZIP and dealer selection checks passed. Both builds skipped App Intents metadata extraction without that framework. Cars privacy manifest syntax passed |

Initial sandbox errors for PostgreSQL shared memory and Swift macros cleared during authorized reruns. No outstanding failures in executed checks. The 31 scenarios repeat across engines. Smoke and contract checks overlap.

## Repeat locally

Use a clean checkout with no environment files, Python 3.12 with requirements installed, Node and PostgreSQL binaries on PATH. Use a disposable macOS runner without production configuration. Run from the repository root.

```sh
python3 -B test_cars_workflows.py
python3 -B audit/staging/scenarios.py
python3 -B audit/staging/native.py
python3 -B audit/staging/offline.py
python3 -B audit/staging/ai-input.py | node audit/staging/ai-check.js
python3 -B audit/staging/layout.py
```

Open the generated index in an isolated offline browser that can read its local frames. Compare the requested and actual widths. The native script starts and stops its own temporary PostgreSQL server. Swift checks require the separate review projects and checks scripts with Website mapped to this candidate.

## Required before production

1. Verify the exact staged and current live release IDs independently. Diff the proposed build against the live release for unrelated changes. Deploy only to a confirmed separate HTTPS staging service with a disposable database and sandbox providers. Check startup logs, permissions for the runtime role, ownership, default grants, schema migration privileges and TLS. Confirm cross-account and staff restrictions with synthetic accounts.
2. Repeat signup, social login, reset, deletion, seller intake, inventory creation and edits, saved cars and inquiries through the browser. Verify inbox delivery, links and opt-out behavior with a test mail sink. Exercise browser AI with and without supported models. Validate consent behavior and obtain policy and privacy sign-off.
3. Measure cold and warm page performance, asset transfers, query latency and concurrency on representative staging volume. Check touch controls, keyboard, menus, forms, cookies and scrolling with scripts enabled. Run both apps against staging on minimum-supported and latest iOS devices. Verify deep links, authentication, account deletion, inventory, notifications and return from web flows. Confirm signing, entitlements, privacy declarations and app versions. Apple submission requires separate explicit approval.

See [backup, deployment and rollback](RELEASE-RUNBOOK.md).

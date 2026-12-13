# WE-SELL Cars and WE-SELL Dealerships | Controlled staging, December 12, 2026

**Production and Apple submission remain NO-GO.** Local verification passed. Hosted staging is on hold pending isolation evidence and explicit authorization. DealerCenter is excluded. No remote writes or live messages were made.

## Release identity

Verified the direct ancestry 0905df8 → d76cc92 → 7a0d77c. The first commit is the owner-provided staging baseline. Verify the running revision separately in the hosting control plane. The second restricts public detail, save, saved list links and inquiry to new or used vehicles. The third only adds the audit and tests. The four eligibility failures previously reproduced at baseline pass here.

New application change 0584650 sets a 30-second deadline per local AI operation, including startup and a batch of dealer prompts. The old controls could stay disabled indefinitely when the model stopped responding. The new code aborts on timeout, restores the existing fallback, disposes late sessions and ignores late results. A slow first download may fall back. No schema, design or native application changes. Commit 887ad1f adds browser and regression coverage. The report commit has the same application content.

## Results

| Suite | Result |
|---|---|
| SQLite | 18 original and 15 expanded passed. One additional PostgreSQL-only deletion and mail scenario intentionally skipped |
| PostgreSQL 18 | 18 original and 16 expanded passed. Private temporary cluster, local peer authentication, Unix socket only, no external database credentials. Schema replay, public fixture export, restore, row and sequence comparison, rollback and restored API passed |
| Offline HTTP and links | 26 smoke checks and 60 local link targets passed, including expected HTTP 400 validation responses |
| Chrome with JS | 21 navigation and interaction assertions, zero uncaught JS exceptions at 390 × 844. Registration, login, price filter, account save, Saved Cars, inquiry, shopper search and paging, dealer login via fixture, dealer search, inventory edit link and both fallbacks passed |
| AI | Simulated success, stalled create and prompt, late response cleanup, guide comparison and costs, dealer median, replies and ads passed. Actual browser produced fallback, no successful inference verified |
| iOS | 37 source manifest entries checked. Staging-specific bundle IDs and display names, stage.invalid origin, production navigation rejection, property lists, Swift decoding and routing checks passed. Both unsigned generic iOS Release builds passed. No physical iPhone detected |
| Previous supporting evidence | 48 static layout checks at 320, 390, 768 and 1440 px. Prior server timings used 30 synthetic vehicles. No hosted load or interactive Safari conclusion |

Account and dealer checks include registration, stale consent rejection, session invalidation, recovery, role and billing isolation, approval status, seller submission, duplicate limits, inquiry access, appointment acceptance and closure requests. New tests verify edit ownership, price validation, stale edit protection, deactivation and reactivation, seller receipt reference/version/timestamp, reset link origin, deletion code throttling and deletion with associated leads, saves and codes. Terms, privacy, cookie and dealer policy pages, buyer, dealer, seller and inquiry receipts and policy version gating were checked. This does not certify legal compliance or production grants.

The first Chrome run exceeded the shopper output wait. A deterministic simulated stalled operation also failed on the original code. A dealer test initially used a different cookie origin and was corrected in the harness. Both final runs passed. Email tests capture messages in memory, including consent-dependent dealer contact fields. They do not demonstrate inbox receipt.

### Browser isolation

From the checkout root, with the application dependencies installed, run `P=/path/to/venv/bin/python node audit/staging/browser.mjs` on macOS. The launcher uses --password-store=basic and --use-mock-keychain with a new temporary profile, isolated HOME and TMPDIR, sync and background networking disabled and external name resolution blocked. Page requests use a pipe to the Flask fixture at stage.invalid. External requests and images are blocked. The fixture manages session cookies, so live browser cookie enforcement, images, TLS and OAuth redirects need separate verification. No personal profile, Keychain utilities or system changes are required. The test cannot observe macOS dialogs.

## Staging-only release sequence

1. Record the approved repository, dedicated staging service, HTTPS origin, controlled inbox allowlist and active hosting release. The audit checkout has no configured remote. Do not infer identity from a hostname alone. Confirm CI branch rules including preview deployments, build hooks and secret scopes. Disable any production trigger for this staging ref. Use an approved staging-only identity. Never include credentials in URLs, logs or reports.
2. Require a hosting administrator to compare redacted database resource IDs, runtime roles, secret references and grants against production. Confirm separate database, user, session signing secret, mail sandbox, OAuth clients and callbacks, storage, caches and queues. Deny the staging identity access to production. Verify TLS, runtime least privilege and startup DDL requirements. Set WESELL_PUBLIC_BASE_URL and WESELL_CARS_RESET_ORIGIN to the approved staging origin. Missing configuration can default to production. Block external deliveries except the designated sink. Keep excluded integrations disabled.
3. Verify the approved remote contains the baseline ancestry using a complete release clone. This local repository is shallow. Confirm the target branch is absent and review the exact diff, including existing artifacts, for unintended files. Pin the approved full commit ID. Review the dry run before requesting explicit approval for the push. The following template creates only a new branch. The empty lease requires absence and prevents replacement of an existing branch.

```sh
set -eu
: "${APPROVED_SHA:?full audited SHA required}"
ref=refs/heads/staging/controlled-7a0d77c
test "$(git rev-parse "$ref")" = "$APPROVED_SHA"
git merge-base --is-ancestor 7a0d77c "$APPROVED_SHA"
git diff --check 0905df8 "$APPROVED_SHA"
git -c push.followTags=false push --dry-run --recurse-submodules=no --force-with-lease="$ref:" staging-only "$APPROVED_SHA:$ref"
```

After explicit approval only, use the verified staging-only remote alias and same single-ref command without --dry-run. Review pre-push hooks first and retain the empty lease. Never push main, tags, other branches or a replacement ref. Confirm remote SHA. Push authorization does not authorize deployment.
4. Obtain separate deployment approval. Follow [the runbook](RELEASE-RUNBOOK.md) for an encrypted staging backup and restore before deployment. Use the new approved SHA in place of d76cc92. Deploy only the reviewed runtime files. Keep audit fixtures, archives and credentials outside the artifact. Verify startup, deployed commit, new and used record counts and public exclusion of unsupported conditions. Seed synthetic approved dealers, hidden inventory, buyers, owner and restricted staff.
5. Run `python3 -B audit/release/staging.py "$STAGING_ORIGIN"` only against the verified dedicated HTTPS origin. Test live forms, recovery and OAuth, session cookies, consent and deletion, seller intake, search, saves, image uploads, inventory changes, dealership approval, lead routing and appointments across accounts. Check receipts and data cleanup. Verify all email destinations using the allowlisted inbox only, including opt-out, recovery, deletion, HTML and plain text, links, bounced mail and duplicate prevention. No external delivery without specific approval.
6. Test actual browser AI on a supported device and verify fallback without the model. Check accuracy, privacy and performance on representative data. Complete interactive Safari, accessibility, cookie behavior, security and policy review.
7. Regenerate isolated device copies using the separate review workspace staging/prepare-devices.py with the verified HTTPS staging origin. Never use the production defaults. Verify host allowlists and staging bundle IDs again. Use approved development provisioning for device testing only. Test both applications on iOS 17 and a current iPhone, including fresh launch, return from background, deep links, login, weak connectivity, notifications, inventory, saved cars, permission restrictions, photos and deletion. Review signing, entitlements and privacy disclosures. No Apple submission.
8. Stop on isolation failure, broken access, missing listings, failed delivery or lost writes. Restore the recorded prior staging artifact and configuration, keep delivery paused, reconcile writes and retest. Database restoration needs separate authorization if integrity is affected. Require recorded evidence for every open gate before reconsidering production.

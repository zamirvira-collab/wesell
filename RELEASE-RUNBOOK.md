# Release procedure

No production action has been authorized. Use separate staging and production identities. Do not copy production data to staging. Keep connection settings in protected service profiles and the approved secret manager. Never paste connection URLs, tokens or customer records into logs or tickets.

## Backup and rehearsal

1. Record the environment, UTC time, release and image IDs, configuration version references, schema version, migration plan, database owner, recovery targets and operator. Confirm the service profile and server identity out of band. Stop on any mismatch. Verify backup capacity and point-in-time recovery coverage.
2. For staging use a dedicated synthetic database. For production only after explicit approval, arrange a write pause and drain workers, record the recovery timestamp and take a provider snapshot. Confirm completion. Preserve encrypted role and grant metadata separately. Use compatible PostgreSQL clients and an empty restricted directory on encrypted storage. These examples use preconfigured staging profiles only.

```sh
set -eu
umask 077
backup_dir=$(mktemp -d ./wesell-backup.XXXXXXXX)
cd "$backup_dir"
PGSERVICE=wesell_stage_backup pg_dump --no-password --format=custom --file=release.dump
shasum -a 256 release.dump > SHA256SUMS
shasum -a 256 -c SHA256SUMS
pg_restore --list release.dump > contents.txt
PGSERVICE=wesell_empty_rehearsal pg_restore --no-password --exit-on-error --single-transaction --dbname='service=wesell_empty_rehearsal' release.dump
```

3. Rehearsal requires a distinct empty isolated database with matching extensions and roles. Compare schema, indexes, constraints, row counts, sequence positions and access grants. Check for orphaned saves and leads, verify agreement receipts and run read-only application checks. Record restore duration, checksums and snapshot reference. Retain encrypted backups under the approved retention schedule. Block deployment on any discrepancy.

## Deployment

Build the immutable application from d76cc92 after confirming its parent is 0905df8. Keep audit fixtures outside the runtime. No migration is added by this change. Review startup schema initialization against the actual source version before boot. Run one staged instance first, then smoke test and repeat authenticated workflows. Disable external deliveries except sandbox providers. Require all audit gates to pass and explicit owner approval for production. Promote the identical verified artifact in a small canary, keeping the previous image ready. Monitor errors, latency, database locks, inventory totals, authentication, lead creation and notification failures before increasing traffic.

## Rollback

Stop rollout on permission regressions, unexpected missing inventory, broken sign-in, lost or duplicate leads, data discrepancies or sustained error or latency increases. Pause affected writes and deliveries. Route traffic back to the recorded previous compatible image and configuration. Verify health, access, inventory and pending notifications before resuming. This application-only fix normally needs no database restore.

If data integrity is affected, preserve the incident state and seek explicit authorization for recovery. Restore the snapshot or point-in-time backup into a new isolated target. Reconcile later writes, deletions, consent records and queued deliveries without duplicate sends. Repeat integrity and permission checks. Switch the database reference only after approval, restart connection pools, verify and monitor. Keep the old database isolated for investigation and record recovery times and sign-off.

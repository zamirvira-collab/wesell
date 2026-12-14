# Cars staging support email test destination

On the Render `wesell-staging` service only, set `WESELL_CARS_SUPPORT_TEST_RECIPIENT` to an organization-controlled test inbox before exercising a support notification. Use an address monitored by the test owner; do not use a customer or dealership recipient.

The Cars staging service is recognized by its Render service ID or its exact `RENDER_EXTERNAL_URL`. On that service, an absent or invalid test recipient makes notification delivery fail closed and enter the durable retry queue. It never falls back to `dealerships@gowesell.com`. Non-staging service behavior remains fixed to the Cars support inbox and ignores the staging override.

Verify the configured destination in the Render dashboard without copying SMTP credentials into test output. A Render environment change may restart/redeploy the staging service, so coordinate that change under the staging deployment approval. Do not use the test recipient variable in production.

Local regression command, from this directory:

```sh
python -m unittest test_cars_workflows.Workflows.test_cars_support_email_success_and_deduplication test_cars_workflows.Workflows.test_cars_support_email_failure_retries_without_losing_request test_cars_workflows.Workflows.test_staging_support_email_requires_controlled_recipient test_cars_workflows.Workflows.test_staging_origin_without_service_id_also_fails_closed test_cars_workflows.Workflows.test_non_staging_service_keeps_fixed_support_recipient test_owner_portal_security -v
```

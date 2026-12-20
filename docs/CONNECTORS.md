# Optional connectors

External observations attach to a connected repository and are stored locally. Import commands preview a sample by default. Add `--apply` to store observations. Configure the matching metrics in `.aiagentpm/project.md` and sync the project to display them.

## CSV

```powershell
python -m aiagentpm import-csv REPO examples/metrics.csv examples/csv-mapping.json
python -m aiagentpm import-csv REPO examples/metrics.csv examples/csv-mapping.json --apply
```

The mapping has `fields` from event names to CSV headers and optional `defaults` and `namespace`. An explicit ID is useful for new values of the same observation. Without one, the connector hashes normalized observations. Repeated imports update matching records and skip unchanged rows. Invalid or conflicting rows stop an apply. [Example mapping](../examples/csv-mapping.json)

## Google Analytics 4

Enable the Analytics Data API and grant the credential access to the property. Set an `analytics.readonly` access token in `AIAGENTPM_GA4_TOKEN` or install `.[ga4]` and configure Google Application Default Credentials.

```powershell
python -m aiagentpm import-ga4 REPO 123456789 2026-11-01 2026-11-20 --metric sessions --metric keyEvents
python -m aiagentpm import-ga4 REPO 123456789 2026-11-01 2026-11-20 --dimension sessionSource --metric sessions --apply
```

The connector paginates daily `properties.runReport` observations. Add `--dimension` for source, landing page, or campaign splits. Split metrics receive IDs such as `sessions.by.sessionSource`. Daily distinct counts should only be summed if that is the intended definition. [Google Analytics Data API](https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport)

## Stripe

Set `AIAGENTPM_STRIPE_KEY` through the environment or a secret manager. Use a restricted key with reading permissions.

```powershell
python -m aiagentpm import-stripe REPO --resource charges --resource refunds --apply
```

The connector paginates successful payments, refunds, and subscription creation and cancellations. Omit `--resource` for all three resources. Set distinct `--namespace` values for multiple Stripe accounts. Amounts use currency-specific minor units such as `USD_minor`. Payment and refund totals are recorded separately. Billing details are excluded from normalized observations. [Stripe pagination](https://docs.stripe.com/api/pagination)

Provider errors surface in CLI output and connector diagnostics. A failed request leaves previous imports intact.

# Barks — provider usage and limits

**Barks** is Woof's provider-usage tab, alongside **Chat** and **Lookout**. It reads the model accounts configured on the connected Hermes host and displays the usage information their providers actually expose. Opening Barks checks a recent cached snapshot; a stale or missing snapshot requests a background provider refresh. **Refresh** explicitly requests another check. While Barks remains visible, it checks again approximately once per minute; polling stops when the tab or panel is hidden.

## What the charts mean

A donut shows the **provider-reported percentage remaining**, with the used portion shown separately. A percentage is rendered only when the data supplies a valid complementary used/remaining pair. Zero remaining is a known exhausted quota, not missing data. An unknown quota shows **Not available**, never a made-up 0% or 100%.

Window names follow the provider: a five-hour window remains **five hours**, a weekly window remains **weekly**. Barks does not divide rolling quotas into imaginary hourly allowances or extrapolate a daily/monthly budget from a subscription name. If a provider reports daily or monthly usage, those metrics are labelled with that exact period.

API usage is not necessarily a quota. Dollars spent, tokens observed or request counts can be shown as metrics without implying that an account-wide maximum or remaining balance is known. An ordinary API key often cannot read organization-wide billing; Barks marks that information unavailable rather than requesting administrative privileges.

## Accounts, scope and sources

- Shared credentials used by several profiles appear as one account card, with the associated profiles/models listed. Do not add their percentages together.
- Provider-reported usage represents the scope of that provider endpoint. Key-specific usage is not automatically the entire organization's spending.
- Local Hermes observations, when available, are labelled separately. They do not measure activity in another app or on another machine and are not proof of an account-wide limit.
- Every card includes its source and check time. Stale data is explicitly marked **Last known data—not a current balance**.
- A failed or unavailable provider check must not be shown as a fresh successful quota lookup. The UI confirms a completed refresh using a separate snapshot read, not only a refresh acknowledgement.

Barks reads provider usage endpoints. It does **not** send a model prompt, create an inference turn, purchase credits, change a plan, refresh OAuth tokens or change provider configuration.

## Privacy and bridge updates

Provider credentials remain on the Hermes host. The renderer receives sanitized usage summaries, not API keys, OAuth tokens or raw account identifiers. Usage endpoints use a fixed HTTPS destination allowlist with redirects disabled. The Barks bridge endpoints use the same pairing-token authentication and Host/Origin checks as the other Woof APIs.

Update both the desktop and its bridge for Barks. The server routes are `GET /api/barks` for a cached snapshot and `POST /api/barks-refresh` to request a deduplicated background refresh. The snapshot includes a revision, refreshing flag and per-account source timestamps. Once a refresh has been requested it also includes `next_refresh_at`, allowing the desktop to distinguish a throttled, cached check from newly completed provider data. Refreshes are coalesced with a 60-second minimum interval; provider workers have a bounded deadline. Opening Barks on an older bridge reports that the feature is unavailable; it does not disable Chat or Lookout.

## Supported data sources

- **ChatGPT/Codex:** the first-party Codex usage endpoint, with the same native duration/reset fields used by [OpenAI's Codex backend client](https://github.com/openai/codex/tree/main/codex-rs/backend-client). Depending on the account, the endpoint can return a weekly window without an hourly or five-hour window. The UI does not invent the missing windows. This is not the OpenAI Platform organization-billing API, and provider credits are not assumed to be USD.
- **OpenRouter:** the official [`GET /api/v1/key` usage/limits endpoint](https://openrouter.ai/docs/api_reference/limits). Displays available key-level day/week/month spending, BYOK spending separately, spending caps when both the cap and remaining amount are known, and native free-model request quotas when supplied. These are not an inferred account cash balance or a universal request quota for paid models.
- **Other/custom providers:** explicitly unavailable when there is no supported, correctly authenticated usage adapter. No admin usage integration or local token accounting is included in this version. Complex/aliased model configuration is reported unsupported rather than guessed.

## Development checks

- `python3 -B -m unittest test_barks -v`: provider parsing, cache/revision behavior, source scope, unavailable data and credential-safe requests.
- `node --test test-barks.cjs`: isolated Electron/IPC/authenticated fixtures, truthful charts, source labels, stale/error states, duplicate protection, navigation and narrow layouts.

Test-fixture numbers are not live account measurements. Real-provider acceptance checks should make read-only usage calls only and report unavailable fields honestly.

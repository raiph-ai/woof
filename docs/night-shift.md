# Night Shift

Night Shift prepares up to three source-linked drafts from the connected Hermes profile's bounded recent coaching context and your saved priorities. It is a first-release preparation workflow, not an autonomous computer-use engine. It does not browse, test code, inspect connected accounts, send messages, publish, or change production systems.

## Use

Open **Settings → Night Shift settings** or **Proactive → Night Shift drafts**. Enter priorities, the daily start time and an IANA timezone, maximum minutes, and requested output-token limit. **Save settings** verifies the exact values by reading them back from the bridge. Unsaved edits disable Run once.

- **Run once:** review and confirm one provider generation. Works with daily scheduling disabled.
- **Daily schedule:** disabled by default; explicitly opt in and save. The bridge must remain running on its host. Closing the desktop does not stop bridge work. Sleeping or shutting down the bridge host prevents execution.
- **Stop current run:** requests cancellation of the exact run and kills its worker process group. The UI distinguishes cancellation requested from completed. A provider may still bill an already-submitted request.
- **Reports:** persisted on the bridge and delivered through the existing notifications pipeline. A completed report means drafts were prepared, not that their contents or any external outcome were verified.

## Limits and safety

There is one active shift per companion database and one generation attempt per shift, without automatic retries. Code enforces the worker wall-time limit, bounded context/response sizes, zero tool schemas, and source identifier validation. Source identifiers establish which excerpts were supplied, not factual correctness. Normal provider charges apply; there is no guaranteed dollar ceiling. The output-token setting is a provider-dependent requested limit, not a universal spending cap. Codex subscriptions do not accept this limit: their request omits it and relies on one request, the wall-time limit, and bounded response sizes. Codex credentials are read without automatic refresh; expired credentials require normal Hermes sign-in recovery.

Settings and reports use separate SQLite tables in the existing companion database; Hermes history remains read-only. The latest 100 terminal reports are returned in the dialog. Turning off the daily schedule prevents future scheduled shifts, but does not cancel an active run; use Stop for that.

Scheduling checks the saved timezone's local date. After the chosen start time, a running bridge catches up once that day, including after downtime or a skipped daylight-saving clock time. Fall-back does not produce two shifts. Manual runs consume that day's scheduled opportunity. Failed/cancelled/interrupted shifts are not automatically retried. A new explicit manual run is allowed. A dead bridge's abandoned run is marked interrupted rather than replayed.

Night Shift uses the selected Hermes runtime to resolve provider credentials internally, then sends a direct tools-disabled generation request. It does not construct an agent, load task plugins, execute hooks, or bypass approvals. Unsupported provider transports fail rather than silently enabling an unrestricted agent. No credentials are returned in reports or API errors.

## API

Existing bearer authentication and origin/host protections apply.

- `GET /api/night-shift`: settings, current run, and terminal reports.
- `POST /api/night-shift-settings`: exact fields `enabled`, `start_time`, `timezone`, `priorities`, `max_minutes`, `max_output_tokens`.
- `POST /api/night-shift-run`: `{}`; returns the current/new run ID and status.
- `POST /api/night-shift-stop`: `{ "id": "night-…" }`; returns authoritative state.

Priorities are at most 4,000 characters. Maximum minutes is an integer 1–10; requested output tokens is an integer 256–8,000. Defaults: schedule disabled, 02:00 UTC, three minutes, 2,000 requested output tokens.

## Development

Run `python3 -B -m unittest test_backend test_bridge_service test_night_shift test_night_shift_codex -v` and `npm test`. Night Shift backend tests use disposable profiles, actual subprocesses and local provider fixtures. The Electron test uses an authenticated fixture rather than a live account. Fixture results are not live-provider verification. Do not enable real schedules during tests.

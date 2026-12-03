# Woof documentation

**Woof — your AI lookout.** A small white-and-grey desktop direwolf that keeps you aware of Hermes replies, task results, and useful next steps.

Current version: **0.7.0**, macOS Apple silicon, with Chat/Treats, Barks, Watch, Scent and Night Shift. This repository and its release downloads are public. GitHub Pages is not enabled; documentation is available here on GitHub.

## Start here
- [Install and connect](setup.md): desktop installation, bridge deployment, pairing, and secure transport.
- [Use Woof](usage.md): panels, notification sources, sounds, reminders, and preferences.
- [Desktop chat](desktop-chat.md): floating conversations, Hermes profile selection, pinning and draft recovery.
- [Barks](barks.md): provider-reported usage, quota windows, API metrics and data-source limits.
- [Watch and Scent](watch-scent.md): durable project responsibilities, scoped reviews, and project re-entry trails.
- [Night Shift](night-shift.md): opt-in, bounded background draft preparation and saved shift reports.
- [How it works](architecture.md): client/server flow, message import, cache, and persistence.
- [Troubleshooting](troubleshooting.md): connection, audio, delayed panels, Keychain, and scheduler problems.
- [Developer guide](development.md): source map, tests, packaging, and release checklist.
- [Security and privacy](security.md): access boundaries, data handling, and deployment risks.
- [Roadmap and release history](roadmap.md): current scope, known gaps, and priorities.
- [Detailed bridge API and deployment reference](../README-backend.md).

## Private downloads

The [v0.4.4 release](https://github.com/raiph-ai/woof/releases/tag/v0.4.4) holds the Apple-silicon DMG, ZIP-wrapped installer, source archive, and checksums. No repository invitation is required. The build is ad-hoc signed, not Apple-notarized.

## What Woof is not

Woof is not a Hermes fork, a cloud-hosted agent, or an autonomous suggestion executor. It is a desktop companion connected to a small authenticated bridge beside an existing Hermes installation. It does not install or reconfigure Hermes, start another messaging gateway, or start its scheduler. Explicit chat submissions launch the selected profile's Hermes CLI runtime.

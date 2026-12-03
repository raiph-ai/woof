# Woof

**Your AI lookout.** A desktop direwolf companion for Hermes Agent.

<img src="assets/mascot.png" width="160" alt="Woof's white-and-grey direwolf mascot">

Woof lives on your Mac while Hermes can run on another machine. It brings new replies and task results to your desktop, and offers contextual follow-ups you can choose to send back to Hermes. It is a companion, not a Hermes fork or an autonomous action engine.

**Current version: 0.7.0 · macOS Apple silicon · Open source**

## Start here

- [Documentation home](docs/index.md)
- [Latest release and installers](https://github.com/raiph-ai/woof/releases/latest)
- [Installation and pairing](docs/setup.md)
- [Woof Watch and Scent](docs/watch-scent.md)
- [Night Shift draft preparation](docs/night-shift.md)
- [Desktop chat and profile switching](docs/desktop-chat.md)
- [Barks usage and limits](docs/barks.md)
- [How it works](docs/architecture.md)
- [User guide](docs/usage.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Developer guide](docs/development.md)
- [Security and privacy](docs/security.md)
- [Roadmap and release history](docs/roadmap.md)
- [Detailed bridge/API reference](README-backend.md)

Woof is a public, open-source project. **GitHub Pages is not enabled.** Source, documentation, and release downloads are available in this repository. The current desktop installer supports Apple-silicon Macs; Windows, Linux, and Intel Mac installers are not shipped or verified.

## What it does

- Small draggable white/grey wolf with unread badge, tail-wag and round-mouth notification reaction.
- Floating **Chat** workspace with a profile-icon roster, named resumable **Treats**, editable profile photos, draft recovery and a saved always-on-top preference. **Lookout** retains all existing panels and tools.
- **Barks:** provider-reported usage and limit windows, honest remaining-quota charts, source timestamps and API usage metrics; unavailable limits are never invented.
- Four panels: **Notifications**, **To-do**, **Proactive**, and **Ideas for you**. Complete or reopen saved tasks directly from To-do; contextual coaching defaults to every two hours with a 15-minute-to-daily Settings slider.
- New user-visible final Hermes replies from the connected profile, durable task results, and configurable scheduled-event sources.
- First-launch inbox cutoff and durable deduplication; no bulk backfill of old assistant messages.
- **Wolf bark**, **Little howl**, or **None**, with preview. Bark uses the uploaded recording decoded to WAV, not the old synthesized tone.
- Woof Watch: durable project responsibilities and explicitly enabled, source-bound read-only reviews; completion is user-confirmed.
- Woof Scent: saved project decisions/next action and source changes since a deliberate resume checkpoint.
- Night Shift: opt-in bounded draft preparation; suggestions never execute external actions without confirmation.
- Real Hermes scheduling/request integration, without changing Hermes core or starting its scheduler.
- Configurable server URL, session-only pairing by default, and optional Keychain-backed persistence.
- Readable light/dark presentation, 85% default background opacity, card dismissal, acknowledge-all, panel reorder, and counters.
- Immediate first display of already-received notifications, followed by normal fresh polling; hidden panel renderer released after 30 seconds.

## Two-part setup

**Client Mac:** open `Woof-0.7.0-arm64.dmg` and drag Woof into Applications. The packaged client needs no Python, Node, or Hermes. Quit an older client before replacing it. This build is ad-hoc signed, **not Apple-notarized**.

**Hermes host:** obtain this source and run the bridge beside an existing Hermes installation:

```sh
python3 bridge_service.py install --profile your-profile
```

On macOS, this installs a per-user bridge service that starts at login and restarts after a crash. Enable **Launch Woof at login** separately in the desktop Settings. Keep the source folder in a stable location. For a foreground-only bridge or other server platforms, use `python3 -B backend.py --profile your-profile`; see [bridge service management](docs/bridge-service.md).

Python 3.9+ is required; no extra Python packages. Omit `--profile` for the default profile. The default bridge listener is `http://127.0.0.1:47831`. Pair using its URL and securely retrieved token. The bridge prints the token's path, not its value.

For a remote host, prefer an SSH tunnel or trusted HTTPS. Direct LAN HTTP is an explicit unencrypted exception, not a public deployment recommendation. Follow the [setup guide](docs/setup.md), not a copied machine-specific address.

## Develop

```sh
npm ci
npx playwright install chromium
npm test
python3 -B -m unittest test_backend -v
node test-ui.cjs
npm start
```

See the [developer guide](docs/development.md) for native tests, sound/source verification, packaging, signing, installer checks, and release steps. Portable GitHub Actions checks do not substitute for native Mac verification.

## Safety and current limits

Tokens authorize context access and agent requests. Protect them like passwords. The client loads bundled UI, keeps credentials out of restored renderer configuration, and has no plaintext credential-persistence fallback. The bridge authenticates reads/writes, checks Host/Origin, reads Hermes history without mutating it, and retains normal approval boundaries. No telemetry is introduced. Proactive coaching can use provider credits; recurring Watch and Night Shift reviews require explicit opt-in.

One paired bridge connection; chat can select its available Hermes profiles. Lookout tools still use the bridge's configured profile. Pairing grants access to those chat profiles; there are no multi-tenant roles. Native client verified on macOS arm64. Background detection uses polling, not instant push. Keychain can require interactive authorization. Developer ID signing, notarization, and wider desktop-platform validation remain future work. Electron is still the main size/RAM baseline.

## License and public-release gate

Code and original mascot artwork are MIT-licensed. The contributor has confirmed permission to redistribute the supplied bark recording. The howl is an original synthesized effect. This is an early-stage project: the Mac build is ad-hoc signed, not Apple-notarized. Feature ideas, bug reports, and contributions are welcome.

Contributions: [CONTRIBUTING.md](CONTRIBUTING.md). Private vulnerability reports: [SECURITY.md](SECURITY.md).

Inspired by Hark's panels/action buttons; not affiliated with Hark, Goldfish, or Nous Research.

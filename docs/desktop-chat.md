# Desktop chat, profiles and Treats

Woof opens a compact floating panel from its desktop mascot. **Chat** opens the profile roster: one icon for each Hermes profile available on the paired bridge host. **Lookout** retains all existing functionality: notifications, to-dos, proactive coaching, ideas, custom scheduled notifications, Watch & Scent, Night Shift and their settings.

The profile chosen in Chat does not change Lookout's configured profile. Lookout's connection label identifies the profile used by those tools.

## Profiles and conversations

1. Open **Chat** and click a profile icon.
2. Select an existing **Treat**, or choose **New Treat** and give it a topic, such as “Website launch” or “Q1 planning.”
3. Send with Enter; Shift + Enter inserts a new line. The desktop composer accepts up to 8,000 characters.
4. Return to the Treat list to reopen and continue an earlier conversation.

Each Treat retains its own Hermes session and transcript. Switching topics does not mix their conversational history, and switching profiles never copies another profile's transcript. Profiles still share their own normal profile-level memory and skills across Treats: a Treat is conversational organization, not a sandbox or a separate security identity.

The panel stays on top by default; **Pinned / Pin** changes and remembers that preference. × hides the panel; clicking the mascot reopens it. Hiding Woof does not cancel an already submitted agent turn. Clicking the Chat navigation button returns to the roster.

The agent uses the selected profile's provider, tools, memory and permissions. Sending is a real instruction and may use model credits. Woof does not launch another messaging gateway or take over a Slack conversation.

## Profile photos

Click the profile's image on its Treat-list screen to edit its photo. Choose **Initials**, the existing **Woof** image, one of six supplied wolf portraits (**Gold**, **Forest**, **Blue**, **Rose Flower**, **Lavender Bow**, **Ember**), or upload JPG, PNG or WebP up to 8 MB. Photos are center-cropped to a square and normalized to a small JPEG before sending. SVG and external image URLs are not accepted. Previewing a selection does not save it; **Save photo** applies it after independent bridge readback confirms the exact profile and image.

Profile photos live in the bridge's own database, not Hermes configuration. Other desktops paired to that bridge can retrieve the same profile photo. Treat photos as shared with those paired clients.

The six default portraits are cropped from the supplied artwork into padded 512px square PNGs, preserving the full characters and white backgrounds. `scripts/build_profile_avatars.py` regenerates them from the original three-by-two image sheet (Pillow required for asset preparation only). To add further approved presets, place image files under `web/avatars/` and add their relative filenames and labels to `web/profile-pictures.js`. Use JPEG, PNG or WebP and filenames containing letters, digits, `_` or `-`. Preset photos follow the same crop/normalization/save path as uploads. Rebuild the client and include those specific approved assets in the source archive allowlist when adding them. No placeholder portraits or third-party stock photos are bundled.

## Persistence and safe retries

Treat transcripts, their Hermes session IDs, names and profile photos are stored on the bridge host. Drafts and unconfirmed send receipt IDs are stored on this desktop, scoped by bridge server, profile **and Treat**. They survive profile/topic switches, restarts and the 30-second release of a hidden panel's renderer. These local drafts contain message text; avoid a shared OS account for confidential work. Forgetting the connection clears its local drafts and receipt IDs.

The desktop confirms sends, Treat creation/opening and photo changes with an independent exact-target readback. Retrying an uncertain send reuses its request ID rather than executing it twice. Changing profiles, Treats or connections invalidates late reads. Replies and titles render as text, not executable HTML.

Existing current conversations are migrated to Treats without replacing their session IDs. Older transcripts saved by versions that did not retain the corresponding Hermes session metadata may be viewable as archived transcripts rather than resumable conversations. Woof must not pretend to continue their original context by silently starting a new session.

## Bridge API

All routes reuse the existing bearer-token authentication and Host/Origin checks. Pair only trusted desktops: the token grants access to the profiles exposed by the bridge.

- `GET /api/chat-profiles`: profile IDs, labels and avatar metadata.
- `POST /api/chat-profile-save`: `{profile, avatar:{kind,value}}`; allowed kinds are `initials`, the built-in `wolf`, or bounded JPEG data.
- `POST /api/chat-treats`: read Treat summaries for `{profile}`.
- `POST /api/chat-treat-create`: `{profile,title,request_id}`; creates an idempotent named Treat.
- `POST /api/chat-treat-open`: `{profile,conversation_id}`; selects an existing profile-owned Treat.
- `POST /api/chat-state`: `{profile,conversation_id}`; reads that exact Treat. Omitting its ID supports legacy current-conversation clients.
- `POST /api/chat-send`: `{profile,conversation_id,message,request_id}`; queues an idempotent turn in that Treat.
- `POST /api/chat-reset`: legacy new-conversation operation, retained for compatibility.

## Current scope and tests

Woof shows a working state while Hermes runs, then the completed reply. Token streaming, tool approval UI, message attachments and voice are not included. Profile photo upload is avatar customization, not a photo attachment sent to the model. Execution follows the selected profile's existing runtime policies. The classic gateway path uses supported `--in <profile-home>` and canonical source `cli`, not the gateway-refused legacy `--no-restore-cwd`, `--run-budget` or custom source tags. A bridge-side CLI timeout may detach from a gateway-owned turn rather than cancel it; inspect Hermes for a still-running turn or pending approval before repeating an action.

Update both desktop and bridge for Treat support. Older bridges still support Lookout; Chat reports missing capabilities instead of fabricating a conversation.

`npm test` includes isolated real Electron/IPC/authenticated HTTP coverage. The real-backend roundtrip uses a disposable Python bridge and fake Hermes executable to verify profile/topic isolation and session resume without model calls. Backend tests: `python3 -B -m unittest test_desktop_chat -v`.

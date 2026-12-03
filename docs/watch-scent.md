# Woof Watch and Woof Scent

Watch and Scent share a durable project record on the connected bridge. They complement Night Shift; creating a project does not enable Night Shift or execute work in another application.

## Start with a project

Open Watch or Scent from Proactive or Settings. Create a named project, select the Hermes conversations belonging to it, and save. Keep employer/client/personal work in separate projects. Sources are explicit session selections in the connected profile, not inferred from similar names or keywords.

Save a short project summary, decisions, and the next action. These are your editable notes, not claims that Woof independently verified a decision. Removing a source invalidates generated Watch findings from the old scope. Source titles/excerpts remain private to the authenticated companion connection; do not put secrets in notes.

## Woof Scent: resume without rereading everything

Choose a project to see its saved summary, decisions, next action, and a bounded trail of recent user and final assistant messages from its linked conversations. Each excerpt carries a source identity. The first visit shows a recent snapshot; after **Mark resumed**, later views show changes after that checkpoint. Opening or refreshing the dialog does not advance it automatically.

The trail does not scan your screen, record keystrokes, monitor folders/apps, or include unlinked projects. It is not a complete transcript. Missing sources/read errors are unknown coverage, not evidence that nothing changed. Saved notes can become stale; edit them as decisions change.

## Woof Watch: keep a responsibility alive

Create a watch under a project. Name the desired outcome and a stop condition: a boundary that should cause a pause or require your decision, not a grant to take an external action. Choose a review interval and leave automatic reviews off until you want them.

- **Review now:** requests a bounded, tools-disabled model review of the selected project sources. Normal provider charges can apply.
- **Enable/resume:** explicitly permits recurring reviews. Saving/resuming schedules the next interval rather than immediately making a model call.
- **Pause:** prevents future automatic reviews. It does not undo existing findings or cancel work already submitted.
- **Complete:** your confirmation that the responsibility is finished. Model suggestions never mark a watch complete.
- **Reopen:** returns completed work to paused, not automatically enabled.
- **Archive project:** pauses its watches and excludes it from recurring reviews. Restore does not silently re-enable them.
- **Delete watch:** removes future tracking while keeping existing notification history.

Candidate findings can highlight changed blockers, missing handoffs, contradictory updates, and a proposed next action. They refer only to supplied source IDs. A source reference proves which excerpt was supplied, not that its content or the model's interpretation is true. Empty/unchanged checks do not manufacture a new alert; errors remain visible rather than masquerading as a clean check.

A suggested next step is not automatically executed. When using **Ask Hermes**, inspect the prepared request and confirm it; normal Hermes tool permissions and approvals still apply. This release does not autonomously contact clients, publish, change production, or independently verify outcomes in external systems.

## Persistence and operations

Projects, checkpoints, watch status, review state and findings live in the bridge's companion SQLite database. Hermes session history is read-only. The bridge must remain running for recurring reviews; a sleeping/offline bridge cannot check work. New recurring reviews are opt-in. Interrupted reviews are not replayed automatically after restart.

The desktop polls its project dialog only while visible. Your current form edits should not be replaced by background reads. Pairing, existing to-dos, notifications and Night Shift remain separate.

## Limits

Source catalog and excerpts are bounded for privacy and performance; selecting a conversation authorizes its visible user/final assistant content for that project. Review output is advisory, and source isolation is not a multi-tenant role/access system. No dollar budget is promised. This first release uses explicitly selected conversations, not calendar/email/account-wide surveillance or automatic foreground-app detection.

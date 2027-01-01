## [0.1.0]

- Added the `al.layers.dashboard` kind, read tools, optional workflow launches and a people-only decision view.
- Added the operator-gated agent `Stand-in` tick and session tools so other agents can resolve **Needs you**
  runs as the human stand-in: `queue`, `approve` (Approve & resume / Approve & ship), `answer`,
  `approve_stop`, `restart`, `evidence`/`settle`/`undo_settle`, `ask_standin`/`ask_standin_bulk`,
  `assign_preview`/`assign_start`/`assign_approve`, `assign_bulk_preview`/`assign_bulk_start`,
  `integrate_preview`/`integrate_start`/`integrate_approve`. Enabled separately by `agentReview: true`;
  people `review` remains unchanged and layer-wide controls remain people-only.
- The dashboard view loads on open and polls every 30 seconds, with tabs for Needs you, Running and Recent runs,
  buttons to approve & resume, approve & ship or answer a suggestion, and a Start work form when the operator
  has allowed workflows.
- Start again for failed or died runs behind the operator's `restart` allowlist; Settle with read-only evidence
  first; Give to an agent (preview plan, item approval, override); Resolve with an agent; Approve and ship a
  waiting integration; approve a proof-plan stop; and a run detail dialog with steps, outcome and review.
- Ask the stand-in about a run without a suggestion; person name fields start with `useMe()`'s name.
- Settling explains worktree and scratch cleanup, offers keep-scratch and requires an evidence lookup first.
- Stand-in requests check fresh layer availability and writability, reject any existing suggestion, report
  zero-queued requests honestly, and validate endpoint-specific POST answers.
- Layers tab with per-layer counts, stand-in mode/pause controls (review tick, revision-bound) and the Automatic
  assign switch; the layer projection includes stand-in loop and Automatic assign state.
- Bulk Give all to agents with per-run plans, a single preview nonce and revision-bound run list; ask the stand-in
  about all eligible runs of a layer.
- Undo settlement for stand-in settlements only (fresh snapshot check); Escape closes the run detail dialog; narrow
  layout styles.
- Run detail projects compact agents (dir, step, role, status, action, turns/tokens/cost) and review-round
  reviewer findings; the active step falls back to the summary's current action when steps_detail detail is empty.
- Review fixes: settlements require valid evidence bound to the run and kind checked server-side; bulk plans bind
  their plans and are re-previewed at start; bulk requests use a longer timeout and report uncertain execution;
  undo binds the settlement revision; new controls respect operator review; failed bulk previews retry or close.

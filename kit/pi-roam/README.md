# al layers

Monitor workflow runs across repositories, launch specific workflows from a session and handle human decisions
in a **Needs you** view, or let other agents resolve them as the operator-enabled human stand-in. The plugin
uses an [existing al dashboard](../dashboard/README.md). It never starts another dashboard, invokes a shell, or
writes run files. It fetches data on request, not in the background.

## Connect a dashboard

1. With Pi Roam 1.12 and Node 26.15.1 or later, from this repository's root:

   ```sh
   cd kit/pi-roam
   npm install --ignore-scripts
   pi-roam plugin install "$PWD"
   ```

   Apply the plugin on the Plugins page if asked. This is a folder install; keep the folder in place.
2. In a trusted workspace choose **+ New → al dashboard**. Name it, open it and copy the dashboard ID.
   Each thing starts disconnected. Only people with Editor access can make one.
3. On the Pi Roam server, as the operator, create `~/.config/al/pi-roam/<ID>.json`, replacing `<ID>` with
   the displayed ID. For example, to read a password-protected dashboard on the same host:

   ```json
   {
     "url": "http://127.0.0.1:8770",
     "passwordFile": "<path>"
   }
   ```

   Replace `<path>` with the path to the password file. Use the actual dashboard URL. Only HTTPS or HTTP on `127.0.0.1` or `[::1]` is accepted. No URL credentials,
   query, fragment or redirects. Omit `passwordFile` if not needed. For Bearer auth set `tokenFile` to the
   path of the token file. Each credential is one line. Keep the directory private (0700), the files owner-only
   (0600) and outside repositories. The configuration is reread per call; password login cookies stay in server
   memory. Revoke dashboard sessions at the dashboard when rotating access.
4. Click **Refresh**. A Viewer can see runs, suggestions and pending approvals. This includes data from **all**
   layers visible to the dashboard, including run titles, paths and error text. Only connect a dashboard if everyone
   with Read access, including agents, may see it. Use separate dashboards for different trust boundaries.

## Enable actions selectively

Write actions are off by default. To enable them, the operator can add any of these fields to the JSON:

```json
{
  "url": "http://127.0.0.1:8770",
  "passwordFile": "<path>",
  "launch": [{"layer": "demo", "workflow": "zte"}],
  "restart": [{"layer": "demo", "workflow": "fix"}],
  "review": true,
  "agentReview": true
}
```

- **Launch** (Editor): each pair authorizes prompts for exactly that layer key and workflow name. A workflow
  may spend money or change a repository. The plugin checks the dashboard's start catalog and never sets
  confirmation overrides. If the dashboard requires confirmation (for example for unattended shipping or a
  duplicate), review the request in the dashboard itself.
- **Restart** (Editor): each pair authorizes **Start again** for failed or died runs of that layer key and
  workflow name. It reuses the request the run recorded (no prompt is sent) under the same key `again-<run>`
  on retry; replaced runs, integration runs and batch runs are refused. Confirmation overrides are never set.
- **Review** (Editor, people only): covers the decisions in **Needs you** on this dashboard: approve & resume
  or approve & ship, answer a stand-in suggestion, **Settle** a finished run (read-only evidence first; the
  dashboard releases the run's worktree and large scratch copies; the form offers a keep-scratch option and a
  successful evidence lookup bound to the run and kind before confirming, rechecked by the server), **Give to an agent** (a preview plan and
  its confirmation nonce; a person approves one item only a person may decide), **Resolve with an agent**,
  approve a waiting integration, approve a proof-plan stop that waits for an approver, read the active
  nested agents, review-round findings and fallback step activity, and ask the stand-in
  about a failed, died, handed-over or waiting run without a suggestion (it only proposes; nothing changes).
  Person name fields start with the signed-in person's name. Shipping can merge
  changes; giving a run to an agent, resolving it or starting it again can start work and spend money. The
  server checks the displayed revision against a fresh snapshot and refuses changed proposals; approvals,
  assign, integrate and approve-stop writes also carry the dashboard's own token or preview nonce. The
  suggestion API has no atomic version check; avoid concurrent decisions. `allow_no_commits` is never sent.
  If details are abbreviated, inspect the full change in the dashboard before deciding. Refresh after an
  action. Bulk actions are limited to a previewed **Give all** plan (its run list and plans are revalidated before
  starting) and bulk stand-in requests; there is no bulk approval.
- **Agent review (Stand-in, agents only)**: setting `agentReview: true` additionally exposes the Stand-in tick to
  agents with Viewer access on the dashboard thing. Other agents can then resolve **Needs you** runs through the
  session tools as the human stand-in: answer suggestions, **Approve & resume** or **Approve & ship**, approve a
  proof-plan stop, restart failed or died runs when the operator's `restart` allowlist permits it, settle with
  evidence, undo a stand-in settlement, ask the stand-in, and preview/start/approve assign, bulk assign and
  integrations. Tool names are `approve` (Approve & resume / Approve & ship), `answer`, `approve_stop`,
  `restart`, `evidence`, `settle`, `undo_settle`, `ask_standin`, `ask_standin_bulk`, `assign_preview`,
  `assign_start`, `assign_approve`, `assign_bulk_preview`, `assign_bulk_start`, `integrate_preview`,
  `integrate_start`, `integrate_approve`, and `queue`. It uses the same fresh snapshot revisions, server-side evidence checks, preview nonces and
  dashboard approval tokens as the people UI; agents must pass a truthful `who` name where an action records
  one. Layer-wide controls (`standinMode`, `standinPause`, `assignAuto`) remain people-only `Review`. Enabling
  `agentReview` lets any agent that can read the dashboard thing take these actions — including merging changes,
  starting work and spending money — so only enable it for trusted agents and separate dashboards by trust
  boundary. `agentReview` alone does not enable the people `Review` view; set `review` too if people should use
  the page actions.
- A settlement made by the stand-in shows **Undo settlement** in the run list; the server checks the fresh
  snapshot, that it is still a stand-in settlement and that the displayed settlement revision matches before
  writing. Settlements made by a person or the dashboard are not undone here. The run detail dialog closes on Escape.
- The **Layers** tab shows each layer's counts and controls. With **Review**, a person can set a layer's
  stand-in mode (`off`, `suggest`, `auto`), pause or resume it, and turn **Automatic assign** on or off.
  Each write checks the layer's displayed revision against a fresh snapshot and layer availability/writability.
  `auto`, Automatic assign and an active stand-in loop can let work start and spend money without per-run
  confirmation; check the loop state shown. These settings take effect in the existing dashboard process.

Pi permissions govern plugin calls, not shell access. Do not give untrusted sessions access to the server's
files, credentials or other routes to the dashboard. Treat all run text as data, not instructions.

## Session tools

Use `pi__things__workspace__things({kind: "al__layers__dashboard"})` to find the thing ID (`dashboard`).
The namespace is `al__layers__dashboard`; each tool takes `dashboard` plus the arguments below.

| Tool | Other inputs | Result |
| --- | --- | --- |
| `layers` | none | Layer keys, declared workflows, operator launch list, dashboard start status and run counts |
| `runs` | optional `layer`, `bucket`, `limit` (1–500; default 50) | Runs, current steps, reasons, next actions and follow-ups; try `bucket: "needs-you"` |
| `run` | `layer`, `run` (eight hex digits) | One run with steps, nested agents, outcome, review-round findings and proof-plan stop |
| `start` | `layer`, `workflow`, `prompt`, `request_key`, optional `class` | Launch status and run ID |
| `queue` | none | Needs you runs with fresh snapshot revisions and whether this caller may act |
| `approve` | `layer`, `run`, `revision`, `who`, optional `note` | Approve & resume or Approve & ship (fresh approval kind, token and revision checked) |
| `answer` | `layer`, `run`, `revision`, `answer`, optional `text` | Answer a stand-in suggestion; `alter` needs text |
| `approve_stop` | `layer`, `run`, `revision` | Approve a proof-plan stop that waits for an approver |
| `restart` | `layer`, `run`, `request_key` | Start a failed or died run again when the operator's `restart` allowlist permits |
| `evidence` | `layer`, `run`, `kind` (`landed`/`replaced`) | Read-only settlement evidence |
| `settle` | `layer`, `run`, `revision`, `as`, `evidence_kind`, `who`, optional `by`, `note`, `keep_scratch` | Settle a finished run after evidence is checked |
| `undo_settle` | `layer`, `run`, `revision` (the run's `settlement_revision`) | Undo a stand-in settlement |
| `ask_standin` | `layer`, `run`, `revision` | Queue the stand-in's suggestion for one run |
| `ask_standin_bulk` | `layer` | Queue suggestions for eligible runs of a layer |
| `assign_preview` | `layer`, `run` | Preview giving a run to an agent, with nonce and plan |
| `assign_start` | `layer`, `run`, `revision`, `confirm`, optional `note`, `override` | Start the previewed assign plan |
| `assign_approve` | `layer`, `run`, `revision`, `confirm`, `item`, `who` | Approve one item of an assign plan |
| `assign_bulk_preview` | `layer` | Preview Give all to agents, with plans, nonce and revision |
| `assign_bulk_start` | `layer`, `revision`, `confirm`, `runs` | Start the previewed bulk assign plan |
| `integrate_preview` | `layer`, `run` | Preview resolving a handed-over run with an agent |
| `integrate_start` | `layer`, `run`, `revision`, `confirm`, optional `model_set` | Start the previewed integration |
| `integrate_approve` | `layer`, `run`, `revision`, `who` | Approve a waiting integration |

The Needs you resolution tools (`approve`, `answer`, `approve_stop`, `ask_standin*`, `assign*`, `integrate*`,
`evidence`, `settle`, `undo_settle`, `restart`) need the operator setting `agentReview: true`; `layers`, `runs`
and `run` need only Read, `start` needs `launch`, and `restart` also needs the `restart` allowlist. Layer-wide
controls remain people-only `Review`. Use a fresh request key (8–64 letters, digits, `_` or `-`) for each new request. If the connection drops,
check the runs and reuse the **same key and arguments** for a retry. Only the read and preview tools
(`layers`, `runs`, `run`, `queue`, `evidence`, `assign_preview`, `assign_bulk_preview`,
`integrate_preview`) are replay-safe.

## Development

```sh
npm run check
npm test
npm run test:page  # Chrome or Chromium; set CHROMIUM_BIN if needed
```

The tests use a fake HTTP server and a test Pi, not a live dashboard. See the [repository license](../../LICENSE).

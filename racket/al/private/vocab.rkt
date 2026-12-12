#lang racket/base

;; The agentic-layer vocabulary, declared with the meta-DSL (meta.rkt).
;; Adding a PITER alternative = adding one define-kind here. The compiler, the JSON Schema
;; and the LLM reference pick it up automatically. Runtime support lives in kit/runtime.

(require racket/list "meta.rkt")
(provide kit-command-templates kit-hop-templates artefact-types singleton-families semantic-rules
         delivery-placeholders promotion-placeholders toolchain-features)

;; ---------------------------------------------------------------------------------------
;; Singletons
;; ---------------------------------------------------------------------------------------

(define-family layer #:key "layer" #:letter "" #:default sibling
  "Where the generated agentic layer lives. Only `in-repo` puts it inside the application repository; the others keep it out of the application tree.")
(define-kind layer sibling
  "A directory next to the application checkout (default: <app>.al)."
  [dir string "" "Layer directory; empty = `<codebase root>.al` beside the app."]
  [git boolean #t "Initialise the layer as its own git repository."])
(define-kind layer central
  "A directory under a central layers home, e.g. ~/agentic-layers/<name>."
  [home string "~/agentic-layers" "Parent directory of all layers."]
  [git boolean #t "Initialise the layer as its own git repository."])
(define-kind layer separate-repo
  "The layer is its own remote repository; the app is referenced by URL only."
  [remote string #:required "Git remote URL of the layer repository."]
  [dir string "" "Local checkout directory; empty = `<name>.al`."])
(define-kind layer in-repo
  "The layer is a directory INSIDE the application repository, committed with the code. agentic.rkt lives in that directory and (codebase #:root …) is the way back up to the repository root (\"..\" for a top-level directory). Run state (worktrees, run logs, artefacts, plans, the task list) stays in git-ignored directories of the layer, and every ADW that does not change the layer itself treats the layer directory as a protected path."
  [dir string "agentic" "Layer directory relative to the repository root (no `..`, no leading `/`)."])

(define-family agent #:key "agents" #:letter "" #:default claude-code
  "The coding agent a step runs on. ADWs name one; the runtime shells out to it headlessly. An agent offers named model tiers: `base` and `heavy` always exist (see #:model-base / #:model-heavy), and #:models adds any others. Commands, hops and run steps pick a tier with #:model-set.")
(define-kind agent claude-code
  "Claude Code in programmable mode (`claude -p`), stream-json output."
  [models (list-of (record model-tier)) ()
   "Named model tiers, e.g. ((fast \"claude-haiku-5-5\") (heavy \"claude-fable-5-2\" #:effort high)). `base` and `heavy` may be given here instead of with #:model-base / #:model-heavy, but not both ways."]
  [model-base (shorthand models base) "claude-opus-5-5" "Model of the `base` tier (routine steps: classify, commit, branch name, document)."]
  [model-heavy (shorthand models heavy) "claude-opus-5-5" "Model of the `heavy` tier (planning, building, review)."]
  [permission-mode (enum acceptEdits bypassPermissions plan default) acceptEdits
   "Headless permission mode. bypassPermissions only inside a podman environment."]
  [safe-mode boolean #t "Run with --safe-mode so user CLAUDE.md, hooks, plugins and skills are not loaded."]
  [allowed-tools (list-of string) ("Read" "Glob" "Grep" "Edit" "Write" "Bash")
   "Tools the headless agent may use without asking (passed as --allowedTools). Narrow it for read-only workflows."]
  [max-turns integer 600 "Turn cap per step (about two and a half hours of work at a usual pace)."]
  [timeout integer 9000 "Wall-clock seconds per step."]
  [bash-timeout-min integer #:none "Longest one Bash tool call of a step may run, in minutes (1–240); passed to Claude Code as BASH_MAX_TIMEOUT_MS. none = a value already in the environment, else the built-in default: 45 for build, test and check steps, 20 for every other step."]
  [bash-default-timeout-min integer #:none "Time limit of a Bash tool call that names none, in minutes (1–240); passed as BASH_DEFAULT_TIMEOUT_MS and never longer than the maximum. none = a value already in the environment, else 10 for build, test and check steps and Claude Code's own 2 minutes for every other step."])
(define-kind agent codex
  "OpenAI Codex CLI (`codex exec`). It reports no cost, so spending limits count its calls as $0."
  [models (list-of (record model-tier)) () "Named model tiers (see claude-code)."]
  [model-base (shorthand models base) "gpt-5.4-mini" "Model of the `base` tier."]
  [model-heavy (shorthand models heavy) "gpt-5.4" "Model of the `heavy` tier."]
  [sandbox (enum read-only workspace-write danger-full-access) workspace-write "Codex sandbox mode."]
  [timeout integer 9000 "Wall-clock seconds per step."])
(define-kind agent custom
  "Any CLI agent. The command receives the rendered prompt on stdin. It reports no cost, so spending limits count its calls as $0."
  [command string #:required "Shell command; {model} and {cwd} are substituted."]
  [models (list-of (record model-tier)) () "Named model tiers (see claude-code); #:effort is not available."]
  [model-base (shorthand models base) "" "Model of the `base` tier."]
  [model-heavy (shorthand models heavy) "" "Model of the `heavy` tier."]
  [timeout integer 9000 "Wall-clock seconds per step."])
(define-kind agent mock
  "Deterministic stand-in used by tests and dry runs: no LLM, replays scripted responses. It accepts every tier name."
  [script-dir string "mock" "Directory (in the layer) holding <step>.json scripted responses and optional <step>.patch files."]
  [timeout integer 60 "Wall-clock seconds per step."])

(define-family budget #:key "budget" #:letter "" #:default #f
  "Spending limits for agent work, in US dollars, counted from the cost each agent call reports (Claude Code reports it; codex and custom agents do not and count as $0). Omitted: no limits. A run that crosses a limit is stopped after the agent call that crossed it, never in the middle of one, and handed to a person like any other stopped run.")
(define-kind budget limits
  "Limits on what agent calls may cost. Each is optional; an omitted one is no limit."
  [run-usd decimal #:none "Most one run may spend (the sum of its agent calls). A per-run `--max-cost USD` (or AL_MAX_COST) replaces it for that run."]
  [step-usd decimal #:none "Most one agent call may spend. With Claude Code the call is also capped natively (--max-budget-usd), so it stops early."]
  [day-usd decimal #:none "Most this layer may spend per local calendar day, over all its runs. Once reached, no run and no agent step starts until the next day."]
  [limit-stop-percent integer 0 "Subscription usage threshold, 1-100: once the agent CLI reports that this share of a usage window (Claude Code: the 5-hour or the weekly window) is used, no new agent step starts. 0 = off. Only applies when the CLI reports a share (a subscription login, not an API key)."]
  [on-limit (enum stop wait) stop "What happens at the threshold: `stop` = the run is handed to a person, with the window and its reset time as the reason; `wait` = the run waits until the window resets and then continues, unless that is further away than #:limit-wait-minutes (then it is handed over)."]
  [limit-wait-minutes integer 300 "Longest wait for a reset with #:on-limit wait, in minutes (at least 1)."])

(define-family stand-in #:key "standIn" #:letter "" #:default #f
  "A stand-in for the person a run waits for: a strong model reads what the person would read and decides, inside the scope declared here. Omitted: off, and a person may still switch it on for this machine with `al decider` or the dashboard, where it may then only resume a stopped run. It never overrides a rejected review, never lands work with a protected-path change or a failing required check, never approves its own work, never edits code and never acts on a run a person touched since it stopped; `land` and `promote` only ask the gate again.")
(define-kind stand-in off
  "Declared, and off until a person switches it on on this machine."
  [model-set tier heavy "Model tier of the stand-in's calls: a tier declared on the agent of every ADW."]
  [may (list-of (enum resume restart answer integrate settle land promote retry-job)) (resume) "Decision kinds it may take alone (kind auto). Every other kind it may only suggest."]
  [never (list-of (enum resume restart answer integrate settle land promote retry-job)) () "Decision kinds it neither takes nor suggests: those items go to a person as they are."]
  [max-actions-per-run integer 3 "Most actions it takes on one run (and the runs that replace it), 1–20; after that the run goes to a person with the history."]
  [max-per-hour integer 12 "Most actions it takes in this layer per hour, 1–1000."]
  [escalate-to (list-of (enum dashboard notify)) (dashboard) "Where an item goes when it hands it to a person: `dashboard` = the Needs you list; `notify` = also a message through the notifiers that list needs-human."]
  [systemd boolean #f "Also generate a systemd user unit (systemd/al-<name>-stand-in.service) that keeps its loop running without the page."])
(define-kind stand-in suggest
  "It proposes; a person answers on the dashboard, with `al answer`, by mail or by webhook."
  [model-set tier heavy "Model tier of the stand-in's calls: a tier declared on the agent of every ADW."]
  [may (list-of (enum resume restart answer integrate settle land promote retry-job)) (resume) "Decision kinds it may take alone (kind auto). Every other kind it may only suggest."]
  [never (list-of (enum resume restart answer integrate settle land promote retry-job)) () "Decision kinds it neither takes nor suggests: those items go to a person as they are."]
  [max-actions-per-run integer 3 "Most actions it takes on one run (and the runs that replace it), 1–20; after that the run goes to a person with the history."]
  [max-per-hour integer 12 "Most actions it takes in this layer per hour, 1–1000."]
  [escalate-to (list-of (enum dashboard notify)) (dashboard) "Where an item goes when it hands it to a person: `dashboard` = the Needs you list; `notify` = also a message through the notifiers that list needs-human."]
  [systemd boolean #f "Also generate a systemd user unit (systemd/al-<name>-stand-in.service) that keeps its loop running without the page."])
(define-kind stand-in auto
  "It takes the decisions listed in #:may by itself and proposes the others."
  [model-set tier heavy "Model tier of the stand-in's calls: a tier declared on the agent of every ADW."]
  [may (list-of (enum resume restart answer integrate settle land promote retry-job)) (resume) "Decision kinds it may take alone (kind auto). Every other kind it may only suggest."]
  [never (list-of (enum resume restart answer integrate settle land promote retry-job)) () "Decision kinds it neither takes nor suggests: those items go to a person as they are."]
  [max-actions-per-run integer 3 "Most actions it takes on one run (and the runs that replace it), 1–20; after that the run goes to a person with the history."]
  [max-per-hour integer 12 "Most actions it takes in this layer per hour, 1–1000."]
  [escalate-to (list-of (enum dashboard notify)) (dashboard) "Where an item goes when it hands it to a person: `dashboard` = the Needs you list; `notify` = also a message through the notifiers that list needs-human."]
  [systemd boolean #f "Also generate a systemd user unit (systemd/al-<name>-stand-in.service) that keeps its loop running without the page."])

(define-family forge #:key "forge" #:letter "" #:default none
  "The code forge used for issues, PRs and CI integration.")
(define-kind forge none
  "No forge: branches stay local, review results are written to the layer."
  [remote string "" "Optional git remote to push to."]
  [visibility (enum public private) public "public: the privacy gate (privacy-scan: gitleaks and the private denylist) runs before every push and every pull request, issue or comment al writes, and a finding or a scanner that cannot run refuses it; private: the layer declares that this forge and its remote are private, and the gate is skipped and recorded as skipped."]
  [push-identities (list-of string) ("^[0-9]+\\+[A-Za-z0-9-]+@users\\.noreply\\.github\\.com$" "^adw@localhost$" "^noreply@github\\.com$")
   "Regular expressions (Python `re`, full match) of the author and committer emails a push may add; the identity guard refuses a push that adds a commit whose email matches none of them, and `al check` reports an entry that does not compile. Default: GitHub's noreply addresses, al's own adw@localhost and noreply@github.com."])
(define-kind forge github
  "GitHub via the `gh` CLI."
  [repo string #:required "owner/name."]
  [host string "github.com" "GitHub host (Enterprise supported)."]
  [token-env string "GITHUB_TOKEN" "Environment variable holding the token (falls back to gh auth)."]
  [bot-marker string "[ADW-BOT]" "Prefix on every comment the layer posts, so triggers ignore their own comments."]
  [pull-requests boolean #t "#t: runs and promotions bring changes in through pull requests on the forge; #f: they merge locally as without a forge (PR.md, approval.md, al decide) and then push the branch they moved to the forge, whose CI runs on it."]
  [visibility (enum public private) public "public: the privacy gate (privacy-scan: gitleaks and the private denylist) runs before every push and every pull request, issue or comment al writes, and a finding or a scanner that cannot run refuses it; private: the layer declares that this forge and its remote are private, and the gate is skipped and recorded as skipped."]
  [push-identities (list-of string) ("^[0-9]+\\+[A-Za-z0-9-]+@users\\.noreply\\.github\\.com$" "^adw@localhost$" "^noreply@github\\.com$")
   "Regular expressions (Python `re`, full match) of the author and committer emails a push may add; the identity guard refuses a push that adds a commit whose email matches none of them, and `al check` reports an entry that does not compile. Default: GitHub's noreply addresses, al's own adw@localhost and noreply@github.com."])
(define-kind forge forgejo
  "Forgejo / Gitea via the REST API (v1)."
  [host string #:required "Base URL, e.g. https://forgejo.example.org."]
  [repo string #:required "owner/name."]
  [token-env string "FORGEJO_TOKEN" "Environment variable holding the API token."]
  [bot-marker string "[ADW-BOT]" "Prefix on every comment the layer posts."]
  [pull-requests boolean #t "#t: runs and promotions bring changes in through pull requests on the forge; #f: they merge locally as without a forge (PR.md, approval.md, al decide) and then push the branch they moved to the forge, whose CI runs on it."]
  [visibility (enum public private) public "public: the privacy gate (privacy-scan: gitleaks and the private denylist) runs before every push and every pull request, issue or comment al writes, and a finding or a scanner that cannot run refuses it; private: the layer declares that this forge and its remote are private, and the gate is skipped and recorded as skipped."]
  [push-identities (list-of string) ("^[0-9]+\\+[A-Za-z0-9-]+@users\\.noreply\\.github\\.com$" "^adw@localhost$" "^noreply@github\\.com$")
   "Regular expressions (Python `re`, full match) of the author and committer emails a push may add; the identity guard refuses a push that adds a commit whose email matches none of them, and `al check` reports an entry that does not compile. Default: GitHub's noreply addresses, al's own adw@localhost and noreply@github.com."])
(define-kind forge gitlab #:status planned
  "GitLab via `glab`."
  [repo string #:required "group/name."]
  [host string "gitlab.com" "GitLab host."]
  [token-env string "GITLAB_TOKEN" "Environment variable holding the token."])

(define-family storage #:key "storage" #:letter "" #:default local
  "Where test/review artefacts (logs, reports, screenshots, video) are kept. Local first.")
(define-kind storage local
  "Artefacts stay on disk inside the layer."
  [dir string "artefacts" "Directory relative to the layer."])
(define-kind storage s3
  "Any S3-compatible bucket (AWS S3, MinIO, Cloudflare R2, Garage). A local copy is always kept too."
  [bucket string #:required "Bucket name."]
  [prefix string "adw" "Key prefix."]
  [endpoint string "" "Endpoint URL for non-AWS stores; empty = AWS."]
  [region string "us-east-1" "Region."]
  [public-base-url string "" "If set, artefact links in reviews use this base URL."]
  [access-key-env string "AWS_ACCESS_KEY_ID" "Environment variable with the access key."]
  [secret-key-env string "AWS_SECRET_ACCESS_KEY" "Environment variable with the secret key."]
  [local-dir string "artefacts" "Local mirror directory relative to the layer."])

(define-family concurrency #:key "concurrency" #:letter "" #:default slots
  "How far the layer scales out. Every run has its own worktree; these limits are shared by all triggers and manual runs.")
(define-kind concurrency slots
  "File-lock slot pools under agents/.slots: a run, an agent call and a check each hold one slot of their pool."
  [max-runs integer 4 "ADW runs in flight at once (each in its own worktree)."]
  [max-agents integer 2 "Agent (LLM) calls in flight at once across all runs."]
  [max-checks integer 2 "Codebase check commands in flight at once across all runs (they are the CPU-heavy part)."]
  [wait-seconds integer 3600 "How long a run waits for a free slot before failing."])

(define-family placement #:key "placement" #:letter "" #:default #f
  "Where runs of this layer may execute. Omitted: every run executes on the machine that holds the layer, as before. Hosts are `home` (a reserved id: the machine that holds the layer) or the ids of declared (host …) clauses. The address of a host is never written in the layer file: it comes from the variable AL_HOST_<ID> (the id in capitals, `-` as `_`) in the environment, in `local.env` in the layer directory or in `$XDG_CONFIG_HOME/al/<layer name>.env`. A run on another host works in its own clone of the git source and can only push its own branch; the home machine fetches that branch and runs the workflow's (ship) step itself, through the unchanged gate.")
(define-kind placement auto
  "A scheduler on the home machine asks every listed host for its load, picks one by #:prefer and starts the run there. `al hosts LAYER status` shows what it sees; `al run LAYER /NAME … --on HOST` picks the host by hand."
  [hosts (list-of symbol) #:required "Hosts runs may execute on, in declared order: `home` and/or ids of declared (host …) clauses."]
  [prefer (enum least-loaded first) least-loaded "`least-loaded`: the host with the lowest share of its runs in use (ties: the lower load average, then a host that already has the sandbox image, then the declared order); `first`: the first listed host with a free run."]
  [max-runs-per-host integer 0 "Runs in flight at once on each host, 1–64; replaces (concurrency #:max-runs) on every host including `home`. 0 = (concurrency #:max-runs) applies on each host."]
  [reserve (pairs host-reserve) #:none "Keep one host for some work classes, e.g. ((host build-2) (classes (chore bug))): that host only takes runs whose class is fixed at start to one of them."]
  [source-env string "AL_GIT_SOURCE" "NAME of the variable holding the git source: the URL runs clone the base commit from and push their own branch to (the forge's clone URL, or the home repository over ssh). Every machine holds its own value, the URL as seen from there. Never the URL itself."]
  [layer-source-env string "AL_LAYER_SOURCE" "NAME of the variable holding the git source of a layer that is not in the application repository. Never the URL itself."]
  [lost-after integer 120 "Seconds without an answer from a host after which its run is marked `lost`, 30–3600; `al run LAYER --restart RUN` starts it again on another host."])

(define-family voice #:key "voice" #:letter "" #:default #f
  "Local speech stack used by the voice prompt input and trigger, and for spoken summaries.")
(define-kind voice kokoro
  "Kokoro TTS (ONNX, local, English) + faster-whisper speech recognition, both as uv scripts."
  [tts-voice string "af_heart" "Kokoro voice id."]
  [tts-lang string "en-us" "Kokoro language code."]
  [tts-speed integer 100 "Speech speed in percent."]
  [stt-model string "base.en" "faster-whisper model size."]
  [stt-device (enum auto cpu cuda) auto "Inference device for recognition."]
  [record-seconds integer 8 "Push-to-talk recording length when no silence detection is available."]
  [speak-summaries boolean #t "Speak the run summary when an ADW finishes."]
  [dashboard-helper boolean #t "Show the voice helper panel on the dashboard: talk about this layer's runs; it proposes work, and a person starts it with a click on Approve."]
  [listen-mode (enum hold always) hold "The panel's listening mode until a person switches it (remembered per browser): `hold` to talk, or `always` listen with voice-activity detection."]
  [helper-agent string "" "Agent id the helper thinks with; empty = the first declared agent. It must be claude-code or mock, which run with no tools."]
  [helper-model-set string "base" "Model tier of the helper's agent."]
  [interrupt boolean #t "In always-listen mode, speaking over the helper stops its playback."]
  [max-utterance-seconds integer 30 "Longest utterance that is recognised, 5–120 seconds."])

(define-family dashboard #:key "dashboard" #:letter "" #:default local
  "A live, read-only work dashboard for this layer (runs in flight, each run's workflow graph, timeline, costs, transcripts, check logs), generated by `al gen` as adws/dashboard.py. Declared by default: observability does not have to be asked for.")
(define-kind dashboard local
  "A local process: `uv run adws/dashboard.py` serves the page (standard library only, no CDN) and watches this layer plus the #:also layers."
  [port integer 8765 "TCP port of the page."]
  [bind string "127.0.0.1" "Listen address. Anything other than a loopback address needs #:token-env."]
  [also (list-of string) () "Other layer directories (relative to this layer, e.g. \"../other.al\") watched on the same page."]
  [poll-ms integer 750 "How often the run files are polled, in milliseconds (at least 100)."]
  [systemd boolean #f "Also generate a systemd user unit (systemd/al-<name>-dashboard.service) that keeps it running."]
  [token-env string "" "Environment variable holding an access token every request must carry; required for a non-loopback #:bind."])
(define-kind dashboard podman
  "The same dashboard in its own locked-down rootless podman container: layers mounted read-only, no capabilities, read-only root, an internal network with no route out, only 127.0.0.1:PORT published, a random token per start."
  [port integer 8765 "Host port published on 127.0.0.1."]
  [bind string "127.0.0.1" "Not used by the container, which publishes on 127.0.0.1 only; kept so that switching between `local` and `podman` is one word."]
  [also (list-of string) () "Other layer directories (relative to this layer) watched on the same page; mounted read-only too."]
  [poll-ms integer 750 "How often the run files are polled, in milliseconds (at least 100)."]
  [systemd boolean #f "Also generate a systemd user unit that keeps the container running."]
  [token-env string "" "Not used by the container (it makes a random token per start and prints the URL with it)."]
  [podman-socket boolean #f "Mount the user's podman API socket so the page can show container state, CPU and memory. Off by default for a reason: a podman socket gives the container full control of your podman (start, stop, exec into any container), read-only mount or not."])
(define-kind dashboard none
  "No dashboard is generated.")

(define-family notify #:key "notifiers" #:letter "" #:default none
  "Tell a person when a run needs them or has ended. Each notifier lists the events it reports: `needs-human` (the run stopped and was handed to a person, including a spending or usage limit stop), `failed` (the run failed and nothing was handed over), `passed` (the run finished; nothing was merged by al), `shipped` (the run finished and its change was merged or deployed). A run reports exactly one of them, at most once per notifier, and a notifier that fails never fails the run. Nothing private is written here: an address, a server or a password is given as the NAME of an environment variable, whose value comes from the environment, from `local.env` in the layer directory (git-ignored, never committed) or from `$XDG_CONFIG_HOME/al/<layer name>.env`. `al notify-test LAYER` sends a test message through every notifier.")
(define-kind notify none
  "Nothing is sent.")
(define-kind notify email
  "An e-mail over SMTP (standard library only). The message is short: workflow, run id, what happened, where to look."
  [events (list-of (enum needs-human failed passed shipped)) (needs-human failed) "Events this notifier reports."]
  [to-env string "AL_NOTIFY_TO" "NAME of the environment variable holding the recipient address (several: separated by commas). Never the address itself."]
  [from-env string "AL_NOTIFY_FROM" "NAME of the environment variable holding the sender address. Never the address itself."]
  [smtp-url-env string "AL_NOTIFY_SMTP_URL" "NAME of the environment variable holding the SMTP URL: `smtp://host:port` (plain; only to a loopback host, e.g. a local mail bridge, unless the URL ends in `?insecure=plaintext`), `smtp+starttls://user:pass@host:port` or `smtps://user:pass@host:port`. Never the URL itself."]
  [timeout integer 10 "Seconds one attempt may take, 1–60; after that the run goes on without it."])
(define-kind notify command
  "Run a shell command with the message on standard input (first line: the subject). The generic way out: a chat webhook, a desktop notification, a pager. It runs in the layer directory with the variables of `local.env` in its environment, plus AL_NOTIFY_EVENT and AL_NOTIFY_SUBJECT; exit code 0 means accepted. Its output is discarded."
  [run string #:required "Shell command (sh -c). Refer to anything private as $VARIABLE; never write an address, a URL with a token or a password here."]
  [events (list-of (enum needs-human failed passed shipped)) (needs-human failed) "Events this notifier reports."]
  [timeout integer 10 "Seconds one attempt may take, 1–60; after that the command is killed and the run goes on."])

(define-family cycle #:key "cycle" #:letter "" #:default #f
  "A stage that repeats: its branch is opened anew for each cycle (a sprint, a release). The current cycle is state of the layer (agents/cycle.json), changed with `al cycle LAYER status|start|close`.")
(define-kind cycle none "No stage repeats.")
(define-kind cycle sprint
  "A time-boxed cycle (a sprint, a release train): a new branch every #:length-days days."
  [stage (ref stage) #:required "The stage whose branch repeats; its #:branch contains {cycle}."]
  [length-days integer 14 "Days per cycle, 1–366; `al cycle status` reports when it is due."]
  [name string "{year}-s{week}" "Name of a cycle: {year}, {week} (ISO week), {n} (sequence number), {date} (YYYY-MM-DD)."])
(define-kind cycle release
  "A cycle per version: a new branch when a release is started with `al cycle LAYER start --version V`."
  [stage (ref stage) #:required "The stage whose branch repeats; its #:branch contains {cycle} or {version}."]
  [name string "{version}" "Name of a cycle; must contain {version}."])

;; ---------------------------------------------------------------------------------------
;; P — Prompt input
;; ---------------------------------------------------------------------------------------

(define-family prompt-input #:key "promptInputs" #:letter "P" #:default cli
  "PITER · Prompt input: where the high-level prompt for a run comes from.")
(define-kind prompt-input cli
  "The prompt is passed on the command line (or stdin) of the ADW script."
  [allow-stdin boolean #t "Read the prompt from stdin when no argument is given."])
(define-kind prompt-input issue
  "A forge issue (title + body). Requires a forge."
  [labels (list-of string) () "Only issues carrying all of these labels are picked up; empty = any."]
  [keyword string "adw" "Body/comment keyword prefix that selects a workflow and optionally a model tier, e.g. `adw: sdlc` or `adw: sdlc heavy` (any tier an agent of the layer declares)."]
  [classify boolean #t "Run the classify command to map the issue to chore/bug/feature."])
(define-kind prompt-input tasklist
  "A plain-text task list (tasks.md) in the layer: one heading per worktree, one checkbox line per task."
  [path string "tasks.md" "Task file relative to the layer."]
  [open-marker string "[ ]" "Marker of a task that is ready to be picked up."]
  [running-marker string "[~]" "Marker written when an ADW claims the task (followed by the adw id)."]
  [done-marker string "[x]" "Marker written on success (followed by adw id and commit hash)."]
  [failed-marker string "[!]" "Marker written on failure (followed by adw id and reason)."]
  [blocked-marker string "[>]" "Marker of a task that waits for the tasks above it in the same section."]
  [tag-syntax (enum braces hash) braces "Tags select the workflow, the model tier (any tier an agent of the layer declares) and the class: `{sdlc, heavy}` or `#sdlc #heavy`."])
(define-kind prompt-input spec-file
  "A hand-written spec/plan file dropped into a directory of the layer; planning is skipped."
  [dir string "specs/inbox" "Directory relative to the layer that is watched for new specs."]
  [pattern string "*.md" "Glob of files treated as specs."])
(define-kind prompt-input voice
  "Speak the prompt: local recording → speech recognition → text. Requires a `voice` declaration."
  [confirm boolean #t "Read the recognised prompt back and wait for a spoken/typed yes before running."]
  [route (enum task question summary auto) auto
   "What speech becomes: a new tasklist entry, a codebase question, a status summary, or classified automatically."]
  [append-to-tasklist boolean #t "When routed as task, append to the tasklist instead of running immediately."])
(define-kind prompt-input webhook-payload
  "A JSON payload posted to the webhook trigger by any external system."
  [prompt-field string "prompt" "Dotted path of the prompt text in the payload."]
  [workflow-field string "workflow" "Dotted path of the workflow (ADW) name in the payload."])
(define-kind prompt-input notion #:status planned
  "A Notion database row (status Not started → In progress → Done)."
  [database-id-env string "NOTION_DATABASE_ID" "Environment variable with the database id."]
  [status-filter (list-of string) ("Not started") "Statuses that are picked up."])
(define-kind prompt-input chat #:status planned
  "A chat message (Telegram / Slack / Matrix)."
  [platform (enum telegram slack matrix) telegram "Chat platform."]
  [token-env string "CHAT_TOKEN" "Environment variable with the bot token."])

;; ---------------------------------------------------------------------------------------
;; T — Trigger
;; ---------------------------------------------------------------------------------------

(define-family trigger #:key "triggers" #:letter "T" #:default manual
  "PITER · Trigger: the event that starts a run.")
(define-kind trigger manual
  "Run the ADW script by hand: `adws/adw_<name>.py <prompt-or-ref>`."
  [confirm boolean #f "Ask for confirmation before starting."])
(define-kind trigger cron
  "A polling loop (uv script, optionally a systemd user timer) that checks the prompt inputs."
  [interval-seconds integer 20 "Polling interval."]
  [max-concurrent integer 3 "Maximum ADW runs in flight."]
  [systemd boolean #f "Also generate a systemd user service + timer unit."])
(define-kind trigger webhook
  "A small HTTP server receiving forge webhooks or generic JSON payloads."
  [port integer 8001 "Listen port."]
  [path string "/webhook" "Endpoint path."]
  [bind string "127.0.0.1" "Bind address; put a tunnel/reverse proxy in front for remote forges."]
  [secret-env string "ADW_WEBHOOK_SECRET" "Environment variable with the HMAC secret."]
  [events (list-of (enum issue-opened issue-comment issue-labeled payload)) (issue-opened issue-comment)
   "Which events start a run."])
(define-kind trigger forge-actions
  "A CI workflow file for the forge (GitHub Actions / Forgejo Actions) that runs the ADW on a runner."
  [events (list-of (enum issue-opened issue-comment issue-labeled schedule workflow-dispatch))
   (issue-opened issue-comment workflow-dispatch) "Workflow events."]
  [schedule string "" "Cron expression when `schedule` is among the events."]
  [runner string "self-hosted" "runs-on label. A self-hosted runner keeps the agent on hardware you control."]
  [label string "adw" "Issue label that must be present for issue events."])
(define-kind trigger file-watch
  "Watch a file or directory in the layer (tasklist, spec inbox) and start when it changes."
  [debounce-seconds integer 3 "Quiet period before a change is acted on."])
(define-kind trigger voice
  "Push-to-talk loop: press Enter, speak, the recognised text is routed by the voice prompt input."
  [hotkey string "enter" "Key that starts recording in the terminal loop."])

;; ---------------------------------------------------------------------------------------
;; E — Environment
;; ---------------------------------------------------------------------------------------

(define-family toolchain #:key "toolchains" #:letter "" #:default #f
  "The tools a layer's environments provide, declared once and pinned with Nix: `(environment nix-devshell #:toolchain ID)`, `(environment podman #:toolchain ID …)` and `(environment home-manager #:toolchain ID)` all take exactly this set from one generated file, env/toolchain-<id>.nix. `al gen` pins nixpkgs in env/flake.lock (committed); `al sandbox LAYER update` re-pins it and `al sandbox LAYER build` builds the sandbox image when the lock or the declaration changed.")
(define-kind toolchain nix
  "A set of nixpkgs packages plus ready-made feature bundles, from one pinned nixpkgs. For a podman environment the image is built from it with Nix (on the host, or in a builder container pinned by digest when the host has no Nix)."
  [packages (list-of string) () "nixpkgs attribute names, e.g. (\"python312\" \"uv\" \"git\")."]
  [nixpkgs string "github:NixOS/nixpkgs/nixos-25.05" "nixpkgs flake reference; env/flake.lock pins its exact revision."]
  [features (list-of (enum browser agent-cli video build-essentials docker-cli podman-cli)) ()
   "Ready-made bundles; see `Toolchain features` below for what each adds."]
  [env (list-of (record env-var)) () "Environment variables, e.g. ((\"PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD\" \"1\"))."]
  [shell-hook string "" "Extra shell hook of the dev shell."])

(define-family environment #:key "environments" #:letter "E" #:default worktree
  "PITER · Environment: where the agent works. An ADW lists one or more; they stack in order (worktree → nix → podman).")
(define-kind environment host
  "The application checkout itself, no isolation. Only for read-only workflows."
  [read-only boolean #t "Refuse steps that are expected to write."])
(define-kind environment worktree
  "A dedicated git worktree per run under the layer (trees/<adw-id>), so the app's working tree is never touched."
  [dir string "trees" "Worktree parent directory relative to the layer."]
  [port-base integer 9100 "First port of the per-run port block."]
  [ports-per-run integer 2 "Ports reserved per run (exported as ADW_PORT_0..n)."]
  [copy-files (list-of string) () "Untracked files copied from the app checkout into the worktree (e.g. .env)."]
  [keep (enum never on-failure always) on-failure "When the worktree is kept after the run."]
  [sparse (list-of string) () "Sparse-checkout these directories only (cone mode); empty = full checkout. For large monorepos."]
  [gc-days integer 7 "Kept worktrees of finished runs older than this are removed when a new run starts; 0 = never."]
  [delete-merged-branches boolean #t "When a run's worktree is removed, delete its branch if it holds nothing that is not already on the default or al/ship branch."]
  [prepare (list-of (ref cmd)) () "Codebase cmds run once per run, in order, after the worktree exists and before the first step, in the run's environment (a container's caches are mounted): dependency installs such as `uv sync`, `bun install`, `cargo fetch`. Shown as a `setup` step; a failure ends the run with that output. With a podman #:devcontainer and no #:prepare, the dev container's postCreateCommand is the prepare step."])
(define-kind environment nix-devshell
  "A Nix flake dev shell generated in the layer; every codebase command and the agent run inside `nix develop`."
  [packages (list-of string) () "nixpkgs attribute names providing the toolchain (e.g. python312 uv); with #:flake, extras added on top of the repository's dev shell. Either this or #:toolchain."]
  [toolchain (optional-ref toolchain) "" "A declared (toolchain nix …) that provides the packages; either this or #:packages."]
  [nixpkgs string "github:NixOS/nixpkgs/nixos-unstable" "nixpkgs flake reference (with #:packages only; a toolchain has its own)."]
  [shell-hook string "" "Extra shell hook."]
  [pure boolean #f "Use `nix develop --ignore-environment` (keeps HOME, PATH is nix-only)."]
  [flake string "" "Directory of the repository's own flake, relative to its root (\".\" = top level). Its dev shell #:shell is used (read from the default branch, refreshed at the start of every run); #:packages and #:browser are added on top. Empty = a shell generated from #:packages."]
  [shell string "default" "Name of the dev shell in the repository's flake (devShells.<system>.<name>). Only with #:flake."]
  [browser boolean #f "Add a headless Chromium (Linux) and set AL_BROWSER and CHROME_BIN to it, for browser tests."])
(define-kind environment home-manager
  "A Home Manager module generated in the layer that installs the toolchain and the layer's helper commands for a user."
  [packages (list-of string) () "nixpkgs attribute names. Either this or #:toolchain."]
  [toolchain (optional-ref toolchain) "" "A declared (toolchain nix …) that provides the packages; either this or #:packages."]
  [module-name string "agentic-layer" "Option namespace: programs.<module-name>.enable."]
  [state-version string "25.05" "home.stateVersion used by the standalone example configuration."])
(define-kind environment podman
  "A light rootless podman container; the worktree is bind-mounted, nothing else of the host is visible."
  [base-image string "docker.io/library/debian:stable-slim" "Base image (with #:packages; not with #:toolchain)."]
  [packages (list-of string) () "Distribution packages installed in the image (apt names for Debian bases)."]
  [toolchain (optional-ref toolchain) "" "A declared (toolchain nix …): the image is built from it with Nix instead of from #:base-image and #:packages; #:setup lines are applied as a final layer."]
  [setup (list-of string) () "Extra RUN lines for the Containerfile."]
  [network (enum none host slirp) slirp "Network mode: `slirp` = podman's default rootless user-mode network, `none` = fully offline checks, `host` = host network."]
  [memory string "4g" "Memory limit."]
  [cpus string "2" "CPU limit."]
  [agent-inside boolean #t "Run the agent CLI inside the container, so the agent itself is sandboxed (the image must provide the agent CLI). #f = only the codebase commands (the checks) run inside; the agent then runs on the host with the user's own access."]
  [scope (enum run command) run "`run` = one container per ADW run, every step execs into it (installed dependencies persist for the run); `command` = a fresh container per command."]
  [caches (list-of string) () "Named cache volumes shared across runs, mounted at /caches/NAME. Known names also set the tool's cache variable: uv, pip, cargo, go, npm, pre-commit."]
  [credentials (list-of (enum claude codex)) () "Agent credentials made available inside the container (read-only auth file + API key variable). Only meaningful with #:agent-inside #t."]
  [publish (list-of integer) () "Container ports published on 127.0.0.1 at the run's leased host ports, in order (first → ADW_PORT_0). Every run has its own network namespace, so the app inside always binds its usual ports and runs never collide; publish only what a host-side tool (browser, reviewer) must reach."]
  [services (list-of (ref service)) () "Sidecar services started with the run in the same pod (they share localhost with the run's container) and removed with it."]
  [pids-limit integer 2048 "Process limit inside the container."]
  [tmp-size string "8g" "Size limit of the run container's /tmp tmpfs (podman size syntax, e.g. 8g)."]
  [shm-size string "1g" "Size of the run container's /dev/shm (podman size syntax, e.g. 2g). Podman's 64 MB default makes headless Chromium renderers crash (SIGTRAP); sidecar services keep podman's default."]
  [read-only-root boolean #f "Mount the image's root filesystem read-only; the worktree, caches, /tmp and the home directory stay writable."]
  [nested-engine boolean #f "Give the run's container a rootless podman of its own for tests that build or start containers. It stores everything in a per-run volume, cannot see the host's containers, images or socket, and stays inside the run's network and limits. Adds /dev/fuse to the container and nothing else: every capability stays dropped. One uid inside, so inner images that switch users do not work. The preflight refuses the run where the host cannot provide it."]
  [containerfile string "" "Path of the repository's own Containerfile or Dockerfile, relative to its root. The run builds it (from the run's worktree) as the base image; al adds only a thin final layer (run user home, #:packages, #:setup, #:browser, the agent CLI when #:agent-inside #t, no entrypoint). The repository's file is never edited."]
  [target string "" "Build stage of #:containerfile (podman build --target). Only with #:containerfile."]
  [context string "." "Build context of #:containerfile, relative to the repository root. Only with #:containerfile."]
  [devcontainer string "" "Path of the repository's dev container file (e.g. .devcontainer/devcontainer.json). Honoured: image or build (dockerfile, context, target), known features, containerEnv, postCreateCommand (as the prepare step), forwardPorts (as published ports). Everything else is listed in env/SOURCE.md and by al gen."]
  [browser boolean #f "Install a headless Chromium in the image and set AL_BROWSER and CHROME_BIN."])

(define-family service #:key "services" #:letter "" #:default #f
  "Per-run sidecar services (database, cache, mock API). Each run gets its own instances, so parallel runs never share state.")
(define-kind service container
  "A container started in the run's pod before the first step and removed with the run."
  [image string #:required "Image reference, e.g. docker.io/library/postgres:16-alpine."]
  [env (list-of string) () "Environment as KEY=VALUE strings."]
  [command string "" "Command override; empty = the image's default."]
  [ready-cmd string "" "Command run inside the sidecar until it exits 0 (e.g. `pg_isready -U postgres`); empty = no wait."]
  [ready-timeout integer 60 "Seconds to wait for readiness."])

;; ---------------------------------------------------------------------------------------
;; R — Review
;; ---------------------------------------------------------------------------------------

(define-family review #:key "reviews" #:letter "R" #:default human
  "PITER · Review: how the result is judged and what happens after.")
(define-kind review human
  "Open a pull request and stop. A human reads it (presence = 2: prompt and review)."
  [reviewers (list-of string) () "Forge users requested as reviewers."]
  [draft boolean #f "Open the PR as draft."]
  [body-cmd (optional-ref cmd) "" "Codebase command run in the worktree just before the pull request is written; its standard output (markdown) opens the PR description. It gets ADW_STATE (path of the run's state.json) and ADW_BASE (the commit the change is based on)."])
(define-kind review agent
  "An agent reviews the diff against the spec, with artefacts as proof, and posts a structured verdict. A human still merges."
  [command (ref command) review "Review command."]
  [artefacts (list-of (ref artefact)) () "Artefacts attached as proof."]
  [reviewers integer 2 "Independent review agents; all must pass ('double agent check')."]
  [agent (optional-ref agent) "" "Agent the reviewer steps run on; empty = the workflow's agent. A different agent here (another vendor or model) reviews the first one's work. The patch and implement steps of a review round stay on the workflow's agent."]
  [max-retries integer 3 "Patch-and-re-review attempts on blockers before stopping for a human."]
  [body-cmd (optional-ref cmd) "" "Codebase command whose standard output opens the PR description (see review human)."])
(define-kind review auto
  "Zero-touch: agent review + deterministic gates; if everything passes the change ships without a human."
  [command (ref command) review "Review command."]
  [artefacts (list-of (ref artefact)) () "Artefacts collected, stored and given to the reviewer as proof."]
  [reviewers integer 2 "Independent review agents; all must pass."]
  [agent (optional-ref agent) "" "Agent the reviewer steps run on; empty = the workflow's agent (see review agent)."]
  [max-retries integer 3 "Patch-and-re-review attempts on blockers."]
  [ship (enum pr merge deploy) merge "On pass: open PR only, merge to the default branch, or merge and run the deploy command."]
  [deploy-cmd (optional-ref cmd) "" "Codebase command run after merge when ship = deploy."]
  [require-checks (list-of (ref cmd)) #:required "Codebase commands that must exit 0 in the final state (the deterministic gate)."]
  [require (enum all affected) all "all = every #:require-checks cmd has a passing result for the exact tree that ships (run at the gate, or reused from the same tree). affected = a required cmd with #:always #f whose #:covers no changed path touches is recorded as not affected instead; the compiler warns when this is combined with #:ship merge or deploy."]
  [allowed-classes (list-of (enum chore bug feature patch)) (chore bug)
   "Work classes allowed to ship untouched; others fall back to a human PR."]
  [max-diff-lines integer 10000 "Larger diffs fall back to a human PR."]
  [block-protected-paths boolean #t "Any change under codebase protected paths falls back to a human PR."]
  [body-cmd (optional-ref cmd) "" "Codebase command whose standard output opens the PR description (see review human)."])

;; ---------------------------------------------------------------------------------------
;; Artefacts
;; ---------------------------------------------------------------------------------------

(define-family artefact #:key "artefacts" #:letter "" #:default #f
  "Proof a check or review produces. Collected from the worktree after the producing step and put in storage.")
(define-kind artefact log
  "Captured stdout/stderr of codebase commands (always available)."
  [tail-lines integer 200 "Lines of each log shown to the reviewer."])
(define-kind artefact junit
  "JUnit XML test report."
  [glob string #:required "Glob relative to the worktree."])
(define-kind artefact coverage
  "Coverage report (lcov, cobertura xml, or text)."
  [glob string #:required "Glob relative to the worktree."])
(define-kind artefact image
  "Screenshots or rendered images; the reviewer reads every one."
  [glob string #:required "Glob relative to the worktree."]
  [max-files integer 12 "Upper bound handed to the reviewer."])
(define-kind artefact video
  "Screen/session recordings; keyframes are extracted with ffmpeg for the reviewer."
  [glob string #:required "Glob relative to the worktree."]
  [keyframes integer 6 "Evenly spaced frames extracted per video."])
(define-kind artefact audio
  "Audio files (e.g. generated speech)."
  [glob string #:required "Glob relative to the worktree."])
(define-kind artefact trace
  "Tool traces such as Playwright trace.zip."
  [glob string #:required "Glob relative to the worktree."])
(define-kind artefact html
  "HTML reports."
  [glob string #:required "Glob relative to the worktree."])
(define-kind artefact file
  "Any other file worth keeping."
  [glob string #:required "Glob relative to the worktree."])

;; ---------------------------------------------------------------------------------------
;; Records (forms with their own surface syntax; see compiler.rkt)
;; ---------------------------------------------------------------------------------------

(define-record codebase
  "The application the layer wraps. Everything codebase-specific that templates need lives here."
  [root string #:required "Path of the application checkout, relative to the agentic.rkt file or absolute."]
  [languages (list-of symbol) #:required "Languages, most important first."]
  [default-branch string "main" "Branch that ships."]
  [description string "" "One-paragraph description used by prime/plan templates."]
  [package-manager string "" "How dependencies are added (e.g. `uv add`, `cargo add`)."]
  [readme string "README.md" "Entry document agents read first."])

(define-record cmd
  "A named shell command of the codebase: (cmd NAME \"shell\" …). Check steps and validation sections refer to these names."
  [run string #:required "Shell command, run from the worktree root."]
  [timeout integer 1800 "Seconds one run of the command may take; allow for several runs sharing the machine."]
  [description string "" "What the command proves."]
  [covers (list-of string) () "Paths this command proves something about, relative to the repository root: a directory (\"kit/dashboard\"), a file, or a glob (\"*.md\", \"docs/**\"). A cmd with #:covers is one of the layer's checks: (check NAME #:cmds affected) runs it, and `al verify` reports source paths no check covers."]
  [always boolean #t "#t = the command runs for every change. #f = where affected checks are asked for (a check step with #:when-affected #t, a gate with #:require affected) it runs only when a changed path is under its #:covers, and is recorded as not affected otherwise; needs #:covers."]
  [reuse boolean #t "#t = a passing result is reused when the same command is asked for again on an identical tree in the same run (the gate after a passing check step, a review round that changed nothing). #f = it always runs again: for a command that is not deterministic."]
  [targeted string "" "The targeted form: the command run with the tests selected for a change, e.g. \"pytest -q {tests}\". Placeholders {tests} (selected test files or ids), {files} (changed files under #:covers), {packages} (Go packages as ./dir, Rust crates as names); at least one. \"\" = the command has only its full form (#:run)."]
  [smoke string "" "The smoke form: a few minutes, always meaningful (e.g. \"pytest -q -m smoke\"). Run at depth smoke, and at depth targeted when selection finds nothing for a covered change. \"\" = full instead."]
  [select (list-of (enum changed-tests path-map imports coverage command)) (changed-tests imports) "Selection strategies, tried in this order and united: changed-tests = test files the change added or modified; path-map = #:path-map; imports = tests that import a changed module (Python, JavaScript/TypeScript, Go packages, Rust crates); coverage = the map recorded by full runs (#:record-coverage); command = #:select-cmd. What earlier batch misses taught is always added."]
  [select-cmd string "" "For `command` in #:select: a shell command printing one test file or id per line; it gets AL_CHANGED (changed files, one per line) and AL_BASE (the commit compared against)."]
  [path-map (list-of (record path-map-entry)) () "Declared source → test patterns, e.g. ((\"kit/runtime/adw_modules/{name}.py\" \"kit/runtime/tests/test_{name}*.py\"))."]
  [test-root string "" "Directory, relative to the repository root, that {tests}, {files} and {packages} are relative to: the directory the command changes into (\"kit/runtime\" for \"cd kit/runtime && pytest -q {tests}\"). Selected paths outside it are dropped."]
  [max-targeted integer 200 "More tests selected than this: run the full form instead, and say so."]
  [record-coverage (enum none coverage-py profile-dir al-json) none "How a full run records which test executed which file: coverage-py = coverage.py JSON with contexts (coverage json --show-contexts); profile-dir = a directory with one lcov (.info) or Go cover profile per test, named after the test; al-json = al's own format. Needs #:coverage-run and #:coverage-file."]
  [coverage-run string "" "The full form with the runner's per-test coverage on, run instead of #:run when a full run records coverage."]
  [coverage-file string "" "File or directory, relative to the repository root, #:coverage-run writes the recipe's output to."]
  [needs-home boolean #f "The command needs state that exists only on the machine that holds the layer (a local database, a licence, a device): a workflow that runs it as a check or script is never placed on another host."]
  [interpreter string "" "Directory put first on PATH when the command runs: relative to the repository root (\".venv/bin\"), or (host-tool NAME) for a directory of this machine named in the layer's untracked agents/settings/toolchain.json ({\"tools\": {NAME: \"/abs/dir\"}}); never an absolute path, because agentic.rkt is committed. Without an entry for NAME the command runs with the inherited PATH and says so. \"\" = the inherited PATH."]
  [env (list-of (record env-var)) () "Environment variables exported for the command, e.g. ((\"LC_ALL\" \"C.UTF-8\"))."]
  [umask string "" "Octal umask the command runs with, e.g. \"027\"; \"\" = 022."]
  [workers-max integer 0 "At least 2: ${workers} in the command becomes the workers this host has free when it starts (CPUs minus the load), at least 2 and at most this. 0 = off."]
  [data-paths (list-of (record data-path)) () "Tests that need data a sparse worktree may leave out, e.g. ((\"tests/test_big.py\" (\"data/big\"))): while green forge CI is required before ship, such a test is deferred to forge CI when its data is not materialised."]
  [data-exclude string "" "How the full form leaves one deferred test out, with {test}, e.g. \"--deselect {test}\"; filled into {excluded} of #:run. Needs #:data-paths. Emitted as `exclude`."])

(define-record data-path #:positional (tests needs)
  "One (\"TESTS\" (\"PATH\" …)) entry of a cmd's #:data-paths."
  [tests string #:required "Test glob relative to the repository root."]
  [needs (list-of string) #:required "Data paths relative to the repository root the tests need; at least one."])

(define-record path-map-entry #:positional (source tests)
  "One (\"SOURCE\" \"TESTS\") pair of a cmd's #:path-map."
  [source string #:required "Source pattern relative to the repository root; {name} matches one file name without extension, {dir} one or more directories."]
  [tests string #:required "Test glob relative to the repository root; {name} and {dir} are filled from the source."])

(define-record paths
  "Where things are: (paths #:source (…) #:tests (…) …)."
  [source (list-of string) () "Source directories."]
  [tests (list-of string) () "Test directories."]
  [docs (list-of string) () "Documentation directories."]
  [protected (list-of string) () "Paths agents must not change without a human (CI config, release, security, migrations…)."])

(define-record conditional-doc
  "(conditional-doc \"path\" \"condition\" …): documentation an agent must read when the condition holds."
  [path string #:required "Document path relative to the codebase root."]
  [when string #:required "Condition in plain language."])

(define-record command
  "(command NAME #:template T …): instantiate a kit template as a command of this layer."
  [template (enum prime install start plan-feature plan-bug plan-chore plan-patch plan-layer-change
                  implement build test resolve-test e2e-test review document commit pull-request classify
                  branch-name summarize question self-improve track-kpis custom)
            #:required "Kit template to instantiate."]
  [description string "" "One-line purpose."]
  [file string "" "For template custom: path of a hand-written template relative to the layer."]
  [model-set tier base "Model tier the command runs on: a tier declared on the agent that runs it (base, heavy, or one from #:models)."]
  [output (enum text json path) text "What the command must return: free text, JSON per its schema, or a file path."]
  [focus (list-of string) () "Codebase-specific instructions injected into the template's Instructions section."]
  [relevant (list-of string) () "Codebase paths listed under Relevant Files; empty = codebase source+tests paths."]
  [validation (list-of (ref cmd)) () "Codebase commands listed as Validation Commands."]
  [fabric (list-of symbol) () "Fabric patterns vendored into the layer and applied by this command."]
  [may-commit boolean #f "Whether a run step of this command may commit (move HEAD in the worktree). The commit template always may; every other step's HEAD, refs and the layer directory are checked after it and a change fails the step."])

(define-record hop
  "(hop NAME #:template T …): a higher-order prompt — it takes another prompt, plan or command as its argument."
  [template (enum run-plan meta-command meta-adw meta-expert plan-build-improve) #:required "Kit HOP template."]
  [description string "" "One-line purpose."]
  [takes (enum prompt plan command spec) prompt "What the argument is."]
  [produces (enum changes command adw expert plan) changes "What comes out."]
  [model-set tier heavy "Model tier the HOP runs on (see command)."])

(define-record expert
  "(expert NAME …): an agent expert — an expertise file the agent maintains itself (act → learn → reuse)."
  [domain string #:required "What the expert knows, in one sentence."]
  [paths (list-of string) #:required "Codebase paths the expertise is validated against."]
  [max-lines integer 1000 "Line cap of the expertise file."])

(define-record adw
  "(adw NAME … (steps STEP …)): an AI Developer Workflow. The four PITER choices default to the first declared option of each family."
  [description string "" "One-line purpose."]
  [input (list-of (ref prompt-input)) #:first "Prompt inputs this ADW accepts."]
  [trigger (list-of (ref trigger)) #:first "Triggers that may start it."]
  [environment (list-of (ref environment)) #:first "Environment stack, outermost first."]
  [review (ref review) #:first "Review option."]
  [agent (ref agent) #:first "Agent the steps run on."]
  [classes (list-of (enum chore bug feature patch)) () "Work classes routed to this ADW by classification; empty = any."]
  [changes (enum codebase layer) codebase "What the ADW changes. `codebase`: the application. `layer`: an agentic layer (its codebase is the repository that holds a layer, as in the workflow `al improve` runs); such an ADW never ships without a person and is exempt from the in-repo layer protection."]
  [deliver-to (optional-ref stage) "" "Stage this workflow delivers into; \"\" = the first stage that accepts the run's class. Only with declared stages."])

(define-record stage
  "(stage NAME #:branch \"…\" …): a named place where work accumulates."
  [branch string #:required "Branch name or pattern; placeholders {cycle} and {version} (only on the cycle's stage) and {date} (the cycle's opening date on the cycle's stage, else the run's UTC start date)."]
  [from (optional-ref stage) "" "Stage this one is cut from; \"\" = none (the final stage)."]
  [into (optional-ref stage) "" "Stage it is delivered into when accepted; \"\" = #:from."]
  [accepts (list-of (enum chore bug feature patch)) (chore bug feature patch) "Work classes routed here by default (the first declared stage that accepts a class gets it)."]
  [agents-may-merge boolean #t "Whether a zero-touch workflow may merge into it; #f = only people change it (runs end in a pull request)."]
  [entry (enum merge squash rebase fast-forward) merge "How a change enters it."]
  [checks (list-of (ref cmd)) () "Codebase cmds that must hold on it: added to the review's #:require-checks for runs delivering here."]
  [deploy-cmd (optional-ref cmd) "" "Codebase cmd that deploys this stage; used by a review with #:ship deploy that has no #:deploy-cmd of its own."]
  [environment-name string "" "Where the deploy lands, in words (e.g. staging, production); shown in the run summary and by al explain."]
  [frozen (list-of string) () "Periods closed to new deliveries, each \"YYYY-MM-DD..YYYY-MM-DD\" (UTC, both days included): a run that would deliver then ends `waiting` at its deliver step and says until when."]
  [frozen-while-promoting boolean #f "Closed to new deliveries while a promotion out of this stage is open."])

(define-record version-change #:positional (how level)
  "How a promotion changes the repository's version: (bump major|minor|patch) or (keep)."
  [how (enum bump keep) #:required "bump: raise the version where the repository keeps it (VERSION, pyproject.toml, package.json, Cargo.toml; else the latest vX.Y.Z tag); keep: use the version it has."]
  [level (enum major minor patch) patch "Which part a bump raises."])

(define-record promotion #:positional (from to)
  "(promotion FROM -> TO …): how a stage's work moves into the next stage — evidence for the people who accept it, a recorded decision, then merge, version, tag, deploy and back-merge. Run with `al promote LAYER FROM TO`; every non-final stage without one gets one with these defaults."
  [from (ref stage) #:required "The stage whose branch is promoted."]
  [to (ref stage) #:required "The stage it goes into: FROM's #:into (default #:from)."]
  [approval (enum human agent auto) human "human: people approve (al decide, the dashboard, or an approving review / `/approve` on the pull request); agent: independent reviewer agents review the whole stage diff and the pack; auto: no approval. agent and auto only into a stage with #:agents-may-merge #t."]
  [approvers integer 1 "human: distinct people who must approve; agent: reviewer agents that must all pass. 1–9."]
  [requires (list-of (enum checks acceptance forge-ci)) (checks acceptance) "checks: the #:checks of FROM and TO pass on the stage head; acceptance: every change is accepted or refused (or the whole promotion approved) before it merges; forge-ci: the commit TO will point at is pushed to the forge and every check run and commit status the forge reports for it must succeed before TO moves (needs a forge)."]
  [forge-ci-timeout integer 60 "Minutes a promotion with forge-ci waits for the forge's CI on the commit (1–1440); none reported or still running then stops it."]
  [method (enum merge squash fast-forward cherry-pick) merge "How the stage enters TO."]
  [version (record version-change) #:none "The version change, e.g. (bump minor); none = the version is not touched."]
  [tag string "" "Tag on the promoted commit; placeholders {version} {cycle} {date}; \"\" = no tag."]
  [present (list-of (enum summary changes proof demo checks notes excluded)) (summary changes proof demo checks notes excluded) "Sections of the presentation pack: summary, per-change details with acceptance criteria, proof (pictures, recordings), demo (one page to open and show), checks on the stage head, release notes and changelog entry, what is not included."]
  [after (list-of symbol) () "(deploy) or (deploy ENV): after merging, run TO's #:deploy-cmd; ENV must equal TO's #:environment-name."]
  [back-merge (list-of (ref stage)) () "Stages the promoted result is merged back into (an agent round resolves a conflict). A hotfix promotion (FROM is cut from TO) defaults to every other stage that accepts a class."]
  [adw (optional-ref adw) "" "Workflow whose environment, agent, review command and #:patch/#:implement commands the promotion's agent rounds use; \"\" = the first workflow that delivers into FROM, else the first workflow."])

(define-record model-tier #:positional (tier model)
  "One model tier of an agent, written (TIER \"MODEL-ID\" [#:effort LEVEL]) inside #:models."
  [tier tier #:required "Tier name: lowercase letters, digits and dashes (not `inherit`)."]
  [model string #:required "Model id passed to the agent CLI."]
  [effort (enum default low medium high xhigh max) default
   "Reasoning effort for this tier: `default` leaves it to the CLI. Claude Code: passed as --effort (low…max). codex: passed as -c model_reasoning_effort=LEVEL (low…xhigh; codex has no flag of its own for it). Not available for custom agents."])

(define-record env-var #:positional (name value)
  "One environment variable of a toolchain or a cmd, written (\"NAME\" \"VALUE\") inside #:env."
  [name string #:required "Variable name: letters, digits and _, not starting with a digit."]
  [value string #:required "Value."])

(define-record step-run
  "(run NAME #:command C …): one agent, one prompt, one purpose."
  [command (ref command-or-hop) #:required "Command or HOP to execute."]
  [args (list-of string) () "Arguments; $prompt, $plan, $adw_id, $class, $branch and $out.<step> are substituted."]
  [model-set tier inherit "Model tier for this step; `inherit` = the command's, unless the request names a tier (a task-file tag or issue keyword)."]
  [retries integer 0 "Re-run on failure."]
  [when (enum always class-feature class-bug class-chore class-patch) always "Run only for this work class."]
  [agent (optional-ref agent) "" "Agent for this step only; empty = the ADW's agent. Use it for a cheaper model on routine steps or a different vendor for an independent step."]
  [bash-timeout-min integer #:none "Bash time limit for this step only, in minutes (1–240); none = the agent's (see agent claude-code). It has an effect only when a claude-code agent runs the step."]
  [bash-default-timeout-min integer #:none "Default Bash time limit for this step only, in minutes (1–240); none = the agent's."])

(define-record step-check
  "(check NAME #:cmd C …): a deterministic feedback loop. Runs a codebase command; on failure an agent resolves and the command re-runs. (check NAME #:cmds affected …) stands for one check step per codebase cmd that declares #:covers, each named after its cmd, with #:when-affected #t and the other fields as written."
  [cmd (ref cmd) #:required "Codebase command."]
  [resolve (optional-ref command) "" "Command given the failing output; empty = fail the run immediately."]
  [retries integer 3 "Resolve attempts."]
  [collect (list-of (ref artefact)) () "Artefacts collected after the command."]
  [in (optional-ref environment) "" "Environment option the command runs in, together with the ADW's worktree: a podman option (its own container, e.g. one with #:nested-engine #t) or a nix-devshell option (on the host). \"\" = the ADW's own environment stack. The gate's re-run of the same cmd runs there too."]
  [max-skipped integer -1 "The check fails when more tests than this were skipped (counted from the output of pytest, go test, cargo test, mocha or a collected JUnit report); -1 = no limit. With a limit set, output al cannot count fails the check."]
  [forbid-skip-reason string "" "The check fails when a skipped test's reason contains this text (case-insensitive), e.g. \"no podman\"; \"\" = none. Skips without a visible reason then fail it too (pytest: -rs, go test: -v)."]
  [when-affected boolean #f "#t = the step runs its cmd only when the run's changed paths (against the run's base; in a review round, since the cmd last passed) touch the cmd's #:covers, or the cmd is #:always #t. Not run, it is recorded as not affected with the paths compared, never as passed. A layer change, a changed path no check of the workflow covers, and a changed file two #:always #f checks cover run it anyway."]
  [bash-timeout-min integer #:none "Bash time limit of this check's resolve agent, in minutes (1–240); none = the agent's."]
  [bash-default-timeout-min integer #:none "Default Bash time limit of this check's resolve agent, in minutes (1–240); none = the agent's."])

(define-record step-script
  "(script NAME #:cmd C …): run a declared codebase cmd as a workflow step, e.g. a workflow script the team already has. It runs in the run's environment (worktree, container), gets the run context in environment variables (ADW_ID, ADW_PROMPT, ADW_CLASS, ADW_PLAN, ADW_BRANCH, ADW_WORKTREE, ADW_LAYER_DIR, ADW_RESUME), its output becomes the step's output ($out.NAME), and a non-zero exit fails the run, unless the exit code is one of its #:waiting-exit codes: then the run ends as `waiting`, and `--resume` runs the step again with ADW_RESUME=1 (empty otherwise). It is not a check: no resolve loop, and the gate does not count it as verification."
  [cmd (ref cmd) #:required "Codebase command to run."]
  [args (list-of string) () "Arguments appended to the command, each shell-quoted; $prompt, $plan, $adw_id, $class, $branch and $out.<step> are substituted."]
  [timeout integer 0 "Seconds; 0 = the cmd's own #:timeout."]
  [waiting-exit (list-of integer) () "Exit codes that mean the script is waiting for something outside (e.g. 75): the run ends as `waiting` (not failed, not passed), keeps its worktree and prints how to resume; `--resume` runs this step again with ADW_RESUME=1."]
  [journal string "" "A folder the script writes its own run journal to, relative to the run's worktree; {adw_id} is the run id. While the script runs, each line of its events.jsonl is mirrored into the run's events (script.event) and each inner step's prompt.md and output files become documents of the run. A missing folder is not an error."])

(define-record step-review
  "(review [NAME] …): run the ADW's review option here."
  [patch (optional-ref command) "" "Command that plans a patch for a blocker; implemented via the ADW's implement command."]
  [implement (optional-ref command-or-hop) "" "Command/HOP that implements the patch plan."])

(define-record step-ship
  "(ship [NAME]): apply the review option's ship policy (PR / merge / deploy). Must come after a review step."
  [message string "" "Extra text for the PR/merge message."])

(define-record step-fan-out
  "(fan-out NAME #:adw CHILD …): run COUNT independent candidate runs of the child ADW (same prompt and class, each in its own worktree, branch, container and slots), pick a winner and merge its commits into this run's worktree, so later steps work on them. The child must commit its work and must not ship. Every candidate holds one `runs` slot and so does the parent: #:max-runs of (concurrency slots …) must exceed the number of concurrent parents plus candidates."
  [adw (ref adw) #:required "The child ADW each candidate runs."]
  [count integer 3 "Number of candidates, 2–8."]
  [pick (enum best first all) best
   "`best`: of the passing candidates, the one with the fewest resolve attempts, then the smallest diff, then the earliest; `first`: the first to pass; `all`: every candidate must pass and all are merged in order."]
  [max-parallel integer 0 "Candidates running at once; 0 = #:count."])

(define-record host
  "(host #:id ID …): what a machine that runs this layer must have, written with keywords only and declared once per kind of machine. From it `al gen` writes three committed provisioning files under the layer, env/hosts/<id>/home-manager.nix, env/hosts/<id>/nixos.nix and env/hosts/<id>/provision.sh, which hold no host name, user, address or secret: those are only known on the host. `al deploy --as ID --provision` shows the plan, asks once and applies it; `al deploy --status` lists the drift."
  [id symbol "host" "Name of this kind of machine: lowercase letters, digits and dashes, no dots (it is not a host name). `al deploy --as ID` picks it."]
  [provision (enum none home-manager nixos script) none
   "How the machine is provisioned: `none` = al installs nothing and only checks; `home-manager` = a Home Manager module; `nixos` = a NixOS module (privileged rebuild); `script` = a POSIX shell script for Debian/Ubuntu, Fedora and Arch."]
  [units (list-of (enum cron webhook dashboard)) () "Units kept running on this machine; empty = every unit the layer declares."]
  [dashboard-port integer 0 "Port of the dashboard on this machine; 0 = the layer's own (dashboard #:port)."]
  [linger boolean #t "Enable lingering, so the units keep running after the user logs out."]
  [images (enum build pull load) build
   "Where the sandbox image comes from: `build` = the host builds it at the first run; `pull` = from the (registry …), as pushed by `al sandbox push`; `load` = streamed over the ssh connection by `al deploy`."]
  [fallback-build boolean #t "When the image on the host was built from another env/Containerfile (its recipe hash differs): #t = untag it so the host builds at the first run; #f = stop the deploy."])

(define-record registry
  "(registry #:address-env VAR …): the container registry `al sandbox push|pull` and hosts with #:images pull use. It holds only the NAMES of environment variables, whose values come from the environment, `local.env` in the layer or `$XDG_CONFIG_HOME/al/<layer name>.env`. Declared at most once."
  [address-env string "AL_REGISTRY" "NAME of the variable holding the registry address and repository prefix, e.g. registry.example.org/team. Never the address itself."]
  [username-env string "" "NAME of the variable holding the registry user; empty = no login."]
  [password-env string "" "NAME of the variable holding the registry password or token; given together with #:username-env."]
  [tls-verify boolean #t "Verify the registry's TLS certificate."])

(define-record testing #:positional (depth)
  "(testing DEPTH #:k v …): how deep a run's checks go and how the whole is proven per batch. Declared at most once; without it every check runs its full form (the layer predates targeted testing). Depths: targeted (the tests a change concerns), full (whole suites), smoke (each cmd's #:smoke). #:escalate ((paths \"G\" …) (diff-lines N) (files N) (lockfile) (layer) (unmapped) (class C …)) and #:batch ((every N) (after-hours H)) are written as lists and stand for the escalate-… and batch-… fields."
  [depth (enum targeted full smoke) targeted "The layer's depth: the default of #:per-run and #:review-rounds."]
  [per-run (enum inherit targeted full smoke) inherit "Depth of a run's check steps and its gate; inherit = DEPTH."]
  [review-rounds (enum inherit targeted full smoke) inherit "Depth of the re-checks of a review round, selected from what the patch touched; inherit = DEPTH."]
  [on-stage (enum targeted full smoke) full "Depth of a batch: on a stage head (cycle closed, before a promotion is offered, the batch rhythm) and on the default branch."]
  [batch-every integer 0 "Run a batch after this many changes landed on a branch since its last batch; 0 = not by count."]
  [batch-after-hours integer 0 "Run a batch when a change landed and the last batch is older than this many hours; 0 = not by time."]
  [escalate-paths (list-of string) () "Core areas: a changed path matching one of these globs runs this run at full depth."]
  [escalate-diff-lines integer 1500 "A change of more lines than this runs at full depth; 0 = no limit."]
  [escalate-files integer 40 "A change of more files than this runs at full depth; 0 = no limit."]
  [escalate-on (list-of (enum lockfile layer unmapped)) (lockfile layer unmapped) "lockfile = a dependency manifest or lock file changed; layer = the agentic layer changed; unmapped = a changed path under a cmd's #:covers that no selection strategy could map to a test."]
  [escalate-classes (list-of (enum chore bug feature patch)) () "Work classes that always run at full depth."]
  [on-batch-failure (list-of (enum bisect open-fix revert)) (bisect open-fix) "bisect = find the delivered run that broke the batch (failing tests only, on the commits since the last green batch); open-fix = start a fix run with the failing tests, the culprit and its plan; revert = prepare a revert branch, and ask the fix run to revert where agents may merge."]
  [fix-adw (optional-ref adw) "" "Workflow a fix run uses; \"\" = the first workflow that accepts class bug."]
  [max-miss-percent integer 10 "A command whose miss rate over its last 50 batch-verified targeted runs exceeds this falls back to full and says so; 0 = never."])

(define-record host-reserve
  "A reservation of (placement … #:reserve …), written as pairs: ((host ID) (classes (CLASS …)))."
  [host symbol #:required "The reserved host: one of #:hosts, not `home`."]
  [classes (list-of (enum chore bug feature patch)) #:required "Work classes the host is kept for; at least one."])

(define-record demo
  "(demo #:k v … (show KIND …) … [(scene NAME …) …]): the recipe of the demo video of a promotion, written once per repository. `al demo LAYER --from FROM --to TO` finds the runs and pull requests among the commits FROM has and TO lacks, picks a kind of scene for each by the (show …) rules, has the demo-author agent write a scene script from the run's own material, checks the script against #:steps, #:assertions and #:programs, records it and joins one review video with a chapter per run. Declared at most once; needs declared stages."
  [require boolean #f "#f: the video is advisory. #t: a promotion merges only after the video exists and a person marked it reviewed (al decide LAYER FROM TO reviewed --by NAME)."]
  [fixture string "" "Shell command that makes the demo data, run before each recorded scene in a checkout of FROM's head; {work} is the scene's own empty folder. It must exit 0."]
  [start string "" "Shell command that starts the application; it runs during a scene and is stopped after it. {port} is a free local port, {work} the scene's folder."]
  [url string "" "The address a browser scene opens first, on 127.0.0.1 or localhost; {port} as in #:start. Needed when a (show browser …) rule or a pinned browser scene exists."]
  [ready-timeout integer 60 "Seconds to wait for #:url to answer after #:start, 1–600."]
  [viewport (list-of integer) (1280 720) "Width and height of the page in CSS pixels, 320–1920 by 240–1080. The review video is always 1280×720; another shape is fitted with bars."]
  [steps (list-of (enum navigate click drag type key wait-for pause run)) (navigate click drag type key wait-for pause run) "The steps a generated scene may use; see record demo-step. A script with another step is refused."]
  [assertions (list-of (enum visible text exit output)) (visible text exit output) "The assertions a generated scene may use; see record demo-expect."]
  [programs (list-of string) () "The programs a (run …) step of a generated terminal scene may start: the first word of its command must be one of these. Needed when a (show terminal …) rule exists."]
  [max-scenes integer 12 "At most this many scenes are authored and recorded per video, newest runs first, 1–100; further runs become notes that say so."]
  [focus (list-of string) () "Sentences for the demo-author about this repository's demo: what the demo data holds, which routes exist, where the browser tests are."])

(define-record demo-rule #:positional (kind)
  "(show KIND #:paths (GLOB …) #:classes (CLASS …) #:hint \"…\"): a rule of (demo …). A run whose changed paths match one of #:paths (and whose class is one of #:classes, when given) gets a scene of KIND. Rules are tried in the order written; the first that matches wins; a run no rule matches gets a note."
  [kind (enum browser terminal note) #:required "browser: a real video of the page in Chrome or Chromium; terminal: commands run for real, shown as a terminal recording (also the way to show a test's output); note: a title card with one sentence, nothing recorded and no agent asked."]
  [paths (list-of string) () "Globs over the run's changed paths, relative, as in (testing … #:escalate (paths …)); empty: any path."]
  [classes (list-of (enum chore bug feature patch)) () "Work classes; empty: any class."]
  [hint string "" "One sentence for the demo-author about scenes of this rule, e.g. which command shows such a change."])

(define-record demo-scene
  "(scene NAME #:source (run|pr \"…\") #:kind browser|terminal|note #:shows \"…\" … (steps …) (expect …)): a pinned, hand-written scene for one run or pull request; it is used instead of a generated one. The exception: write a rule, not scenes."
  [kind (enum browser terminal note) #:required "browser: a real video of the page in Chrome or Chromium; terminal: commands run for real, shown as a terminal recording; note: a title card with #:note, nothing recorded."]
  [shows string #:required "The title card and chapter name: one line of at most 64 characters."]
  [source (record demo-source) #:required "The run or pull request the scene is pinned to: (run \"ID\") or (pr \"N\")."]
  [note string "" "note: the sentence under the title, one line of at most 90 characters."])

(define-record demo-source #:positional (by ref)
  "The run or pull request a pinned scene is for: (run \"ID\") = the run with the id ID (8 hexadecimal characters); (pr \"N\") = the pull request number N (digits)."
  [by (enum run pr) #:required "run or pr."]
  [ref string #:required "The run id or the pull request number, in double quotes."])

(define-record demo-step
  "A step of a scene script (generated by the demo-author as JSON `{\"do\": …}`, or written in a pinned scene's (steps …)). browser: (navigate \"PATH\"), (click \"SELECTOR\"), (drag \"SELECTOR\" ((X Y) (X Y) …)), (type \"SELECTOR\" \"TEXT\"), (key \"NAME\"), (wait-for #:selector \"S\") or (wait-for #:text \"T\"), (pause SECONDS). terminal: (run \"COMMAND\"). Every step takes #:caption; a caption stays until the next one."
  [selector string "" "click, drag, type, wait-for: a CSS selector."]
  [text string "" "navigate: a path or fragment appended to #:url, or a full loopback URL; type: the text typed; key: the key name, e.g. Enter or Control+a; wait-for: text that must appear; run: the command, one program with its arguments, no shell operators."]
  [points (list-of (list-of integer)) () "drag: at least two (X Y) points in CSS pixels from the element's top-left corner; the mouse is pressed at the first, moves through each and is released at the last."]
  [seconds decimal 0 "pause: how long, above 0 and at most 30."]
  [timeout integer 15 "wait-for: seconds to wait, 1–300."]
  [exit integer 0 "run: the exit code the command must end with."]
  [caption string "" "One line of at most 90 characters shown at the bottom from this step on."])

(define-record demo-expect
  "An assertion of a scene script (generated by the demo-author as JSON `{\"that\": …}`, or written in a pinned scene's (expect …)), checked after its steps; a scene with a failed assertion records nothing. browser: (visible \"SELECTOR\"), (text \"TEXT\"). terminal: (exit N) for the last command, (output \"TEXT\") for the scene's whole output."
  [selector string "" "visible: a CSS selector that must match a visible element."]
  [text string "" "text, output: words that must be present."]
  [code integer 0 "exit: the exit code."])

;; ---------------------------------------------------------------------------------------
;; Derived lists and the semantic rules the compiler enforces (also printed in the reference)
;; ---------------------------------------------------------------------------------------

(define (enum-values record-name wanted)
  (define f (findf (lambda (f) (eq? (field-name f) wanted))
                   (record-fields (find-record record-name))))
  (cdr (field-type f)))

;; Templates shipped in kit/templates/commands and kit/templates/hops.
(define kit-command-templates (enum-values 'command 'template))
(define kit-hop-templates (enum-values 'hop 'template))
(define artefact-types (map kind-name (family-kinds (find-family 'artefact))))

;; Families that hold exactly one option (emitted as an object, not an array).
(define singleton-families '(layer forge storage voice concurrency dashboard budget stand-in cycle placement))

;; Placeholders a stage #:branch may contain.
(define delivery-placeholders '("{cycle}" "{version}" "{date}"))

;; Placeholders a promotion #:tag may contain.
(define promotion-placeholders '("{version}" "{cycle}" "{date}"))

;; ---------------------------------------------------------------------------------------
;; Delivery presets: (delivery PRESET #:param value …) stands for (stage …) and (cycle …) clauses
;; ---------------------------------------------------------------------------------------

(define all-classes '(feature bug chore patch))
(define (sym x) (if (string? x) (string->symbol x) x))
(define (syms xs) (map sym xs))
(define (final-stage p) `(stage main #:branch ,(hash-ref p 'main) #:accepts () #:agents-may-merge #f))

(define-preset delivery trunk
  "Trunk-based: every change goes straight into the main branch (through a pull request where a forge exists)."
  #:expand (lambda (p) (list `(stage main #:branch ,(hash-ref p 'main) #:entry ,(sym (hash-ref p 'entry)))))
  [main string "main" "The main branch; equals (codebase #:default-branch …)."]
  [entry (enum merge squash rebase fast-forward) squash "How a change enters the main branch."])

(define-preset delivery sprint
  "Sprints: work collects in a branch per sprint (sprint/{cycle}); a person accepts the sprint into main. Agents never merge into main."
  #:expand (lambda (p)
             (list `(cycle sprint #:stage sprint #:length-days ,(hash-ref p 'lengthDays) #:name ,(hash-ref p 'name))
                   `(stage sprint #:branch "sprint/{cycle}" #:from main #:accepts ,(syms (hash-ref p 'accepts)) #:entry merge)
                   (final-stage p)))
  [main string "main" "The main branch; equals (codebase #:default-branch …)."]
  [length-days integer 14 "Days per sprint."]
  [name string "{year}-s{week}" "Name of a sprint (see (cycle sprint …) #:name)."]
  [accepts (list-of (enum chore bug feature patch)) (feature bug chore patch) "Work classes that go into the sprint."])

(define-preset delivery gitflow
  "Gitflow: work collects in develop; a release branch per version is cut from develop and merged into main by a person; hotfix branches are cut from main and take the bugs a workflow delivers there (#:deliver-to hotfix). Agents only merge into develop."
  #:expand (lambda (p)
             (list `(cycle release #:stage release #:name "{version}")
                   `(stage develop #:branch ,(hash-ref p 'develop) #:from main #:accepts ,all-classes #:entry merge)
                   `(stage release #:branch "release/{version}" #:from develop #:into main #:accepts () #:agents-may-merge #f)
                   `(stage hotfix #:branch "hotfix/{date}" #:from main #:into main #:accepts (bug) #:agents-may-merge #f)
                   (final-stage p)))
  [main string "main" "The main branch; equals (codebase #:default-branch …)."]
  [develop string "develop" "The integration branch work is delivered into."])

(define-preset delivery release-train
  "A release train: work collects in a train branch that leaves on a schedule (every #:length-days days) or per version (#:length-days 0); a person merges the train into main."
  #:expand (lambda (p)
             (define days (hash-ref p 'lengthDays))
             (list (if (= days 0)
                       `(cycle release #:stage train #:name ,(hash-ref p 'name))
                       `(cycle sprint #:stage train #:length-days ,days #:name ,(hash-ref p 'name)))
                   `(stage train #:branch "train/{cycle}" #:from main #:accepts ,all-classes #:entry merge)
                   (final-stage p)))
  [main string "main" "The main branch; equals (codebase #:default-branch …)."]
  [length-days integer 14 "Days per train; 0 = a versioned train (one per `al cycle start --version V`), whose #:name must contain {version}."]
  [name string "{date}" "Name of a train (see (cycle …) #:name)."])

(define-preset delivery phase-gate
  "Phase gates: work enters the first phase branch (phase/NAME); a person promotes it through each later phase and finally into main."
  #:expand (lambda (p)
             (define phases (syms (hash-ref p 'phases)))
             (append
              (for/list ([ph (in-list phases)] [i (in-naturals)])
                (define next (if (< (add1 i) (length phases)) (list-ref phases (add1 i)) 'main))
                (define branch (format "phase/~a" ph))
                (if (= i 0)
                    `(stage ,ph #:branch ,branch #:from main #:into ,next #:accepts ,all-classes)
                    `(stage ,ph #:branch ,branch #:from main #:into ,next #:accepts () #:agents-may-merge #f)))
              (list (final-stage p))))
  [main string "main" "The main branch; equals (codebase #:default-branch …)."]
  [phases (list-of symbol) (build verify accept) "Phase names in order; agents deliver into the first."])

(define semantic-rules
  '("Exactly one (codebase …) clause and at least one (adw …) clause."
    "Every name is declared before it is used anywhere: (ref X) fields must name a declared option id, command, hop, cmd, artefact or adw."
    "Option ids default to the kind name; give #:id when you declare two options of the same kind."
    "Command and hop names share one namespace; step names are unique within an ADW (after compose expansion)."
    "A (ship) step must come after a (review) step in the same ADW."
    "An ADW whose review option is `auto` with #:ship merge or deploy must contain at least one (check …) step before its (review) step, and #:require-checks must not be empty: zero-touch needs a closed loop."
    "#:ship deploy needs #:deploy-cmd on the review option or on every stage the ADW delivers to."
    "prompt-input `issue`, trigger `forge-actions`, and webhook issue events need a forge other than `none`."
    "prompt-input `voice` and trigger `voice` need a (voice …) declaration."
    "(voice kokoro …): #:max-utterance-seconds is 5–120; #:helper-agent, when given, names a declared agent; #:helper-model-set is a tier of the helper's agent (the first declared agent when #:helper-agent is empty)."
    "An ADW's environment stack has at most one option per kind; `host` cannot be combined with `worktree`; an ADW with run steps that write needs `worktree`."
    "claude-code #:permission-mode bypassPermissions is only accepted for ADWs whose environment stack contains a podman option with #:agent-inside #t (the agent itself must be sandboxed)."
    "An ADW whose review option is `auto` with #:ship merge or deploy must have a podman option in its environment stack: nothing ships untouched from an unsandboxed environment."
    "(compose ADW) inlines another ADW's steps; cycles are rejected."
    "(fan-out NAME #:adw CHILD …): CHILD is a declared ADW other than the parent, with no cycle through fan-out or compose; CHILD (after compose expansion) contains no (ship) and no (fan-out) step and has a `worktree` environment, so each candidate ends with its work committed on its own branch; #:count is 2–8 and #:max-parallel 0–#:count; the fan-out step comes before the parent's (review) and (ship) steps; the parent has a `worktree` environment."
    "A child ADW used by (fan-out …) must leave its changes committed (e.g. a final (run commit #:command commit) step): a candidate that committed nothing counts as failed."
    "(layer in-repo #:dir D): D is a relative path inside the repository (no `..`, no leading `/`), and (codebase #:root …) is the way back up from D to the repository root: \"..\" for a top-level directory, \"../..\" for D = \"tools/agentic\"."
    "An ADW with #:changes layer must use a review option of kind `human` or `agent`: a change to how agents work always passes a person."
    "(dashboard …) is declared at most once; omitted, it is (dashboard local) on 127.0.0.1:8765. A #:bind that is not a loopback address (127.x.x.x, ::1, localhost) needs #:token-env naming the environment variable that holds the access token; #:port is 1–65535 and #:poll-ms at least 100."
    "Model tiers: an agent's tiers are `base` and `heavy` (from #:model-base / #:model-heavy, which have defaults) plus every (TIER \"MODEL\") in its #:models; a tier given both ways, or twice, is an error, and `inherit` is not a tier name. Every tier a workflow can use must be declared on the agent that runs it: run steps (their #:model-set, else their command's) on the step's #:agent or the ADW's agent; check #:resolve commands and review #:patch / #:implement commands on the ADW's agent; the review command on the review option's #:agent, else the ADW's agent. The mock agent accepts every tier. #:effort is only available for claude-code and codex (codex: not `max`)."
    "#:bash-timeout-min and #:bash-default-timeout-min are 1–240 minutes. A step's value wins over the agent's, the agent's over a BASH_MAX_TIMEOUT_MS / BASH_DEFAULT_TIMEOUT_MS already in the environment, and that over the built-in default; a default longer than the maximum is cut to the maximum."
    "(budget limits …) is declared at most once; every limit given is greater than 0; #:limit-stop-percent is 0–100 (0 = off), #:on-limit wait needs a #:limit-stop-percent above 0, and #:limit-wait-minutes is at least 1."
    "(stand-in off|suggest|auto …) is declared at most once; omitted, the stand-in is off. #:may and #:never share no kind; kind auto needs a non-empty #:may; #:max-actions-per-run is 1–20 and #:max-per-hour 1–1000; #:escalate-to lists at least one of dashboard, notify, and notify needs a notifier that lists needs-human; #:model-set is a tier declared on the agent of every ADW."
    "#:may land needs a review option of kind auto with #:ship merge or deploy used by an ADW with a (ship) step; #:may promote needs declared stages; #:systemd #t needs (dashboard local)."
    "(notify …): #:to-env, #:from-env and #:smtp-url-env of `email` take the NAME of an environment variable in capitals (A–Z, 0–9, _); a value that looks like an e-mail address, a URL or a host name is rejected, because the layer file is committed. #:events lists at least one event and #:timeout is 1–60. Two notifiers of the same kind need #:id."
    "A (script …) step needs a `worktree` environment in the ADW's stack, like check and ship. #:waiting-exit codes are 1–255; #:journal is a path relative to the worktree, without `..` or a leading `/`, whose only placeholder is `{adw_id}`."
    "(include \"FILE\") splices the clauses of FILE (plain s-expressions, no #lang line; a path relative to agentic.rkt) where it stands: at the top level of (agentic-layer …), or inside (codebase …) for cmd, paths and conditional-doc clauses. Errors point into FILE. An included file cannot include another. `al adopt` writes its declarations this way."
    "Stages: names are unique; #:from and #:into name declared stages; following #:into (default #:from) from every stage reaches the one final stage (no #:from, no #:into) without a cycle; the final stage's #:branch has no placeholder and equals (codebase #:default-branch …); stage branches are unique."
    "A stage #:branch is a valid git branch name after its placeholders are filled; placeholders are {cycle}, {version} (only on the (cycle …) #:stage) and {date}."
    "(cycle sprint|release …) needs declared stages; its #:stage is a declared stage that is not the final one and whose #:branch contains {cycle} (release: {cycle} or {version}); sprint #:length-days is 1–366; #:name uses only {year} {week} {n} {date} {version}, and a release #:name contains {version}."
    "#:deliver-to names a declared stage and needs stages. Every class an ADW with a (ship) step can produce (#:classes, or all four) routes to a stage: its #:deliver-to, which must accept each of those classes, else the first declared stage that accepts the class, else the final stage. Without any stage, runs use (codebase #:default-branch …) exactly as before, and the IR has no stages, cycle or delivery key."
    "A zero-touch ADW (review auto with #:ship merge or deploy) may only deliver to stages with #:agents-may-merge #t."
    "#:entry fast-forward is rejected with every forge (github, forgejo): a pull request is merged by merge, squash or rebase."
    "(delivery PRESET #:param value …) is declared at most once and expands to (stage …) and (cycle …) clauses (see Delivery presets); a (stage NAME …) with the name of a preset's stage replaces it, another name adds a stage; a (cycle …) next to a preset that declares one is an error."
    "(promotion FROM -> TO …) needs declared stages; FROM and TO are declared stages, TO is FROM's #:into (default #:from), and each stage has at most one promotion. Every non-final stage without a declared promotion gets one with the defaults (origin \"default\")."
    "#:approval agent or auto is rejected for a promotion into a stage with #:agents-may-merge #f; #:approvers is 1–9."
    "A hotfix promotion (FROM's #:from and #:into are TO, TO is the final stage, and no other stage goes into FROM) may not use #:approval auto; without #:back-merge it is merged back into every other stage that accepts a class."
    "#:tag uses only {version} {cycle} {date} and is a valid tag name once filled; {version} needs #:version; {cycle} needs FROM to be the (cycle …) #:stage."
    "#:after items are (deploy) or (deploy ENV): TO needs a #:deploy-cmd, and ENV equals TO's #:environment-name."
    "#:requires forge-ci needs a forge other than `none`; #:forge-ci-timeout is 1–1440 minutes."
    "#:back-merge names declared stages other than FROM and TO."
    "A stage #:frozen period is \"YYYY-MM-DD..YYYY-MM-DD\" with valid dates, the first not after the second."
    "#:may-commit #t is rejected on a read-only template (review, classify, question, pull-request, branch-name, summarize): those steps never commit."
    "(host #:id ID …) is written with keywords only and may be declared several times, each with a unique #:id of lowercase letters, digits and dashes (no dots: an id is not a host name). It needs (layer in-repo …). Every name in #:units is a unit the layer declares (a cron or webhook trigger, a dashboard other than none); #:dashboard-port is 0 or 1–65535, and a non-zero port needs the dashboard unit. #:images pull needs a (registry …); #:images pull and load need a podman environment."
    "(registry …) is declared at most once. #:address-env, #:username-env and #:password-env take the NAME of an environment variable in capitals; a value that looks like a URL, an e-mail address or a host name is rejected. #:username-env and #:password-env are given both or neither."
    "(placement auto …) is declared at most once. #:hosts is not empty and has no duplicate; every name is `home` or the #:id of a declared (host …). #:max-runs-per-host is 0–64 and #:lost-after 30–3600. #:reserve names a host of #:hosts other than `home`, with at least one class. #:source-env and #:layer-source-env take the NAME of an environment variable in capitals; a value that looks like a URL, an e-mail address or a host name is rejected."
    "`home` is a reserved host id, the machine that holds the layer: (host #:id home) is rejected. Host addresses are never in the layer file; they come from AL_HOST_<ID> in the environment or `local.env`."
    "(cmd NAME \"…\" #:needs-home #t) needs no (placement …). With a placement, a workflow stays on `home` when a cmd it runs as a check or script, or that its review requires (#:require-checks), has #:needs-home #t; when it has a (script … #:waiting-exit …) step; when it changes the layer (#:changes layer); or when it has no `worktree` environment. `al explain` says which."
    "(toolchain nix …) is used by an environment with #:toolchain ID. An environment gives #:toolchain or #:packages, never both. With #:toolchain, a nix-devshell gives no #:nixpkgs and a podman gives no #:base-image and no #:nested-engine #t. A nix-devshell or home-manager gives one of the two. A toolchain lists at least one package or feature, and its #:env names are variable names. Feature agent-cli needs a workflow whose agent runs inside an environment using the toolchain (a nix-devshell, or podman with #:agent-inside #t); the agents of those workflows are claude-code, codex or mock."
    "Environment sources: a podman option takes its image from at most one of #:base-image, #:containerfile, #:devcontainer; #:target and #:context need #:containerfile; paths are relative to the repository root, without `..` or a leading `/`. A nix-devshell option needs #:packages or #:flake; #:shell needs #:flake. Only the first declared podman option may use #:containerfile or #:devcontainer and only the first nix-devshell option may use #:flake (the layer has one image and one flake). #:prepare names declared codebase cmds; an ADW whose worktree option prepares has no step named `prepare`."
    "Kinds marked planned compile but are refused by the generator."
    "A (check …) #:in names a podman or nix-devshell environment option; the check runs in the run's worktree inside it instead of the ADW's stack. A zero-touch ADW whose check runs #:in a nix-devshell option gets a warning: that check runs outside the sandbox."
    "(check …) #:max-skipped is -1 (no limit) or more."
    "(cmd … #:always #f) needs a non-empty #:covers; a #:covers entry is a path or glob relative to the repository root, without `..` and without a leading `/`."
    "(check NAME #:cmds affected …) takes no #:cmd and no #:when-affected; at least one codebase cmd must declare #:covers; the steps it stands for are named after their cmds, so those names must be free in the ADW."
    "A review with #:require affected and #:ship merge or deploy compiles with a warning: required checks no changed path touches are not run before the change ships without a person."
    "(cmd … #:targeted T): T contains {tests}, {files} or {packages} and no other {…} placeholder; `path-map` in #:select needs #:path-map, `command` needs #:select-cmd (and #:select-cmd needs `command`), `coverage` needs #:record-coverage; #:max-targeted is at least 1; #:record-coverage other than none needs #:coverage-run and #:coverage-file; #:test-root, #:coverage-file and #:path-map patterns are relative, without `..` or a leading `/`, and path-map patterns use only {name} and {dir}."
    "(testing …) is declared at most once; #:escalate items are (paths G …), (diff-lines N), (files N), (lockfile), (layer), (unmapped), (class C …); #:batch items are (every N) and (after-hours H), N and H at least 1; an item and the field it stands for are not both given; #:max-miss-percent is 0–100."
    "(cmd … #:interpreter I): I is a directory relative to the repository root (no `..`, no leading `/`) or (host-tool NAME), NAME lowercase letters, digits, `.`, `_`, `-`; #:umask is \"\" or octal like 022 or 0027; #:workers-max is 0 or at least 2; #:env names are variable names; #:data-paths entries are relative paths with at least one need; #:data-exclude contains {test} and needs #:data-paths; {excluded} in #:run needs #:data-exclude. Keywords left at their default are not in the IR."
    "Without (testing …) every check runs its full form. A zero-touch ADW (review auto with #:ship merge or deploy) whose runs can land on the final stage (no stages, or a class routed to the final stage) at a #:per-run depth other than full needs #:batch-every or #:batch-after-hours: the full suites must be proven per batch on that branch."
    "(demo …) is declared at most once and needs declared stages. A (show browser …) rule or a pinned browser scene needs #:url on 127.0.0.1 or localhost (with {port} when #:start is given) and the steps navigate and wait-for among #:steps; a (show terminal …) rule or a pinned terminal scene needs run among #:steps and at least one of #:programs. #:viewport is (WIDTH HEIGHT) within 320–1920 by 240–1080; #:ready-timeout is 1–600; #:max-scenes is 1–100; #:paths globs are relative, without `..` or a leading `/`; a #:hint and a #:focus sentence are one line."
    "A scene script, generated or pinned, has a kind, #:shows of at most 64 characters, steps and assertions: a browser scene uses navigate, click, drag, type, key, wait-for and pause and at least one of the assertions visible and text; a terminal scene uses run only (one program of #:programs with its arguments, no shell operators) and at least one of exit and output; a note has #:note of at most 90 characters and neither steps nor assertions. drag takes at least two (X Y) points of integers ≥ 0; wait-for takes exactly one of #:selector and #:text; pause is above 0 and at most 30 seconds; a caption is one line of at most 90 characters."
    "Pinned (scene NAME …) names are unique, and so are their #:source; (run \"ID\") has 8 hexadecimal characters, (pr \"N\") digits. With (demo …), every promotion carries reviewVideo: \"required\" when #:require is #t, else \"advisory\"."))

;; What each toolchain feature adds (enum order of the `features` field of (toolchain nix …));
;; printed in the reference and by `al explain`.
(define toolchain-features
  '((browser . "Chromium with fonts (DejaVu, Liberation, Noto) and the variables that make Playwright and Puppeteer use it instead of downloading a browser (CHROME_BIN, CHROME_PATH, PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH, PUPPETEER_EXECUTABLE_PATH, PUPPETEER_SKIP_DOWNLOAD, PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD, FONTCONFIG_FILE); in the sandbox image it runs with --no-sandbox, because the container is the sandbox.")
    (agent-cli . "The CLI of every agent kind whose workflows run inside an environment using the toolchain (claude for claude-code, codex for codex): the nixpkgs package when the pinned nixpkgs has a recent enough version, else the vendor's release pinned by hash.")
    (video . "ffmpeg, for recordings and keyframes.")
    (build-essentials . "A C compiler and build tools: gcc, gnumake, pkg-config.")
    (docker-cli . "The docker client (talks to a daemon you provide).")
    (podman-cli . "The podman CLI.")))

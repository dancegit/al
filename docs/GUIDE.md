# Guide: set up and use `al` on your own codebase

This guide takes you from a repository with nothing agent-specific in it to agents shipping reviewed
changes on it. Each step says what to run, what you should see, and what to do when it goes wrong.
If you have not read the [README](../README.md) yet, read "The idea" there first; it takes two minutes.

**What you will have at the end:** a folder (the *agentic layer*) holding prompts written for your
codebase, workflows that plan, build, test, review and ship, a sandbox for agents to work in, and a way
to hand them work. Your repository's own files are not changed by any of this.

## Before you start

You need:

| Tool | Why | Check |
|---|---|---|
| `git` | everything | `git --version` |
| [Racket](https://racket-lang.org) (tested with 9.x) | the layer language and compiler | `racket --version` |
| [`uv`](https://docs.astral.sh/uv/) | runs every script; no virtualenv to manage | `uv --version` |
| a coding agent CLI: Claude Code (`claude`) or Codex (`codex`) | the agent that does the work | `claude --version` |
| `podman` (optional, recommended) | containers for agents and checks | `podman --version` |
| [`gitleaks`](https://github.com/gitleaks/gitleaks) 8.19 or newer (when the layer pushes to a forge or a remote) | the privacy gate before every push; see [The privacy gate before a push](#the-privacy-gate-before-a-push) | `gitleaks version` |
| `ffmpeg` (optional) | only if you want video as proof | `ffmpeg -version` |
| `nix` (optional) | only if you want a Nix toolchain shell | `nix --version` |

al finds each of these programs in the same order everywhere: a setting that names it (`AL_RACKET`,
`AL_RACO`, `AL_UV`, `AL_GIT`, `AL_CLAUDE`, `AL_CODEX`, an absolute path), then `PATH`, then the usual
per-user install folders (`~/.nix-profile/bin`, `~/.local/state/nix/profile/bin`,
`/etc/profiles/per-user/$USER/bin`, `/nix/var/nix/profiles/default/bin`, `~/.local/bin`, `~/racket/bin`,
`/usr/local/racket/bin`, `/opt/racket/bin`). A setting is read from the environment, else from the layer's
`local.env`, `~/.config/al/<layer name>.env` or, for every layer, `~/.config/al/tools.env`:

```bash
mkdir -p ~/.config/al && echo "AL_RACKET=$HOME/racket/bin/racket" >> ~/.config/al/tools.env
```

A command whose prerequisite is missing stops before it does any work, with exit code 4 and one sentence
per missing tool (see [When al cannot find a tool](#when-al-cannot-find-a-tool-al-doctor)).

Get `al` and make the command available:

```bash
git clone <this repository> ~/tools/al
alias al=~/tools/al/tools/al          # or add ~/tools/al/tools to your PATH
al --help
```

Your codebase must be a git checkout with at least one commit. Throughout the guide it is
`~/code/myapp`; replace that with your path.

## Step 1 — Create the layer folder

```bash
al init ~/code/myapp
```

To keep the layer inside your repository instead, versioned with the code, use
`al init ~/code/myapp --in-repo`. It creates `~/code/myapp/agentic`. Every later command then takes
`~/code/myapp/agentic` where this guide writes `~/code/myapp.al`, and scripts are run from the repository
root as `uv run agentic/adws/…`. Step 14 explains what is committed and the one rule that comes with it.
`al create ~/code/myapp --in-repo` (below) runs this and the following steps in one command, with the
layer in `~/code/myapp/agentic`.

You should see the path of the new folder, `~/code/myapp.al`, containing three files (four with
`--in-repo`: a `.gitignore` as well):

- `LLM.txt`: a draft description of your codebase, made by a script from facts it can prove (manifests,
  lock files, CI config). Lines it could not establish are marked `UNVERIFIED`.
- `scout.json`: the same facts as data (commands, forge, languages, existing agent setup), without any
  absolute path, so the layer can be committed. Step 2 adds the measured commands; step 4 builds the
  author's preferences from it.
- `AL-DSL.llms.txt`: the complete reference of the layer language, for the LLM that will write your layer.

The command also prints the relative path from the layer to your codebase. You need it in step 4.

The draft records your repository's web address, without any user name or token, and the forge behind
it: `forgejo` when the repository tracks a `.forgejo/` or `.gitea/` folder (also on a self-hosted server
whose name does not say so) or the host is a Forgejo, Gitea or Codeberg one; `github` for a GitHub host;
`gitlab` for a `.gitlab-ci.yml`; `unknown` for a web address without such evidence; `none` without a
remote. `## Forge` in `LLM.txt` shows the host and the evidence that decided it.

**Steps 1 to 6 in one command.** `al create ~/code/myapp` runs the whole sequence the dashboard's Create
runs (see "Work with several repositories from the dashboard"): `init`, `scout` (step 2's measuring and
scout agent), `adopt` (a no-op when there is nothing to adopt), `author` (step 4), `gen`, `check`, and a
result card. `al adopt-all ~/code/myapp` is the same for a repository with an agent setup of its own; it
refuses one without (`use al create`). Each step prints `== STEP` first; the first that fails stops the
sequence and keeps what the steps before it wrote. `al create ~/code/myapp --choices` prints the choices
step 4 will make (with `--json`: as data) and writes nothing; `--choice KEY=VALUE` changes one (step 4).
`al create ~/code/myapp --in-repo` (and `al adopt-all ~/code/myapp --in-repo`) does the same with the
layer inside the repository, in `~/code/myapp/agentic`: its first step is `al init ~/code/myapp --in-repo`,
every later step takes `~/code/myapp/agentic`, and `al author` has the agent declare
`(layer in-repo #:dir "agentic")` and refuses a definition that does not. Nothing is committed for you:
commit `agentic/` with the code when you are satisfied.
The steps below are what it does, one at a time.

## Step 2 — Describe the codebase

The draft is not good enough to build on: it has guesses and gaps. First measure what the script found:

```bash
al scout ~/code/myapp --into ~/code/myapp.al
```

It runs each detected command once, in a throwaway worktree of your repository's `HEAD` under
`~/code/myapp.al/trees/` (removed afterwards), with a time limit (`--timeout S`, default 600 s), and
records its exit code and duration in `scout.json` and in the `LLM.txt` draft's Commands table. A command
that needs the network is not run unless you add `--network`. Your checkout is never changed:

```text
scout: running 3 detected command(s) once in a throwaway worktree (600s each at most)
  skip  install  not run: needs network (--network runs it)
  ok    build  ok  0.1s
  ok    test  ok  0.1s
```

A command that failed, timed out (`timed out after 600s`) or did not run stays `UNVERIFIED`, with the
reason; its output is in `~/code/myapp.al/agents/scout/<name>.log`. Then the same command hands
`meta/commands/scout-codebase.md` to the agent CLI (`claude`), which reads your CI files for work classes
and artefacts and completes `LLM.txt` (it runs without your personal setup, may read al's `meta/` and your
repository, run a fixed set of read-only commands, and write only in the layer folder: see step 4). A lost
API connection is retried twice. `--agent mock` skips that part. `LLM.txt` is rewritten only while it is still the
untouched draft; one you or the agent completed is kept.

To complete it by hand instead, an LLM reads your repository, and must cite a file for every command it
lists. Open your coding agent **in the `al` repository** (`cd ~/tools/al && claude`) and give it this, with your paths:

```text
Follow meta/commands/scout-codebase.md with
$1 = ~/code/myapp
$2 = ~/code/myapp.al/LLM.txt
$3 = ~/code/myapp.al/scout.json
The codebase is read-only: do not change anything in it and do not run its build.
```

Then read `LLM.txt` yourself. It is the one document everything else depends on, and it is short. Check:

- **Commands:** is each one what you actually run? Is anything missing (a type checker, an end-to-end suite)?
  A repository with several suites gets one row per suite, with names of your choosing (`test-unit`,
  `test-api`). The names in the template are suggestions.
- **Protected paths:** CI config, migrations, lock files, licence, security-sensitive code. Add what the agent missed.
- **Conventions:** the rules you would tell a new colleague. One line each. Rules that are written in
  no file are yours to add; say so under Evidence ("stated by the maintainer"), and consider putting
  them in a CONTRIBUTING file so the next scout finds them.
- **`UNVERIFIED` lines:** fill in what you know. Leaving a duration unknown is fine.

**If your repository already has an agent setup** (a `CLAUDE.md` or `AGENTS.md`, prompts under
`.claude/commands/`, an `adws/` folder, agent steps in CI), `LLM.txt` has an `## Existing agent setup`
table listing it. Check its "in use?" column, then bring it into the layer:

```bash
al adopt ~/code/myapp.al --app ~/code/myapp --dry-run     # shows what it would do, changes nothing
al adopt ~/code/myapp.al --app ~/code/myapp --dry-run --diff   # … and the unified diff of every file it would write
al adopt ~/code/myapp.al --app ~/code/myapp
```

Rule files become documents every agent must read; your prompts become commands of the layer, as they
are; your workflow scripts become proposed workflows that a person reviews. It never changes your
repository. Read `adopted/REPORT.md`, especially "For a person to decide": where an existing rule
contradicts a built-in prompt, it shows both texts and leaves the choice to you. Run it before step 4, as
`al create` does: `al author` then tells the agent to include what was adopted. A repository with nothing
to adopt gets one line and no `adopted/` folder:

```text
nothing to adopt: no existing agent setup found in /home/you/code/myapp
```

**If your `adws/` (or `adw/`) scripts form a hand-built suite** (at least two of them import the same
package beside them, such as `adws/adw_modules/`), `LLM.txt` adds an `### Existing ADW suite` section
inside `## Existing agent setup`. It describes the suite as one unit: the shared runtime package and its
guards, the entry script and its subcommands, where the suite keeps its own run journal (and which
files it writes there), its model routing, wrappers and systemd units, and per script its title, usage
lines, options (`--adw-id`, `--resume`, `--no-wait`), numbered steps (code or LLM), the prompts it runs
(resolved to `.claude/commands/` files, or listed as unresolved), their schemas and its exit codes.
Each fact says how it was found (file, ast, docstring, comment, text scan, or "inferred from
prose"); what could not be found is listed under "unknown". Scout only reads the files: nothing is
imported or run. `al scout --json` has the same data under `existing_adw_suite`.

`al adopt` then proposes one runnable workflow per subcommand of the entry script (and one per
script no subcommand reaches), for example `legacy-adw-orbit-watch` for `adws/adw_orbit.py watch`.
Prompts that only the suite's own runtime reads stay where they are instead of being copied. The
report gains "Run an existing workflow" (the exact command, the resume command and what a person must
decide) and "Model routing" (the suite's tiers beside the layer's; al does not change them).

**`## Environment`** says what your repository already declares about where it runs, read from tracked
files and never executed: a flake's dev shells, `shell.nix` or devenv, a Containerfile's stages, a dev
container, compose services, versions in `.tool-versions`, `mise.toml`, `.nvmrc`, `.python-version`,
`rust-toolchain`, `pyproject.toml`, `package.json` and `go.mod`, lockfiles, browser test dependencies, the
packages and services your CI installs, and the variables a run needs (names only). Where two files
disagree it lists a conflict. It ends with a proposed declaration, every line citing its file:

```racket
(cmd prepare-deps "bun install --frozen-lockfile" #:description "dependencies resolve") ; from bun.lock

(environment worktree #:prepare (prepare-deps)) ; from bun.lock
(environment nix-devshell #:flake "." #:shell "default" #:browser #t) ; from flake.nix:14, package.json
```

The first line goes inside `(codebase …)`, the others at the top level. Check the conflicts: each
`;; conflict:` line is a decision for you (which Node version does the run use?). `al scout --json` has
the same data under `environment`.

*If it goes wrong:* the agent invents a command. Delete the row. A command that is not written down in
your repository does not belong in `LLM.txt`.

## Step 3 — Decide how you want agents to work

Every workflow answers four questions. Decide your answers in plain words; you do not need to know the syntax.

| Question | Common answers | Say this |
|---|---|---|
| Where does work come from? | a text file of tasks · issues on GitHub or Forgejo · the command line · spec files · voice | "tasks from a text file" |
| What starts a run? | you, by hand · a poller · a webhook · the forge's CI | "a poller" |
| Where does the agent work? | a private copy of the repo · plus a container · plus a Nix shell | "in a container" |
| Who decides it is done? | you, via a pull request · an agent reviews and you merge · automatic, under hard rules | "I review a pull request" |

**Start conservative:** tasks from a text file or the command line, a container, and you reviewing a
pull request (or a branch, if you have no forge). You can loosen it later, one step at a time.

One exception to "a container": if your tests themselves start containers or drive a browser, run the
checks on your machine first. A container in which those tests are skipped proves less.

## Step 4 — Have the layer written

In the same agent session (still in the `al` repository):

```text
Follow meta/commands/author-layer.md with
$1 = ~/code/myapp.al/LLM.txt
$2 = ~/code/myapp.al/agentic.rkt
$3 = Preferences: tasks from a text file and the command line; started by hand or by a poller;
     agents work in a git worktree inside a podman container; a human reviews; no forge.
     The codebase root, relative to the layer folder, is ../myapp
```

If the layer is in your repository, the last line of the preferences is instead
`The layer is in the repository: (codebase #:root "..") and (layer in-repo #:dir "agentic")`.

The agent writes `agentic.rkt` and compiles it. If the compiler rejects it, the error names the line and
lists the valid choices, and the agent fixes it. When it reports success, check for yourself:

```bash
al compile ~/code/myapp.al > /dev/null && echo "compiles"
```

`al author ~/code/myapp.al` does the same hand-off with the agent CLI (`claude`): it gives the agent
`meta/commands/author-layer.md` (inlined, with the layer's own `AL-DSL.llms.txt`) and the layer's
`LLM.txt`, then compiles what it wrote. The preferences come from the facts in `scout.json`, not from a
fixed sentence: the forge the remote and CI folders show (with `#:host` and `#:repo`), issues as input
and webhook and manual triggers when there is a forge (a task list, cron and manual without one), podman
when it is found on this machine, the delivery preset the history shows. These choices win over the
decision table of `author-layer.md`. Every choice the facts are silent on falls back to a default, and
`al author` names each one:

```text
default: environment = worktree (facts are silent)
default: review = human (facts are silent)
default: delivery = none (facts are silent)
set FORGEJO_TOKEN in the environment (or /home/you/code/myapp.al/local.env) before a run talks to the forge; al never reads or stores it
```

A token is never read: the forge clause names the variable (`FORGEJO_TOKEN`, `GITHUB_TOKEN`) that will
hold it. A run looks that variable up like every other private value: a non-empty value in the
environment, then the layer's `local.env`, then `~/.config/al/<layer name>.env` (with GitHub, `gh auth`
after those); the value stays in the forge client and is never passed to agents, checks or containers.
A GitLab repository gets `(forge none)` with the reason (GitLab is planned in the language).
`--choice KEY=VALUE` (repeatable) changes one choice: `forge` (none, github, forgejo), `host`, `repo`,
`input` (tasklist, issue), `trigger` and `environment` (comma-separated lists), `review` (human, agent),
`delivery` (a preset, or none); an unknown key or value stops it with the list of what is allowed. Each
decision, with its fact or its default, is written to `agents/author/choices.json`, and the whole prompt
to `agents/author/prompt.txt`. `--preferences "…"` replaces the preferences with your own text. It never
overwrites an existing `agentic.rkt`.

The agents al starts (the scout agent of step 2, the author, and the workflow `al improve` runs) work
without your account's personal setup: no user settings, hooks, `CLAUDE.md`, plugins or MCP servers (a
clean `CLAUDE_CONFIG_DIR` that holds only a link to your credentials file, `--setting-sources project`,
`--strict-mcp-config`), and the scout and author agents may edit and write only inside the layer folder.
They may read al's `meta/` folder and the application (`--add-dir`) and run these read-only commands
without being asked: `git -C APP status|ls-files|remote|log|symbolic-ref|diff|rev-parse|show` (`remote`
and `symbolic-ref` in their reading forms only), `cat`, `ls`, `head`, `tail`, `wc`, `rg` and `echo`
(not `--output` of git, nor `--pre` or `--hostname-bin` of `rg`: they write a file or start a program); the
author also `al compile`. Anything else is refused. When the API connection is lost mid-response
(`connection_failed`), the step is retried twice: by resuming the session, else by running it again;
each retry is one `retry N of 2: …` line in its output.
To give them your personal setup back, set `AL_AGENT_PERSONAL=1` in the environment,
`~/code/myapp.al/local.env` or `~/.config/al/tools.env`; the write limit stays. Any other agent al starts
in the future gets the same isolation (`agent_isolation` in `tools/al_tools.py`). It does not keep out
project-level `CLAUDE.md` files in the folders above the layer. It checks first that `racket` and the agent CLI are there, so a
missing one costs no agent time. `al author ~/code/myapp.al --accept-existing` takes an `agentic.rkt` that
is already there (say, one an earlier attempt wrote before the compiler could be found) when it compiles,
and asks no agent; one that does not compile is reported with the repair hint below.

While the agent works, `al author` prints one line per message, tool call and error (`  · read LLM.txt`,
`  ! Bash failed`, `  = 14 turns, 3m 04s, $0.42`), never the hooks' output, and at the end the agent's
report once, followed by its **Decisions** and **Left out and why** lists. `al author … --raw` prints
Claude Code's event stream itself, line by line. A dashboard job runs the author step (and the scout step) with `--raw` and
shows the same condensed view on its page ("Work with several repositories from the dashboard" below).

*If it goes wrong:* the error is always of the form `agentic.rkt:LINE:COL: … expected one of: …` or
`… is not a declared …; declared: …`. Give it to the agent with
`Follow meta/commands/repair-layer.md with $1 = ~/code/myapp.al/agentic.rkt  $2 = <the error text>`.

## Step 5 — Read what was written

```bash
al explain ~/code/myapp.al
```

This prints the layer back in plain language, block by block: the commands, where work comes from,
where agents work, who decides, and each workflow's steps. It includes the defaults the author did not
write down. If a sentence there is not what you want, that is the block to change in `agentic.rkt`.
In a terminal, on a generated layer with an auto review option, it ends with `Ship without review, on
this machine` and one line per option: the diff limit that applies here and where it comes from (see
"The ship-without-review limit" under "Choose models and limit spending"). Those lines are never
part of the document below.
For a document and an animation: `al explain ~/code/myapp.al --md layer.md --gif layer.gif`.
The document's first paragraph also names what the kit adds to every layer (`The kit adds 5 more a
person or a run can start: integrate, assign, promote, improve and decider.`), and its section **Kit workflows
(every layer gets them; not declared in the definition)** has one line per entry: what it is for, the
command that starts it, its setting and whether it is on. With stages declared, `promote` is one entry
per promotion (`promote-sprint-main`).
The seven example layers are explained this way in [`docs/layers`](layers/README.md).

## Step 6 — Generate the layer

```bash
al gen ~/code/myapp.al
```

You should see `generated N files`. The folder now contains:

```
commands/   the prompts, with your commands, paths and rules filled in
hops/       prompts that take a plan or another prompt as input
adws/       one runnable script per workflow, plus triggers
env/        the container recipe and the Nix file (only if you chose a container or Nix)
tasks.md    the task list (if you chose it)
README.md   a table of your workflows and how to run them
```

Also: `experts/` (if you declared any), `templates/` (your own prompt templates, step 14),
`agentic-layer.json` (the compiled definition), `conditional_docs.md` (generated from the documents you
told agents to read), and a live dashboard under `adws/`.

Open one prompt, for example `commands/plan-chore.md`, and read it as if you were the agent. It should
mention your real commands and paths. If it reads as generic, your `LLM.txt` conventions were thin; add
them and repeat steps 4 to 6.

### Reuse the environment the repository already describes

If your repository already has a flake dev shell, a Containerfile or a dev container, the layer uses it
instead of a retyped copy (the proposal in `LLM.txt` does this for you):

| You have | Declare | What `al gen` writes |
|---|---|---|
| `flake.nix` with `devShells` | `(environment nix-devshell #:flake "." #:shell "default")` | `env/flake.nix`, which wraps your dev shell (`inputsFrom`) and adds only `#:packages` and `#:browser` |
| a `Containerfile` / `Dockerfile` | `(environment podman #:containerfile "Containerfile" #:target "dev" #:context ".")` | a thin `env/Containerfile` on top of your image: the run user's home, `#:packages`, `#:setup`, a browser, the agent CLI when it runs inside; the entrypoint is reset |
| `.devcontainer/devcontainer.json` | `(environment podman #:devcontainer ".devcontainer/devcontainer.json")` | the same thin layer on its `image` or `build`; known features as packages, `containerEnv`, `forwardPorts` as published ports, `postCreateCommand` as the prepare step |

Your files are read from the default branch and never edited. Each run builds your Containerfile from
its own worktree (`localhost/al-<layer>-base`) when it changed, and the thin layer on top as
`al-<layer>:<recipe hash>`. That hash also covers your Containerfile and its context on the default
branch (or the dev container's image), so a change there gives a new image at the next run; old ones
are pruned by `al sandbox LAYER prune`. A flake is refreshed at the start of every run, so a run uses the
default branch as it is then. `env/SOURCE.md` says what was reused and what was not (dev container
feature versions, `remoteUser`, `mounts`, `runArgs`, lifecycle commands other than `postCreateCommand`,
`customizations`); `al gen` prints the same as `note:` lines. A dev container made of compose services is
refused: use `#:containerfile` with its Dockerfile, or `#:base-image`. Compose services are proposed as
`(service container …)` declarations; al never starts them from your compose file.

Dependency installs get a place of their own: `(environment worktree #:prepare (install))` runs the
`install` cmd once per run, after the worktree exists and before the first step, in the run's environment
(a container's caches are mounted). The dashboard shows it as a `setup` step; if it fails, the run ends
at once with its output. `#:browser #t` on a nix-devshell or podman option adds a headless Chromium and
sets `AL_BROWSER` and `CHROME_BIN`.

Limits: `al sandbox LAYER build` and `push` need the base image a run or `al verify LAYER` built first
(they say so when it is missing); the flake wrapper carries your shell's inputs and `shellHook` but not plain attributes set
on the shell derivation.


A plan written by one of the plan prompts has six sections: `What is asked and why`, `What exists today`,
`The change, step by step`, `How it is proven` (its `Commands` and its `Checkable results`, which a
promotion shows as the change's acceptance criteria), `What could go wrong` and `What is left out`
(where a `REQUIRES HUMAN` line goes). A patch plan has four of them. Plans written in the earlier layout
(`Step by Step Tasks`, `Acceptance Criteria`, …) are still read.

## Step 7 — Prove the commands are true

The compiler proves the layer is consistent. It cannot know whether `make test` really works in the
container the layer describes. This step can:

```bash
al verify ~/code/myapp.al              # every command, on a clean throwaway copy, in the layer's environment
al verify ~/code/myapp.al --cmd test   # one command
al verify ~/code/myapp.al --workflow sdlc   # only in the environment stack of workflow sdlc
```

Workflows can run in different environments (one on the host's worktree, another in a container). By
default every distinct environment stack is verified once, on its own clean copy, and with more than one
each result line ends with the stack it ran in (`ok    test  exit 0  3.1s  [worktree → box]`).

The clean copy is made from your default branch (`#:default-branch` in `agentic.rkt`, `main` unless you
say otherwise), not from whatever you have checked out. Commit and merge what you want checked first.

Expect the first run to be slow: it builds the container image and downloads your dependencies.
You should end with `verify: N/N ok`. Do not skip this step. On the example repositories it found
mistakes in layers that compiled perfectly.

Just before that line verify says what the layer's checks declare to cover (see "Run only the
checks a change needs" under Step 12). A layer that declares nothing prints one line:

```text
coverage: no check declares #:covers, so every check runs for every change
verify: 1/1 ok; report ~/code/myapp.al/agents/verify/report.json
```

One that does lists the checks without a declaration and the source paths (`(paths #:source …)`) no
check covers, or says that nothing is left over:

```text
coverage: 1 check declares no #:covers and runs for every change: lint
coverage: source path lib is covered by no check: a change there runs every check
```

```text
coverage: every check declares #:covers and every source path is covered
```

These lines never change the exit code, and with `--json` they go to standard error.

*If it goes wrong:*

| Symptom | Usual cause | Fix |
|---|---|---|
| `command not found` in the container | the image lacks a tool | with a toolchain, add its nixpkgs name to the toolchain's `#:packages` or use a `#:features` bundle; without one, add it to the podman option's `#:packages` or `#:setup` in `agentic.rkt`; then `al gen`; `al sandbox LAYER doctor` lists every missing tool at once |
| cannot write to `.git`, or `git submodule` fails | the container sees your repository's git data read-only, by design | change the command so it does not need to write there |
| a test cannot bind a port that is busy on your machine | it ran on the host | run checks in a container: each run has its own network |
| needs the network but has none | the podman option has `#:network none` | remove it, or add a `#:caches` entry and warm the cache |
| Nix takes minutes or stalls | fetching nixpkgs | set `#:nixpkgs` to a local or pinned flake reference |
| a command from your README fails on the clean copy although it works for you | your checkout has files the clean copy lacks (build output, caches), or the documented command was never run as written | find the command that works, put it in `LLM.txt` with its citation, and correct the document |
| a command passes one time and fails the next | a test that depends on timing | do not use it as a check: an agent would be sent to "fix" it. Declare a deterministic variant, and fix the test |
| headless Chromium crashes with SIGTRAP / coredumps from a run's container | `/dev/shm` too small for the renderers (podman's default is 64 MB) | al gives the run's container 1 GB; if a suite still needs more, raise it with `#:shm-size "2g"` on the podman option, then `al gen`; a browser started by a path of its own can also take `--disable-dev-shm-usage` (the image's chromium wrapper already does) |

### The container: `al sandbox`

With a podman environment, the layer's image is named after its recipe: `al-<layer>:<hash>`, where the
hash covers the generated `env/Containerfile`, the files it copies and the base image. Change a package
or a `#:setup` line, run `al gen`, and the next run builds the new image by itself; with no change
nothing is built. Every run also checks its container before its first step (the *preflight*) and stops
at once, with a table of what is missing, instead of an hour later inside a step. `al sandbox` does the
same on demand.

Every generated image sets `HOME=/tmp/home` and `ANDROID_USER_HOME=/tmp/home/.android`. Under podman's
keep-id the JVM's `user.home` is the worktree, so without the second one Gradle and the Android plugin
write `debug.keystore`, `analytics.settings` and a cache into `<worktree>/.android/`. A value from the
toolchain's `#:env`, a dev container's `containerEnv` or the base image wins over this default. As a
second line of defence a top-level `.android/` is never committed: like `.al-proof/` it gets its own `*`
`.gitignore` before the commit step, and like copyFiles it is unstaged from every commit the runtime makes.

For a small layer named `notes` (a podman option `box`, a `test` command that needs pytest):

```text
$ al sandbox notes.al status
box  recipe f79af0fccebd  not built         -     -  al-notes:f79af0fccebd

$ al sandbox notes.al build
[sandbox] building al-notes:f79af0fccebd (recipe f79af0fccebd)
STEP 1/5: FROM docker.io/library/python:3.12-slim
STEP 2/5: RUN apt-get update && apt-get install -y --no-install-recommends git curl
...
built al-notes:f79af0fccebd in 0s, 312 MB

$ al sandbox notes.al doctor
doctor: workflow change, stack worktree → box, image al-notes:f79af0fccebd
check        | result | detail                                    | fix
command:test | miss   | pytest not found on PATH                  | add the package that provides `pytest` to (environment podman #:id box #:packages …) or #:setup, or change (cmd test …)
command:lint | ok     | /usr/local/bin/ruff                       |
git          | ok     | rev-parse and status work in the worktree |
init         | ok     | catatonit                                 |
cache:uv     | ok     | /caches/uv is writable                    |
disk         | ok     | 41210 MB free                             |
agent        | ok     | /usr/local/bin/claude (on this machine)   |
image        | ok     | al-notes:f79af0fccebd, 312 MB             |
doctor: 7 ok, 1 missed, 0 skipped
```

- `status` — the recipe hash and image of every podman environment (they share one image), and the
  old images, marked `(in use)` while a run or a container still uses them.
- `doctor [--env ID] [--workflow NAME]` — starts a throwaway container exactly as a run starts it (same
  mounts, sidecars, init) on a clean copy of your default branch, checks what the workflow needs (each
  command's program, the agent CLI and its credential when the agent runs inside, git, caches, disk, a
  browser when the workflow collects screenshots or videos, the sidecars) and exits 1 if anything is
  missing. Credential values are never printed. Before its last line (`doctor: N ok, N missed, N skipped`)
  it prints the same `coverage:` lines as `al verify` (checks without `#:covers`, source paths no check
  covers); they do not change the exit code. Cache volumes (`al-cache-<name>`, the `cache:` rows) are
  mounted without `:U`: preflight checks the owner of each volume's top directory and fixes it once, and
  prunes the uv cache at most once a day when it is larger than `AL_CACHE_MAX_GB` (default 20, `0` =
  never) and no run holds its lock.
- `shell [--env ID]` — a shell in such a container, to try a command the way a run would; the copy and
  the container are removed when you leave it.
- `build [--no-cache]` — build now, with the output as it happens (otherwise the next run does it).
  `--no-cache` also picks up a newer base image under the same tag.
- `update` — with a toolchain: re-pin nixpkgs in `env/flake.lock` and show what changed (see
  [Choose where the tools come from](#choose-where-the-tools-come-from)).
- `prune` — remove every old image nothing uses. Runs keep the two newest old images and remove those
  older than 14 days by themselves. `prune --tests` also removes the containers and images al's own test
  suites left behind (those labelled `al.test`; see `tests/README.md`), printing `removed <ref>` for each
  and `pruned N test leftover(s)`; it never removes an unlabelled image or this layer's current image.

Each run's own container gets a 1 GB `/dev/shm` (a tmpfs, which counts against `#:memory` only for what
is written to it), instead of podman's 64 MB default that makes headless Chromium renderers crash.
Sidecar services keep podman's default. Override it on the podman option:
`(environment podman #:id box … #:shm-size "2g")`.

A workflow that collects no screenshots does not need a browser; one whose environment has no sidecars
skips that check. To turn the browser or sidecar check off for an environment anyway, give the podman
option a `preflight` list without it (see `docs/DESIGN.md`, "Sandbox image").

**Pinned agent CLIs.** An agent-inside image gets its agent CLIs (claude, and the agent switch's grok
and pi with the Node.js pi needs) from one table in `tools/al`, `CLI_PINS`: per CLI the version, the URL
of the versioned artefact and its sha256 per architecture. Each install line downloads that artefact,
checks its sha256 before anything runs or unpacks it, installs it and checks `--version`; a wrong sum,
a failed download, an unknown architecture or a wrong version fails the image build with an `al:` error
naming the pin. To raise a pin, edit its one entry (the new version and its sums from the vendor's
manifest or `SHASUMS256.txt`) and run `tools/al gen`. A CLI that only ships an install script would be
pinned the same way: the script's sha256, then its `--version`. A layer overrides a pin with its own
`#:setup` line that installs the CLI: that line replaces the kit's.

The compiler also warns (`warning: …` from `al compile`, `al gen` and `al check`) about declarations that
have no effect: an environment no workflow uses, `#:credentials` without `#:agent-inside #t`,
`#:publish`/`#:services` with `#:scope command`, and a nix dev shell whose packages the container of the
same workflow does not provide.

## Step 8 — Check, then rehearse for free

```bash
al check ~/code/myapp.al                      # the layer is complete; your own uncommitted work is only noted
cd ~/code/myapp.al
uv run adws/adw_plan-build.py "Add a note to the README about running the tests" --dry-run
```

`--dry-run` uses a stand-in instead of a real agent: no model is called and nothing is charged. You
should see each step start and pass, ending with `status: passed`. It proves the plumbing: the private
copy of your repository is created, the steps run in order, state and logs land in `agents/<run id>/`.
The workflow names are in the layer's `README.md`; yours may differ from `plan-build`.

## Watch the work

Every generated layer comes with a live dashboard. Start it before your first real run and leave it open:

```bash
cd ~/code/myapp.al
uv run adws/dashboard.py --open            # http://127.0.0.1:8765/
```

It shows what is running now, each workflow as a graph that colours in as steps finish, where the time
and the money went, and every agent step's transcript in readable form, with filters and search. A
check's log can be read while the check is still running. A run whose process was killed is shown as
"died", which is different from "failed". The page cannot stop or change a run. It makes three changes,
all guarded: the Models panel (see [Choose models and limit spending](#choose-models-and-limit-spending))
changes the layer's local model setting, the Layers view starts work (see
[Start work](#start-work-from-the-dashboard-or-the-command-line)), and a run page can settle a finished
run (see the next section). Start it with `--read-only` to turn them all off, or `--no-start` to turn off
starting only. On a terminal, `al status LAYER` lists the live runs: the step each is in, what it does,
and which run it waits for.

The Now view also has a **Stand-in** panel per layer. There you switch on a stand-in that proposes,
or takes, the routine decisions a stopped run waits on you for, see what it did in its live log, and
pause it; a run that waits on its proposal shows **Go ahead**, **Yes, with this change** and **No, I
decide** (see [Let a stand-in decide when a run stops](#let-a-stand-in-decide-when-a-run-stops)).
The header shows two counts on the Runs link: how many runs need you, and how many items the
stand-in handled today.

A run's **Documents** tab lists the plan, `PR.md`, review reports and patch plans and other text the run
wrote, as soon as each exists, with the step that produced it. **View** shows it in the page (Markdown
rendered, or raw), **Download** saves the file, **Download all** saves them as one zip. To get the plan
while the run is still building: open the run, then Documents, then **Download** next to the plan (or
open the `plan-feature` step and follow its document link).

To watch several codebases at once: `al dashboard ~/code` (finds every layer under that folder;
`al dashboard ~/code --read-only` for a page that changes nothing).
`al dashboard ~/code --password-file ~/.config/al/dashboard.pw` puts a login in front of it (see the
dashboard's README, Access). To run it in its own locked-down
container, declare `(dashboard podman)` in `agentic.rkt`; to turn it off, `(dashboard none)`. It listens
on your own machine only; exposing it elsewhere requires naming a token variable with `#:token-env`.

## Settle what is done: `al runs` and `al settle`

The dashboard's **Runs** view opens on **Needs you**: only the runs that still need someone, each with
why and what to do next. The "N need you" in its header, and the count on the Runs link, are that list.
A run leaves it when its work is done, even when nobody told al:

- **Landed.** A handed-over run whose work is on its target branch: its branch was merged, squash-merged,
  or brought in with other changes (every file it changed is the same on the target). The dashboard
  works this out from git, read only and without fetching, and says how ("landed in 1a2b3c4 (patch-id)").
  If you merged on the forge and have not fetched, `al runs … --forge` asks the forge as well.
- **Landed by an integration.** A handed-over run that could not merge and that an agent brought onto
  its target with `al integrate` ("landed by 1b71fb25 (integration)", with a link to that run; see
  "Resolve with an agent" below).
- **Superseded.** A later run that landed and named the run's branch or id in its request, or contains its
  branch, settles it as "superseded by" that run.
- **Replaced.** A failure that was started again ("Start again" on the run page, **Start all again** on
  a group of failures with the same cause, `al run … --replaces OLD`, or the task reopened in a task list
  or issue) reads "replaced by" the new run.
- **Settled by you.** Anything else you decide needs nothing more: the run page's **Settle this run**
  card, or `al settle`.
- **Shipped.** A run whose work is on a pull request or a branch that is not merged yet (**Approve &
  ship**, or `al settle … --as shipped --by PR-URL`). It leaves Needs you, is listed under Settled as
  "shipped (…)", and moves to Landed by itself once git shows its work on the target.

The chips **Running**, **Landed**, **Settled** and **All** show the rest, each with what landed or settled
it. Nothing is deleted. The same list in a terminal:

```bash
$ al runs orchard.al
6 need you (5 running, 8 landed, 7 settled; --view all for every run)
a0000001  waiting      plan-build      Order new rootstock once the budget i…  waiting at approve
          → uv run adws/adw_plan-build.py --resume --adw-id a0000001; or: al assign orchard.al a0000001
b000000e  handed-over  plan-build      Track the fig trees, part 14            review-rejected
          → review PR #7; or: al assign orchard.al b000000e
b000000d  handed-over  plan-build      Track the medlar trees, part 13         review-rejected
          → merge al/b000000d into main, or al settle orchard.al b000000d --as …; or: al assign orchard.al b000000d
b000000c  handed-over  plan-build      Track the quince trees, part 12         review-rejected
          → merge al/b000000c into main, or al settle orchard.al b000000c --as …; or: al assign orchard.al b000000c
b000000b  handed-over  plan-build      Track the cherry trees, part 11         review-rejected
          → merge al/b000000b into main, or al settle orchard.al b000000b --as …; or: al assign orchard.al b000000b
a0000002  failed       plan-build      Draw the orchard map                    build: the map renderer needs a page size
          → al run orchard.al /plan-build --replaces a0000002 < orchard.al/agents/a0000002/request.md; or: al assign orchard.al a0000002
limit: gate: max-diff-lines 100 (layer definition)

$ al settle orchard.al b000000c --as abandoned --note "the map work replaces it" --who Ada
settled b000000c as abandoned by Ada: agents/b000000c/settlement.json

$ al runs orchard.al --view settled
8 settled (5 need you, 5 running, 8 landed, 8 settled)
d0000005  failed       plan-build      Add the pruning calendar, part 5        replaced by e0000005 (running)
d0000004  failed       plan-build      Add the pruning calendar, part 4        replaced by e0000004 (running)
d0000003  failed       plan-build      Add the pruning calendar, part 3        replaced by e0000003 (running)
d0000002  failed       plan-build      Add the pruning calendar, part 2        replaced by e0000002 (running)
d0000001  failed       plan-build      Add the pruning calendar, part 1        replaced by e0000001 (running)
b000000c  handed-over  plan-build      Track the quince trees, part 12         abandoned by Ada: the map work replaces it
b000000a  handed-over  plan-build      Track the plum trees, part 10           superseded by c0000001
b0000009  handed-over  plan-build      Track the pear trees, part 9            superseded by c0000001
limit: gate: max-diff-lines 100 (layer definition)
```

The closing `limit:` lines are the layer's ship-without-review limits on this machine, one per auto
review option (see "The ship-without-review limit" under "Choose models and limit spending"); a run
the gate stopped for its size says `diff 2500 lines > limit 2000 (review option zero-touch), 31 files
changed` as its reason.
`--view needs-you|running|landed|settled|all` picks the list and `--json` prints it as JSON. Several
failures at the same step with the same reason, within half an hour of each other, show as one line
("5 runs: preflight, same reason") followed by their ids. `al settle LAYER RUN --as
landed|superseded|abandoned|shipped` takes `--by RUN|COMMIT|PR-URL` (a run of the layer or a commit of the
application; a pull request's URL only with `shipped`, below),
`--note TEXT` (at most 500 characters) and `--who NAME` (default: your `git config user.name` in the
application). It writes `agents/<run id>/settlement.json`, then removes the run's worktree under `trees/`
(it keeps `agents/<id>`, `artefacts/<id>` and the branch) and prints
`removed worktree trees/<id> (agents/<id> is kept)`, or `kept worktree trees/<id>: <reason>` when git
and al could not remove it; settling again keeps the earlier record under `previous`. The dashboard's
settle form and the stand-in remove the worktree the same way, and so does an integration that lands a
run. Undoing a settlement does not bring the worktree back: the branch is kept, so a run resumed later
needs its worktree made again from the branch. Exit codes: 0 written, 2 bad use, 3 refused (the run is
still running, `--by` names neither a run nor a commit, or `--as landed` for a run that made no
commits), 4 no such run.

**Scratch copies go too.** Agents keep their working files in `agents/<id>/scratch/`, and some copy
the whole application tree or a baseline checkout in there. Settling a run (`al settle` or the
dashboard's settle form) also removes each directory directly under `scratch/` larger than 100 MB, and
lists what went, with its size and file count, in `agents/<id>/scratch/REMOVED.json`. It keeps the
regular files directly under `scratch/`, al's own `keep/`, `stray/` and `left-out/`, a live git
worktree, a directory that holds a `.git` directory and anything across a filesystem boundary (each of
the last three is printed as kept, with why); a symlink is never followed. `--keep-scratch` keeps every
copy. The threshold is a setting of the layer on this machine, never committed:
`agents/settings/scratch.json` `{"version": 1, "maxDirMB": 100}`. Settle then prints, for example:

```
removed 2 scratch copies (300.0 MB, 2 files) from agents/b000000b/scratch: full, main-abc123; listed in agents/b000000b/scratch/REMOVED.json
```

**Landed needs a commit of the run's own.** A run that stopped before it built anything (failed at
its plan, say) has a branch that is only its start base, a commit already on the target. al counts
the run's own commits past that base (recorded as `start_base` when the run starts; for older runs,
the point the branch was created from, in its reflog), on the branch's first-parent line without
merge commits. With none, **Check if it has landed** proposes nothing and says "this run made no
commits; settle it as abandoned or superseded?", and `al settle … --as landed` exits 3 with
`al settle: this run made no commits; settle it as abandoned or superseded?`. A person who knows
better passes `--allow-no-commits`; the settlement then records `"no_commits": true` and
`"override": "landed with no commits"`. A run whose base cannot be found is settled as before.

**Shipped, not merged yet.** `--as shipped` is for a run you shipped by hand to a pull request or a
branch that nobody merged yet. It needs `--by`: the pull request's URL (`http://` or `https://`) or
the commit; without it the command exits 3 with "shipped needs by: the pull request's URL or the
commit". The run leaves Needs you at once and is listed as landed once git shows its work on the
target (`al runs … prune` keeps its branch until then: it is the head of the pull request):

```bash
$ al settle orchard.al b000000b --as shipped --by https://forge.example/o/r/pull/7 --note "opened by hand" --who Ada
settled b000000b as shipped (https://forge.example/o/r/pull/7) by Ada: agents/b000000b/settlement.json

$ al runs orchard.al --view settled
b000000b  handed-over  plan-build      Track the cherry trees, part 11         shipped (https://forge.example/o/r/pull/7) by Ada: opened by hand

$ al runs orchard.al --view landed        # after the pull request was merged and fetched
b000000b  handed-over  plan-build      Track the cherry trees, part 11         landed in 259efd3 (ancestor) on main, 2026-11-23
```

(Each list is shown without its header line and its other runs.)

Finished runs leave worktrees, containers and branches behind. `al runs LAYER prune --landed --older-than
DAYS` removes them for runs in the Landed or Settled list that ended more than DAYS ago, and keeps the
runs' records (`agents/<id>`, `artefacts/<id>`); see first with `--dry-run`:

```bash
$ al runs orchard.al prune --landed --older-than 3 --dry-run
b000000c  settled: abandoned by Ada: the map work replaces it
  would remove branch al/b000000c (was a320f39)
b000000a  settled: superseded by c0000001
  would remove branch al/b000000a (was a852ef4)
…
b0000001  landed: landed in fc68848 (ancestor) on main, 2026-11-02
  would remove branch al/b0000001 (was 738b20d)
would prune 11 runs; agents/<id> and artefacts/<id> are kept
```

It never deletes the target branch, a stage branch, the default branch, or a branch checked out in
another worktree, and it notes what it removed in the run's `settlement.json`. It also removes the large
directory copies under `agents/<id>/scratch/`, as settling does (above), including those of runs it
pruned earlier; `--dry-run` lists them with their sizes (`would remove 2 scratch copies (300.0 MB, 2
files) from agents/<id>/scratch: full, main-abc123`).

## Numbers from the runs (`al kpis`)

`al kpis` counts what the run records say, for a layer as a whole. It reads `agents/<id>` and git
(nothing is fetched), changes nothing, and prints no run id, title, prompt, branch, address or path,
so the output can be shown to others. This is a layer with 27 dry runs of one workflow:

```bash
tools/al kpis ~/code/myapp.al
```

```text
Numbers from the run records: 27 runs

Runs by outcome
  outcome              runs  share  why
  passed                  1     4%
  handed over            14    52%  review-rejected 14
    landed afterwards     8    30%
  failed                  6    22%  setup 5, run 1
  waiting                 1     4%
  running                 5    19%
  all                    27         27 dry

Attempts per step
  step       records  mean  max  first attempt
  build           16  1.00    1            94%
  plan            17  1.00    1           100%
  preflight        5  1.00    1             0%

Review rounds
  runs reviewed  mean  max  more than one round
  0                 -    -                    0

How often a person acted
                           count
  runs needing a person       20
  actions by a person         20
    handed over               14
    waited at an approval      1
    settled by a person        0
    started again by hand      5
  zero-touch runs              1

Time and cost by workflow and class
  workflow    class  agent  runs  median time  total time  median cost  total cost  without cost
  plan-build  chore  dry      27       6m 00s      1h 42m            -           -             -

Changes on the default branch
                                    count
  changes on the default branch         9
    shipped by the gate                 1
    handed over, landed afterwards      8
```

What is counted:

- **Outcome.** Every run is passed, handed over, failed (failed or died), waiting or running. *Landed
  afterwards* are the handed-over runs whose work is on its target branch, or that a person settled as
  landed (see the previous section).
- **Why.** A fixed category, never the recorded text. For a hand-over, each recorded reason by its
  leading keyword: `review-rejected`, `required-check`, `class-not-allowed`, `change-too-large`,
  `protected-path`, `no-container`, `other`. For a failure, the kind of the failed step (`run`, `check`,
  `review`, `ship`, `setup`), or `step-discipline`, `budget`, `usage-limit`, `died`.
- **Attempts per step.** From the step records, per step name of the definition; *first attempt* is
  the share of records that passed without a second attempt.
- **Review rounds.** For the runs that were reviewed: mean, max, and how many needed more than one.
- **How often a person acted.** One action for each of: the run was handed over, it waited at an
  approval step, it has a settlement record, it was started again by hand. *Zero-touch runs* passed
  and were shipped by the gate.
- **Time and cost.** Median and total per workflow and class, over finished runs. Dry runs are their
  own rows and have no cost; a real run without a recorded cost is counted under *without cost*.
- **Changes on the default branch.** Runs whose work is on the layer's default branch: shipped by the
  gate, or handed over and landed afterwards.

The last table, **Reviews and proof**, counts only the runs whose plan has a Proof plan
([above](#proof-plan-pre-approvals-and-al-approve)):

```text
Reviews and proof
                                           count
  runs with a Proof plan                       0
  review rounds per run, mean                  -
  review rounds per run, max                   -
  stopped early                                0
  repeated blockers                            0
  hours in rounds that changed no verdict   0.00
```

- **Runs with a Proof plan.** Runs whose plan ends with a Proof plan table; every other number of
  this table counts only these runs.
- **Review rounds per run.** Mean and max of the review rounds of those runs that were reviewed.
- **Stopped early.** Runs stopped before the build or before another review round (prove, evidence, a
  moved target, or rounds that made no progress), listed by reason and by the party who can clear it.
- **Repeated blockers.** Blockers whose fingerprint (criterion or file, and kind) came back in a later
  round, listed by cause (fixable, needs-environment, needs-declaration, needs-person).
- **Hours in rounds that changed no verdict.** Idle time: review rounds whose verdict was the same as
  the round before.
- **Add first.** The missing declarations stops asked a layer author for, most frequent first (up to
  five): add these first.

`--since 2026-11-01` keeps the runs that started on or after that day (UTC). `--json` prints the same
numbers as data, `--md` as a Markdown document: `tools/al kpis ~/code/myapp.al --md > docs/KPIS.md`.
Using both, or a date in another form, is exit 2.

### Resolve with an agent: `al integrate`

A workflow that merges by itself hands a run to you when it could not merge: the target branch moved
while the run worked, or the merge conflicts. The review had passed; what is left is merging the branch,
resolving the conflicts, running the suites again and settling the run. `al integrate` has an agent do
that, in a run of its own, so the checks, the review and the gate apply to the result exactly as to
any other change. Every generated layer has this workflow (`adws/integrate.py` and the prompt
`commands/resolve-conflicts.md`); the definition does not declare it. Its steps:

1. **prepare**: a fresh worktree at the head of the run's target branch, with the run's branch applied
   and left uncommitted (`git merge --no-commit --squash`, three-way conflict markers). The conflicted
   files are recorded: which are generated, and which commits or runs changed each one on the target
   since the run's base.
2. **resolve**: an agent on the heavy tier resolves every conflict so that the behaviour of both sides
   stays, and reports each resolution. A generated file is not merged by hand: its command is run again.
   When the two sides really disagree, the agent stops and says what a person must decide. When the
   branch applies cleanly, no agent runs.
3. **checks**: the checks of the run's own workflow, each only when the change touches what it covers.
4. **review**: the review of the run's own workflow, on a brief (`specs/integrate-<id>.md`) that says
   the change was reviewed before, lists the conflicts and their resolutions, and names the two diffs to
   read.
5. **ship**: the same gate and ship step as every run.

When it lands, the original run is settled as landed by the integration run, and each links to the
other. When it does not, both say why and the original stays under **Needs you**. Look first with
`--preview`, which starts nothing and writes nothing:

```console
$ al integrate pantry.al f0000001 --preview
run:        f0000001 (Give stock a discount)
branch:     chore/f0000001-give-stock-a-discount at da9720a
target:     main at 3e7fade
conflicts:  2: INDEX.md (generated), stock.py
steps:      prepare, resolve, test, review, ship
approval:   none

$ al integrate pantry.al f0000001
[adw 1b71fb25] integrate start: class=chore dry_run=False
[adw 1b71fb25] step prepare (integrate) start
[adw 1b71fb25] prepare: 2 conflicted files (1 generated); target main at 3e7fade
[adw 1b71fb25] step prepare (integrate) passed: prepare: 2 conflicted files (1 generated); target main at 3e7fade
[adw 1b71fb25] step resolve (integrate) start
[adw 1b71fb25] step resolve (integrate) passed: 1 resolved, 1 regenerated
[adw 1b71fb25] step test (check) start
[adw 1b71fb25] step test (check) passed: exit 0, log agents/1b71fb25/checks/test.1.log
[adw 1b71fb25] step review (review) start
[adw 1b71fb25] review verdict: pass after 1 round(s): …
[adw 1b71fb25] step ship (ship) start
[adw 1b71fb25] gate: action merge
[adw 1b71fb25] step ship (ship) passed: ok
…
=== ADW summary ===
adw:       integrate 1b71fb25
status:    passed
…
ship:      merge -> main (shipped=True)
integrate: run f0000001 onto main at 3e7fade (2 conflicted files: 1 resolved, 1 regenerated)
…
integrate:  run f0000001 onto main: landed in 62e4708; f0000001 settled as landed by 1b71fb25

$ al runs pantry.al --view landed
2 landed (4 need you, 0 running, 2 landed, 1 settled)
f0000006  handed-over  ship-it         Label the shelves                       landed in 4b3cb6e (patch-id) on main, 2026-11-02
f0000001  handed-over  ship-it         Give stock a discount                   landed by 1b71fb25 (integration)
limit: gate: max-diff-lines 100 (layer definition)
```

The run is named by its id or by its branch. `--detach` starts it and returns (`started integration
run ID of RUN; log agents/ID/launch.log`), `--model-set TIER` puts every agent step of the integration
on one tier, and `--json` prints the result as JSON. The commit on the target is titled `<class>:
Integrate run RUN (its request) onto <target> [adw ID]`. Exit codes: 0 the integration ran to its end
(landed, or handed over by its own review or gate), 1 it failed, 2 bad use, 3 refused, 75 waiting for
your approval. `al runs` suggests the command for every run it applies to:

```console
$ al runs pantry.al
…
f0000002  handed-over  ship-it         Add a price table                       ship-failed:git push . HEAD:refs/heads/main failed: ! [rejected] HEAD -> main (non-fast-forward)
          → merge chore/f0000002-add-a-price-table into main, or al integrate pantry.al f0000002, or al settle pantry.al f0000002 --as …; or: al assign pantry.al f0000002
```

It is refused, before any worktree exists, when it is not the agent's to do. The reason is printed and
the exit code is 3:

```console
$ al integrate pantry.al f0000003
al integrate: review-rejected: the review of run f0000003 rejected it: a person decides what happens with it
$ al integrate pantry.al f0000004
al integrate: protected-path: run f0000004 changes deploy/release.cfg, a protected path: a person merges it
$ al integrate pantry.al f0000005
al integrate: branch-changed: a person changed chore/f0000005-round-the-total since the run ended: a775419 is not the run's 1e2ed1a
```

The other refusals: the run was not handed over or not because of a conflict or a moved target, it is
settled or has landed already, it is being integrated right now, its workflow changes the layer or has
no ship step, its branch is gone. During the run, the resolve step fails (and nothing lands) when the
agent reports a conflict it cannot decide (`undecidable`), leaves a conflict marker or a file it did
not report (`markers-remain`), drops a test of either side, or commits (`head-moved`). An integration
never force-pushes and never changes the original run's branch: the work is applied in a worktree of
its own, and the target moves only through the ordinary ship step. One integration of a layer runs at
a time; a second one waits and starts from the first one's result.

The settings are a file of the layer, `templates/integrate.json`. It is layer source: you commit it,
and `al gen` never writes it. Without the file the defaults apply (enabled, no approval, no generated
files named):

```json
{
  "version": 1,
  "enabled": true,
  "approval": "person",
  "decider": false,
  "generated": [
    {"path": "INDEX.md", "regenerate": "./index.sh"},
    {"path": "docs/api/**", "regenerate": "make api-docs"}
  ]
}
```

`"generated"` names files that are written by a command; a file whose first five lines say `@generated`,
`DO NOT EDIT` or `Generated by` counts as generated too, and the agent then looks for its generator.
With `"approval": "person"` the integration stops before ship and waits for you (exit 75); `al
integrate LAYER RUN --approve` (`--who NAME`, default your `git config user.name`) lets it ship.
`"enabled": false` switches the workflow off. `al integrate LAYER` alone shows the settings, `--set
enabled=…`, `--set approval=none|person` and `--set decider=true|false` change them, and `--reset`
removes the file:

```console
$ al integrate pantry.al
integrate: enabled (templates/integrate.json)
approval:  none
decider:   may not start it
generated: INDEX.md (./index.sh)
usage: al integrate LAYER RUN|BRANCH [--model-set TIER] [--detach] [--dry-run] [--preview] [--approve [--who NAME]] [--json]
       al integrate LAYER [--conflicts | --set KEY=VALUE … | --reset] [--json]
```

Every integration records which files conflicted. `--conflicts` adds them up, so you see which files
to split or to mark as generated; the brief and the summary of a later integration name the files that
conflicted before:

```console
$ al integrate pantry.al --conflicts
1 integration had conflicts
files:
  INDEX.md  1 time  (generated)
  stock.py  1 time
together:
  INDEX.md + stock.py  1 time
a file that conflicts often: split it, or mark it generated in templates/integrate.json
```

In the dashboard the same is the **Resolve with an agent** button: in the **Next** column of the Needs
you list and on the run's page, beside Settle. It shows first what will happen (the branch and its tip,
the target and its head, the conflicted files, the steps) and starts only when you confirm. Beside it,
**Check if it has landed** and **Find what replaced it** look up the evidence for a settlement and fill
the Settle form in; nothing is written until you click Settle. To change how the agent resolves
conflicts, copy the prompt into the layer with `al eject LAYER command resolve-conflicts` and edit the
copy.

### Give a stopped run to an agent: `al assign`

`al integrate` covers one reason a run waits for you. `al assign` covers the others as well: you name
the run, it shows what an agent would do about it, and with your go-ahead it starts. The plan follows
from why the run stopped, by rules; no agent call decides it:

| Why the run stopped | What `al assign` starts |
|---|---|
| The review passed; the merge conflicts or the target moved | The integration of `al integrate`. |
| The review rejected it, with blockers | One more round: the branch is applied onto the target in a fresh worktree (conflicts resolved first, when the target moved), the review's own patch commands address the blockers, the checks run, the review runs **once** with no further patch round, then the gate and ship. |
| The review rejected it only because proof is missing | No code changes. When the proof exists but was not collected (a file of the change that no artefact matches, or one a `#:max-files` limit left out), it is handed to the review. Otherwise an agent runs the commands the plan lists for proof. Then the checks and the review. |
| Something only a person may decide (a protected path, a credential, a line marked `REQUIRES HUMAN`) | Nothing. The plan names the decision; `--approve ITEM` records your approval of exactly that item, and the rest then starts with your approval quoted to the agent and to the reviewers. |
| A check still failing after its retries | The run is resumed in its own worktree from that check; when it still fails, a fresh fixing agent gets its log, on the heavy tier. |
| A login failure, a time limit, a process that died, a waiting step | The run is resumed from that step, unchanged. |
| It failed before changing anything | The same request is started again; the new run replaces it. |

A rejected run has no worktree any more, so it continues in a run of its own, exactly like an
integration: when that run lands, the original is settled as landed by it; when its review rejects the
change again, nothing is merged and the original stays under **Needs you** with the history. Nothing
`al assign` starts can ship a rejected review: every plan ends in the checks, the review and the
unchanged gate, or with you.

Look first with `--preview`, which starts nothing:

```console
$ al assign pantry.al f0000011 --preview
run:        f0000011 (Take a discount off the total)
stopped:    handed-over at review: the review rejected it: the change is not right yet
plan:       address 1 blocker (the review's patch round) and review once more
  1. apply branch chore/f0000011-take-a-discount-off-the-total onto main in a fresh worktree
  2. address the blockers with the review's patch round:
     - total() accepts a negative discount
  3. run the checks again
  4. review once, with no further patch round
  5. ship through the unchanged gate, or back to you with the history
limit:      0 of 2 used

$ al assign pantry.al f0000011 --note "keep the signature of total()"
[adw 7c89cb45] integrate start: class=chore dry_run=False
[adw 7c89cb45] step prepare (integrate) start
[adw 7c89cb45] prepare: 0 conflicted files; target main at 3e7fade
[adw 7c89cb45] step prepare (integrate) passed: prepare: 0 conflicted files; target main at 3e7fade
[adw 7c89cb45] step resolve (integrate) start
[adw 7c89cb45] step resolve (integrate) passed: no conflicts: the branch applies cleanly
[adw 7c89cb45] step address (integrate) start
[adw 7c89cb45] step address (integrate) passed: addressed 1 blocker
[adw 7c89cb45] step test (check) start
[adw 7c89cb45] step test (check) passed: exit 0, log agents/7c89cb45/checks/test.1.log
[adw 7c89cb45] step review (review) start
[adw 7c89cb45] review verdict: pass after 1 round(s): …
[adw 7c89cb45] step ship (ship) start
[adw 7c89cb45] gate: action merge
[adw 7c89cb45] step ship (ship) passed: ok
…
=== ADW summary ===
adw:       integrate 7c89cb45
status:    passed
…
ship:      merge -> main (shipped=True)
integrate: blockers of run f0000011 onto main at 3e7fade (applies cleanly)
…
integrate:  run f0000011 onto main: landed in 64d6ec3; f0000011 settled as landed by 7c89cb45
al assign: run f0000011 given to an agent (blockers): run 7c89cb45; attempt 1
```

`--note TEXT` is one sentence for the agent (at most 500 characters, plain text). `--detach` starts the
plan and returns, `--dry-run` uses the mock agent, `--model-set TIER` puts every agent step of what is
started on one tier, and `--json` prints the plan or the result as JSON. The run is named by its id or
by its branch.

When something only a person may decide stands in the way, the preview names it with an id, and
nothing starts until you approve exactly that item:

```console
$ al assign pantry.al f0000012 --preview
run:        f0000012 (Print the shelf labels)
stopped:    handed-over at review: the review rejected it: the change is not right yet
plan:       a person decides: REQUIRES HUMAN: deploy/release.cfg is a protected file
  1. a person decides: REQUIRES HUMAN: deploy/release.cfg is a protected file; to approve exactly this and let the rest start: al assign LAYER f0000012 --approve 650f1f73de --who NAME
decisions:
  650f1f73de  open: REQUIRES HUMAN: deploy/release.cfg is a protected file
limit:      0 of 2 used; not started: needs-a-person: 1 item of run f0000012 only a person may decide: REQUIRES HUMAN: deploy/release.cfg is a protected file

$ al assign pantry.al f0000012
al assign: needs-a-person: 1 item of run f0000012 only a person may decide: REQUIRES HUMAN: deploy/release.cfg is a protected file

$ al assign pantry.al f0000012 --approve 650f1f73de --who "Robin Example"
approved by Robin Example: item 650f1f73de of run f0000012; nothing started
run:        f0000012 (Print the shelf labels)
stopped:    handed-over at review: the review rejected it: the change is not right yet
plan:       address 2 blockers (the review's patch round) and review once more
  1. apply branch chore/f0000012-print-the-shelf-labels onto main in a fresh worktree
  2. address the blockers with the review's patch round:
     - the labels are not sorted
     - REQUIRES HUMAN: deploy/release.cfg is a protected file
  3. run the checks again
  4. review once, with no further patch round
  5. ship through the unchanged gate, or back to you with the history
decisions:
  650f1f73de  approved by Robin Example: REQUIRES HUMAN: deploy/release.cfg is a protected file
limit:      0 of 2 used
```

The approval is a record, `agents/<run>/assign.json`, for that one item (`--who` defaults to your `git
config user.name`). It starts nothing and it changes no gate: a change to a protected path is still
judged by the gate of the run that follows, which hands it to you as a pull request when the review
option blocks protected paths. Some decisions cannot be approved here at all, and the plan says so
(`open, a person's only`): a workflow that changes the layer, a run a spending limit stopped, a
promotion, a pull request that waits for a human review, and a run `al integrate` refuses (a protected
path in a change whose review passed, a branch a person changed since).

`--all` lists every run under **Needs you** in the order they would be started, and without
`--preview` starts each one that can start, detached: first the runs that are resumed or started again
(each touches only its own worktree), then the integrations, the proof collections and the blocker
rounds, oldest run first (they run one at a time, each from the result of the one before):

```console
$ al assign pantry.al --all --preview
f0000013  check        resume from check test: it runs again, and when it still fails a fresh fixing agent gets its log, on the heavy tier
f0000014  start-again  it failed before changing anything: start the same request again; the new run replaces it
f0000001  integrate    bring it onto main: an agent resolves 2 conflicted files, then the checks, the review and the gate
f0000002  integrate    bring it onto main: the branch applies cleanly, then the checks, the review and the gate
f0000003  blockers     bring it onto main first, then address 1 blocker (the review's patch round) and review once more
f0000011  blockers     address 1 blocker (the review's patch round) and review once more
f0000004  person       skipped: needs-a-person: a person decides: run f0000004 changes deploy/release.cfg, a protected path: a person merges it
f0000005  person       skipped: needs-a-person: a person decides: a person changed chore/f0000005-round-the-total since the run ended: a775419 is not the run's 1e2ed1a
f0000012  person       skipped: needs-a-person: 1 item of run f0000012 only a person may decide: REQUIRES HUMAN: deploy/release.cfg is a protected file
```

The limits. You can give one run to an agent twice; after that `al assign` refuses with `limit` until
you say `--override`, which allows one more (the preview then counts `limit:      2 of 2 used, and 1
more by --override`). Every attempt counts toward the two: yours, the dashboard's and the stand-in's.
A run that another run is already integrating, resuming or restarting is refused with `running`, and
the refusal names that run (the preview lists its attempt as `running`). Every attempt is kept with its outcome (in
`agents/<run>/assign.json`, in the run's events as `assign.attempt` and `assign.outcome`, and in the
preview under `attempts:`). When two attempts stopped for the same reason, the refusal says so (`it
stopped twice for the same reason (…): it stays with you`). A second blocker round continues from the
first one's branch, not from the original, so the first fix is not lost.

Exit codes: 0 the plan started or the preview was shown (attached, the exit code of the run that was
started or resumed), 2 bad use, 3 refused; the reason is printed as `al assign: <reason>: <words>`
with a reason of `unknown-run`, `not-stopped`, `settled`, `running`, `needs-a-person`, `limit`,
`no-script`, `bad-item` or `bad-note`. A layer generated before this command says `was generated
before al assign: run al gen`. On the dashboard the same plan is behind the button **Give to an
agent** on every run under Needs you (see the dashboard's README).

## Start work from the dashboard or the command line

The dashboard's **Layers** view has a **Start work** panel. Type what you want done, pick what runs it,
and press **Start** (or Ctrl+Enter); the page then opens the new run. What runs it is either:

- **a workflow** of the layer: any `adw` in `agentic.rkt`, adopted ones included; or
- **a single command**: one command or hop of the layer (`plan-chore`, `implement`, an adopted prompt),
  run as one step in the layer's normal environment (that of its first workflow). It is recorded like any
  run (state, events, transcript, documents, cost) and **never ships**: no review, no merge, no pull
  request. Use it to get only a plan, or to implement one plan you already have.

Pick it from the list, or type `/` at the start of the text: `/plan-c` completes to `/plan-chore`, and
`/plan-chore tidy the readme` starts that command with "tidy the readme" as its prompt. When a workflow
and a command share a name, `/NAME` is the workflow and `/command:NAME` the command. The panel says in one
line what the choice does (e.g. "plans, builds, checks test, two reviewers, merges without a person"). You
may fix the class (workflows only), put every step on one tier, and give a model id per tier for this run.

A workflow that ships without a person (an `auto` review with `#:ship merge` or `deploy`) asks for a
confirmation first. So does the same request (same workflow or command, same text) started again within
five minutes. Each form carries a request key: a double click or a retried request starts one run, not
two. A request that has a run already, at any age, is refused: while a run of it is open (running,
waiting, handed over) or landed, and, for a fresh start, while it has any run, whose newest attempt you
start again instead (Start again, or `al run … --replaces NEWEST`). A start again is refused for an
older attempt too. `al run --again` (on the page, **Start anyway**) starts it all the same, and the start
record (`agents/starts.json`) keeps that, with who started it and how.

When the layer has a forge, the request can also be **logged as an issue**:

- **log it as an issue and start now**: the issue is created with a hidden marker
  (`<!-- al:claimed run=<id> -->`) and the run starts at once. The layer's poller and webhook ignore an
  issue with that marker, so it is never started a second time, whichever comes first.
- **create the issue and let the trigger start it** (offered for a workflow a cron or webhook trigger
  starts from issues): the issue gets the issue input's labels and an `adw: <workflow>` line, and nothing
  starts now; the layer's own trigger starts it once.

A start can be refused: when the layer's day limit or subscription usage threshold is reached (as for
any run), or when the dashboard runs with `--read-only` or `--no-start` (the panel says which). A
start when every run slot is taken is accepted and says it waits for a slot. A layer generated before
this feature shows "run `al gen`" instead of the panel. In the podman dashboard starting is off.

The same from a terminal, through the same code (the layer's `adws/adw_modules/launch.py`):

```bash
$ al run myapp.al /tidy remove the unused import --dry-run      # a single command, attached
run 93f3f743 started (layer: myapp, command tidy)
[adw 93f3f743] command:tidy start: class=chore dry_run=True …
…
=== ADW summary ===
adw:       command:tidy 93f3f743
status:    passed
…
plan:      myapp.al/specs/plan-93f3f743-tidy.md
…
ship:      none
…

$ al run myapp.al /change add a search command --detach         # a workflow, in the background
run 66ce8c25 started (layer: myapp, workflow change)

$ al run myapp.al /nope x
al run: no workflow or command named nope; known: /change, /plan, /tidy, /commit, /implement, /new-adw, /integrate (kit), /assign (kit), /promote (kit), /improve (kit), /decider (kit)

$ al run myapp.al /integrate 93f3f743                           # a kit workflow has its own command
al run: integrate is a kit workflow that takes a handed-over run: al integrate LAYER RUN

$ al run myapp.al /tidy remove the unused import --dry-run      # again, within five minutes
al run: the same request to command tidy started run 93f3f743 6 s ago; pass --yes to start it anyway

$ al run myapp.al /tidy remove the unused import --dry-run --yes
al run: refused: the same request has run 93f3f743 (passed); pass --again to start it anyway
```

A single command, like `plan-build` and any workflow without a ship step, never commits or ships. Its
work is not thrown away when the run ends: before the worktree is removed, what the agents left in it is
committed on the run's branch (`work of run <id>, kept because the workflow has no ship step`) and copied
into the run's artefacts. The summary of a run that is not a `--dry-run` says so:

```
kept:      branch chore/5e2a01c4-remove-unused-import (1 files)
delivery:  none (no ship step); work kept on branch chore/5e2a01c4-remove-unused-import
```

or `delivery:  nothing changed` when the run left nothing (its branch is deleted as before). On the
dashboard, the run page's **Kept on a branch** block links each kept file (`artefacts/<id>/kept-files/…`)
and the whole change (`artefacts/<id>/kept-diff/changes.diff`), so they stay readable after the branch is
gone. Files over 1 MB are on the branch only and listed as too large. `al check` warns about such
workflows, and `al explain` says where their result goes.

The prompt is the rest of the line (or stdin with `-`). `--class`, `--model-set`, `--model TIER=ID` and
`--dry-run` work as for a workflow script; `--yes` confirms a shipping workflow or a repeated request;
`--request-key K` makes a retry safe; `--parallel` lets the run go at once where it would wait after
planning for another run that changes the same files (see
[Runs that change the same files wait their turn](#runs-that-change-the-same-files-wait-their-turn)). Exit codes: the run's own (0 with `--detach`), 2 for an unknown
name, 3 refused by a limit, 4 needs `--yes`. The prompt is written to `agents/<run id>/request.md` and
never put on a command line. To start a failed run again under a new id, use `al run … --replaces OLD`, or
**Start again** on its run page (which reuses its recorded request): the new run records that it replaces
OLD, and OLD leaves the runs that need you. "Start again" of a run that came from an issue restarts from
the recorded prompt, not from the issue. A failed batch run (kit workflow `verify-batch`) has neither
Start again nor Give to an agent, because it is not a request: its next action, on the dashboard and in
`al runs`, is `al batch LAYER run [--stage S]` or a settlement.

A request can say what it is. When its first line starts with `BUGFIX`, `Bug:`, `[bug]` or `Fix:` the run
is a `bug`; `Chore:` or `[chore]` makes it a `chore`; `Feature:` or `[feature]` a `feature`. A heading
counts (`# BUGFIX run for the charts layer`), upper and lower case are the same, and a label on a later
line does not count; `Fix the login redirect` has no label, because the colon is missing. The run then
says `class fixed from the request label` in its log and records `class_from` in `state.json`. `--class`
wins over the label, and a class the workflow does not list is left to the classify step. Without a label
and without `--class` the classify step decides. Either way the class is fixed before the plan step, and a
run that has planned is not planned again under another class. To force a class, start the request with
`al run LAYER /NAME --class bug`, or start a wrongly classed run again with
`al run LAYER /NAME --replaces OLD --class bug < LAYER/agents/OLD/request.md`. **Start again**, **Give to
an agent** and the stand-in reuse `request.md` unchanged, so the label is kept; an integration run takes
the class of the run it integrates.

## Work with several repositories from the dashboard

If you keep your repositories side by side in one folder (`~/code/myapp`, `~/code/orbit`, `~/code/fern`),
the dashboard lists all of them. Start it for one layer:

```bash
al dashboard ~/code/myapp.al --open
```

and press `4` (**Repos**). Every git repository in the folder that holds `myapp` is listed with its
branch, uncommitted changes, last activity and its al state:

| State | Means |
|---|---|
| `layer` | it has a layer: an `agentic.rkt` in the repository, or a sibling `NAME.al/agentic.rkt` |
| `setup` | no layer, but an agent setup al can adopt: rule files, prompts, workflow scripts or a hand-built suite |
| `none` | neither |

The states come from the same detection as `al scout`, read-only: tracked files only, git run without
the repository's hooks or fsmonitor, nothing outside the folder (symlinks are not followed). The list is
rescanned every minute and with **refresh**. A layer that is generated is watched like any other, so
its workflows and runs appear in the Layers and Runs views and the repository's panel links to them.

Choose a repository (the address keeps it: `#/repo/orbit`). Its **al** panel offers the actions that fit
its state, each with the exact command line it runs:

| Action | For | Runs |
|---|---|---|
| scout | any | `al scout ~/code/orbit` (read-only; its output is the job's `LLM.txt`) |
| create | `none`, `setup` | choose the placement (below); first `al create ~/code/fern --choices --json` (the detected choices); on Confirm, beside the repository: `al init ~/code/fern` → `al scout ~/code/fern --into ~/code/fern.al` → `al adopt ~/code/fern.al --app ~/code/fern` → `al author ~/code/fern.al` → `al gen` → `al check` → `al result ~/code/fern.al --json`; inside it: `al init ~/code/fern --in-repo` → `al scout ~/code/fern --into ~/code/fern/agentic` → the same steps on `~/code/fern/agentic` |
| adopt | `setup` | choose the placement; first `al adopt ~/code/orbit.al --app ~/code/orbit --dry-run --diff` (inside: `~/code/orbit/agentic`), shown as a diff, and the detected choices; on Confirm the same seven steps as create |
| gen | `layer` | `al gen LAYER` |
| check | `layer` | `al check LAYER` (read-only) |
| verify | `layer` | `al verify LAYER --json` (writes the report and a throwaway worktree) |
| explain | `layer` | `al explain LAYER --md …` (read-only; its output is the job's `EXPLAIN.md`) |
| snapshot | `layer` | `al snapshot ~/code/orbit.al --note 'from the dashboard' --json` (a commit when the layer folder is its own git repository, else an archive; listed in the repository's **Snapshots** card) |
| regen | `layer` | first `al gen ~/code/orbit.al --list-edits` (the hand-edited files it overwrites); on Confirm `al snapshot ~/code/orbit.al --note 'before regen' --json` → `al gen ~/code/orbit.al --discard-edits` |
| reauthor | `layer` | first the detected choices, as for create; on Confirm `al snapshot ~/code/orbit.al --note 'before reauthor' --json` → `al author ~/code/orbit.al --set-aside` → `al scout ~/code/orbit --into ~/code/orbit.al` → `al author ~/code/orbit.al` → `al gen` → `al check` → `al author ~/code/orbit.al --diff-set-aside` |
| improve | `layer` | type what to change; `al improve ~/code/orbit.al -- 'REQUEST'` (al's reviewed workflow; ends in a pull request) |
| restore | any | from a row of the **Snapshots** card or a failed job: first `al snapshot ~/code/orbit.al --restore ID --dry-run`; on Confirm `al snapshot ~/code/orbit.al --restore ID` |

No action deletes a layer folder: regen and reauthor take a snapshot first, keep `agents/` (the run
history) and `adopted/`, and set the old `agentic.rkt` aside as `agentic.rkt.before-DATE` instead of
removing it. Every writing action asks first, and the confirmation is bound to what you typed (the improve
request, the snapshot id). A failed regen or reauthor offers, on its job page, to restore the snapshot its
first step took; a passed reauthor shows what changed in `agentic.rkt`. The panel also says in one line
each when to use gen, regen, reauthor and improve (Step 14).

**Choose where the layer goes.** Create and adopt offer two placements, each with the path it leads to:
**beside the repository** (`~/code/fern.al`, a folder next to it; nothing is written into the repository)
or **inside the repository** (`~/code/fern/agentic`, committed with the code, so every clone has the
layer; run state stays in git-ignored folders of it). Before anything starts, each placement shows three
checks: whether the path exists (files there are kept) or will be created, whether it is writable, and
whether it is already a layer. One that cannot be used is disabled and says why: it is already a layer,
it is a file, the folder is not writable, or, for inside, the repository already tracks files in
`agentic/`. The command lines under the button are those of the placement you selected, the confirmation
repeats the placement and its path, and the server checks it again when the job starts. A job that wrote
the layer inside the repository says so on its page ("commit agentic/ with the code"); nothing is
committed for you.

**Guided generation.** **generate a layer…** beside **refresh** (or **guided** in a repository's al
panel; the address is `#/generate` or `#/generate/fern`) leads through the same create or adopt in four
steps: the repository (one with a layer cannot be chosen; for one with an agent setup, whether to adopt
it), the placement with its paths and checks, the options (the detected choices, each with a sentence
saying what it decides, the fact behind its value, and the detected value selected), and a review of
everything: repository, action, placement and path, every option with the changed ones marked, the exact
command lines and the paths written. Nothing is written before **Start**; only the read-only detection
(and for adopt the dry run) runs, when the options step opens. **Back** keeps your answers; another
repository, action or placement detects again. Start opens the job. It is the same request as the
buttons send, so it is off when they are (`--read-only`, `--no-actions`, no al tool), and says why.

Create and adopt are `al create` and `al adopt-all` (step 1; with `--in-repo` for the inside placement):
the same steps in the same order, so the author sees what was adopted. An action that writes asks first: it shows the command lines and the paths
it writes (for adopt, the dry run's diff) and runs only after **Confirm**; if the repository changed in
between, it asks again. The start form of create and adopt shows "detecting choices…" and then each
choice step 4 will make (forge, forge host, repository, where work comes from, what starts it,
environment, review, delivery preset) with the fact that supports it, or "default: facts are silent".
Change any of them before you confirm: a changed one is marked "changed", and the job's `author` step
gets it as `--choice KEY=VALUE`. Create and adopt never overwrite an `agentic.rkt`, wherever it is. Each
action is a **job**. Its page shows, in this order: the outcome once it ended — for a passed create or
adopt, the **result card**: the layer, its forge clause, its workflows, what was adopted (rule files,
commands, suite workflows) and left behind, what is unverified, the commands that failed or did not run,
and what to do next (the token variable to set for a forge, `al verify`, the adoption report; `al result
~/code/fern.al` prints the same card); for a failed job the failing step with its reason in one
sentence, **Retry from STEP** and **Download log**; the steps, the running one saying what it is doing
right now ("reading the CI files", "compiling, attempt 2"); the selected step's activity (an agent
step's messages — the scout's or the author's, the author by default — one line per tool call, errors in
red; hooks and bookkeeping only with **show everything**; a plain step's own output), with a search box
and its log, raw events and journal to download; the author's **Decisions** and **Left out and why**; the
files of the layer it changed and its documents; and, collapsed, the full output of every step. On the
command line, `al author` and `al scout --into` print the same condensed view (progress lines, then the
report); `--raw` prints the agent's event stream instead. One action runs per
repository at a time. A job keeps running when you restart the dashboard; a job whose process is gone
is shown as `interrupted`, never as running. Jobs are kept in `~/.local/state/al/dashboard-jobs`
(`$XDG_STATE_HOME`), outside every repository.

- `--workspace ~/code` (repeatable) lists that folder instead; `--workspace-depth 2` looks one level deeper;
  `--no-workspace` lists none.
- `--no-actions` lists the repositories but runs nothing; `--read-only` turns off every write.
- The actions run the al tool of the checkout the dashboard comes from (or `al` on `PATH`). Without one,
  every action is disabled and the panel says where it looked. The create and adopt actions run
  `al author`, which needs the agent CLI (`claude`).
- The panel's tools table is what `al doctor` sees on this machine: each tool, where it was found (or the
  sentence that says where al looked), and its version. A job runs with the folders of those tools in front
  of the dashboard's `PATH`, and checks its prerequisites (`al doctor LAYER --for …`) before its first step:
  a missing tool fails the job within a second, before any agent is asked.

When a job fails, the failed step shows why (the `al: …` lines it printed, or its exit code), and so does
the job. A failed or interrupted job offers **Retry from STEP**: after you confirm, the steps from the one
that failed onwards run again in the same job; the steps that passed, their times and the output stay
(the output gets a `--- retry from STEP ---` line). A retried `author` step runs with `--accept-existing`,
so an `agentic.rkt` the first attempt wrote is taken when it compiles instead of asking the agent again.

## Talk to the dashboard

A layer that declares `(voice kokoro)` gets a **voice helper**. It opens from the microphone button in the
top bar on any page (key `v`), in a dock that stays open while you move between pages (Escape with the
focus in it, or `v` again, closes it); it is also shown on the layer page (`#/layer/NAME`) and on the panel
of a repository whose layer is watched (`#/repo/NAME`). You speak English, or type; the helper
answers aloud and in text. Ask it what is running, what needs you, why a run failed, what can be started.
When you ask for a change — start a run, resume or stop one, approve, give a run to an agent, settle — it
holds a short conversation: it asks for what is missing, one question at a time, reads the whole action
back, and does it only when you say yes.

```text
You:     start a run
Helper:  Which workflow or command?              (buttons: plan-build, ship-it, …)
You:     plan build
Helper:  What should it do?
You:     add a search box to the notes page
Helper:  In layer myapp: Start plan-build: add a search box to the notes page. Plans, builds;
         a person reviews. Shall I do it?        (buttons: Yes, do it · No · Cancel)
You:     yes
Helper:  Done. Started run 3 F A 2: Start plan-build: add a search box to the notes page.
```

- It never guesses. Two runs that could be meant, an unknown workflow, a missing request or name: each is a
  question, with the choices as buttons you can also say ("the second one", "run 3 F A 2").
- **Yes** does it; **no** leaves it. Say it, type it, or use the buttons. An answer it does not
  understand is asked again, twice; then the action is cancelled. No answer within 45 seconds is a no.
- **Cancel** or **stop** (or "never mind") ends the conversation at any point with nothing done.
- **Change …** ("change the request to …", "no, use ship-it") edits the action; it is read back again.
- The panel shows what it waits for ("Waiting for your answer", "Waiting for yes or no" with the time left)
  and the transcript marks each question, read-back, decision and result. **Clear transcript** forgets the
  conversation (and what was proposed in it).
- In the dock, when several layers have a voice helper and you did not pick the layer yourself (its page, or
  the dock's picker), the first question is which layer.

The dock also moves you around. Say "open run c4f1", "show me the run that failed at evidence" or "go to
needs you", and the dashboard switches to that page and says where it went, with what the page shows: the
same reply already tells you why the run stopped, and your next question is about the new page. "Go back"
and "home" work too; "go back" on the first page you opened goes to Now. A request that names an action
("open a pull request for run c4f1") goes to the helper, and the action still needs your yes. When several runs, layers or repositories match, it reads back two or three of them and
asks which one. Moving around changes nothing, so it needs no yes; a change of state still does. Only the
dock navigates, not a page's own panel.

Set it up once per machine:

```bash
al voice ~/code/myapp.al enable   # declares (voice kokoro), writes adws/voice/, makes one commit in the layer's repository, runs setup
al voice ~/code/myapp.al setup      # downloads the speech models, checks every sha256
al voice ~/code/myapp.al doctor     # files, device, load times and measured speed
```

`enable` turns voice on for a layer that has none, in one step: it adds `(voice kokoro)` to `agentic.rkt` and
writes only the compiled definition, `adws/voice/` and their entries in `.al-manifest.json`; it never touches
another generated file, a hand edit or an unrelated kit change. It makes one commit in the layer's repository
with exactly those paths, with your git identity and after the repository's hooks; when a hook (or your git
configuration) refuses the commit, everything is rolled back and the hook's message is printed. It never
pushes. A layer whose definition
reaches its default branch only by promotion (an in-repo layer whose default branch is a stage agents may not
merge into) is not committed to: `enable` exits 3 and prints the `al run` to start, and voice is on with the
next promotion. The dashboard's **Enable voice** button (the layer page, its Voice card, and the dock's
"layers without voice") does the same after a confirm step that shows what will change; for a promoted layer
it starts that run for you.

`setup` downloads only the files recorded in `adws/voice/models.json`: the faster-whisper model of
`#:stt-model` (`base.en`, about 148 MB) into `$XDG_CACHE_HOME/al/voice/whisper/` and Kokoro's int8 model and
voices (about 120 MB) into `$XDG_CACHE_HOME/al/kokoro/` (default `~/.cache/al/…`; `$AL_VOICE_CACHE` and
`$AL_KOKORO_CACHE` move them). A file whose checksum differs is deleted and `setup` fails with both hashes. A
second `setup` downloads nothing. After that the speech service runs offline: it refuses every connection
that is not to this machine, and never downloads. Until `setup` has run, the panel says "voice is not set up"
and shows the command. Without Kokoro's files the helper speaks with espeak-ng when it is installed, else not
at all; `AL_VOICE_TTS=kokoro|espeak|off` chooses, and the panel says which engine spoke.

The panel has two modes, remembered per browser (the layer's `#:listen-mode` is the default):

- **Hold to talk**: hold the button, or Space while the panel has focus; release to send.
- **Always listen**: the microphone stays open (the panel says so, with **Close microphone**, key `M`); a
  pause ends what you said. Speaking while the helper talks stops it (`#:interrupt #f` turns that off);
  Escape stops it too.

What the helper can do: read the runs (status, failing step and its reason, cost, documents), what needs
you, what can be started and the queue, and propose a start, a retry, a resume, an answer to a waiting run,
a stop, Approve & resume of a run that waits for your approval, giving a run to an agent, settling a run, or
a scout, check or explain job on a repository. Each of these goes through the same server code and checks
as its button on the page. What it cannot do: read files, run commands, or do anything without your yes. It thinks with the layer's own agent (`#:helper-agent`, else the first agent; claude-code
runs with every tool turned off, the mock agent answers from `mock/helper.json`) at the tier
`#:helper-model-set`; each call's cost is written to `agents/voice/helper-calls.jsonl`.

**Nothing happens without your yes.** A yes counts only while a read-back waits, and only when it is
nothing but agreement ("yes", "yes please", "ok, do it"): "yes, but …" is a change, and "approve" or
"start it" is not a yes. The helper never says the word itself, so its own voice cannot agree for you. The
page then sends the approval to the server, which checks it again: the same browser, the action exactly as
it was read back, within two minutes, once. `--read-only`, `--no-start` and `--no-actions` refuse the
actions they cover (the conversation keeps working, and the card says why); in a container the helper is
off.

Privacy: audio stays in memory and is never sent off the machine. Only when you tick **Keep recordings
for this conversation** are your utterances written, as WAV files under the layer's
`agents/voice/<conversation>/`. The transcript is kept under the dashboard's state folder
(`~/.local/state/al/dashboard-voice`, or `--voice-dir`), never in a repository; **Clear transcript** deletes it. `--no-voice` turns the panel
off.

## Step 9 — The first real run

Pick something small and well defined: a missing test, a documentation fix. Write the request as you
would for a colleague, with acceptance criteria if there is any room for interpretation.

```bash
cd ~/code/myapp.al
uv run adws/adw_sdlc.py "Add a test that <specific behaviour>. Acceptance: <what must be true>."
```

Watch the step lines. A run takes the agent's time (two to four minutes for a small change) plus your
checks, and the build step runs the plan's validation commands once itself before the checks run them
again. With a five-minute test suite, expect ten to fifteen minutes. Keep `#:validation` on the planning
commands to your fast commands.

Like `al verify`, a run starts from your default branch, not from what you have checked out. If you are
on another branch, the run's branch will not be based on it: take the change with `git cherry-pick`, or
merge after your branch has caught up. At the end:

- **With a forge:** a pull request, with the plan, the check results and any proof attached.
- **Without one:** a branch in your repository and `agents/<run id>/PR.md` with the same text.
  Look at the change with `git -C ~/code/myapp log -p <branch>`.

Your checkout is as you left it (`git -C ~/code/myapp status`). Merge the branch or the pull request if
you are happy. If the workflow has a `document` step, what it wrote appears in the pull request (or
`PR.md`) under "Documentation".

**If the run stops** (a check will not go green, or the agent says something needs a person), it does
not just fail: it opens a pull request marked `[needs human]` (or writes `PR.md`) saying why it stopped
and what it asks you to do. A strong model can stand in for you at that moment and propose (or take)
the next step: see [Let a stand-in decide when a run stops](#let-a-stand-in-decide-when-a-run-stops).

*Where does the agent itself run?* By default on your machine, in the private copy, with permission to
edit files and run commands there. To put the agent inside the container as well, the image must
contain the agent CLI. The simplest way is a toolchain with the `agent-cli` feature (next section):

```racket
(toolchain nix #:id dev #:packages ("python312" "uv" "git") #:features (agent-cli))
(agent claude-code #:id claude-sandboxed #:permission-mode bypassPermissions)
(environment podman #:toolchain dev #:agent-inside #t #:credentials (claude))
```

and the workflow names that agent with `#:agent claude-sandboxed`. The compiler only accepts an agent
with all permissions when it runs inside a container. The Debian form still works if you prefer it;
the kit installs a pinned claude into it (see *Pinned agent CLIs* above), so it needs no `#:setup`
line for the CLI:

```racket
(environment podman #:base-image "docker.io/library/python:3.12-slim"
             #:packages ("git" "curl" "ca-certificates")
             #:agent-inside #t #:credentials (claude))
```

### Choose where the tools come from

An environment gets its tools in one of three ways:

| You want | Declare | Notes |
|---|---|---|
| the agent and checks on your machine, with a reproducible set of tools | `(environment nix-devshell #:toolchain dev)` (or `#:packages (…)`) | needs Nix on your machine; no container |
| a container whose tools are pinned and match the dev shell | `(toolchain nix #:id dev …)` and `(environment podman #:toolchain dev)` | Nix on the host is optional: without it the image is built in a builder container |
| a container from a Debian image | `(environment podman #:packages ("git" …) #:setup (…))` | apt is not pinned; you write the install lines |

A toolchain is declared once, and the dev shell, the container and the Home Manager module that name it
all get exactly that set, from one generated file `env/toolchain-dev.nix`:

```racket
(toolchain nix #:id dev
  #:packages ("python312" "uv" "git")          ; nixpkgs attribute names
  #:features (browser agent-cli)              ; ready-made bundles, see AL-DSL.llms.txt "Toolchain features"
  #:env (("PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD" "1")))
(environment nix-devshell #:toolchain dev)
(environment podman #:id sandbox #:toolchain dev #:setup ("true"))   ; #:setup lines become a last layer
(environment home-manager #:toolchain dev)
```

`browser` adds Chromium with fonts and the variables that make Playwright and Puppeteer use it;
`agent-cli` adds the CLI of every agent that runs inside an environment using the toolchain; `video`,
`build-essentials`, `docker-cli` and `podman-cli` add what their names say. `al gen` pins nixpkgs in
`env/flake.lock`, which is committed:

```
generated 61 files in /home/you/code/myapp.al (61 changed)
lock: env/flake.lock written (no Nix on this host: built in the builder container docker.io/nixos/nix@sha256:b49cb33f…, store volume al-nix-store-b49cb33f3a7e)
```

When the layer's agent switch (`agents/settings/agent.json`) selects `pi` and a toolchain's `agent-cli`
serves a claude-code agent, `al gen` adds `pi` to that toolchain too, so the image can run pi inside.
pi is built from the locked npm files `env/pi-cli.package.json` and `env/pi-cli.package-lock.json`
(copied from `kit/toolchain/`), on Node ≥ 22.19. To move to a new pi version, update the dependency in
`pi-cli.package.json` and `pi.npm.version`/`pi.minVersion` in `agent-cli.json`, and also `CLI_PINS["pi"]`
in `tools/al` (the Containerfile path). Re-lock with `npm install --package-lock-only --ignore-scripts` in a
directory holding the manifest as `package.json`, copy the lock back to `pi-cli.package-lock.json`, and
set `pi.npm.depsHash` to the output of `prefetch-npm-deps pi-cli.package-lock.json`.

The image is the layer's one image, named after its recipe like every sandbox image
(see [The container: `al sandbox`](#the-container-al-sandbox)): `al-<layer>:<hash>`. With a toolchain the
hash also covers `env/flake.lock` and the toolchain's declaration, so a changed lock or declaration is
built at the next run and an unchanged one never is. `al sandbox LAYER build` builds it now, says how it
built and what each feature costs:

```
$ al sandbox ~/code/myapp.al build
sandbox: al-myapp:4be1c07a92d3 from toolchain `dev` (built with Nix on this host)
  base        412.3 MiB
  browser     604.8 MiB
  agent-cli   221.0 MiB
  image       1.1 GiB
report: agents/sandbox/dev.json
$ al sandbox ~/code/myapp.al build
sandbox: al-myapp:4be1c07a92d3 is up to date (toolchain dev, lock and declaration unchanged)
```

`al verify` and every run's preflight build it too, before anything runs in the container; `doctor`,
`shell`, `status`, `prune`, `push` and `pull` work as for any sandbox image, and the doctor's `fix`
column names the toolchain. `#:nested-engine #t` needs the `#:packages` form and cannot be combined with
`#:toolchain`. To move to newer packages, re-pin and rebuild:

```
$ al sandbox ~/code/myapp.al update
sandbox: env/flake.lock re-pinned (built with Nix on this host)
  nixpkgs_dev: 3f0b4e1 (2026-09-30) → 9c2d7a4 (2026-11-12)
run `al sandbox /home/you/code/myapp.al build` to rebuild
```

Without Nix on your machine both commands run Nix in a builder container pinned by digest, with its
store in a podman volume named after that digest (`al-nix-store-…`). It sees only the layer's `env/`
directory. The volume is never cleaned up for you: `podman volume rm al-nix-store-<…>` frees the space.
`AL_SANDBOX_BUILD=nix` or `=container` forces one way.

The Home Manager module evaluates the same toolchain against your own nixpkgs: the same package names, at
your pin's versions. Claude Code is unfree; the module's header says what to allow.

## Choose models and limit spending

By default every step runs on Claude Opus 5.5: routine steps (classify, commit) and planning, building
and review alike. Claude Fable 5.2 is the opt-in for the heaviest work. Models are grouped in named tiers
on the agent, and prompts and steps pick a tier. To opt in for every machine, write it in the layer
(here with a cheaper `fast` tier for commits):

```racket
(agent claude-code #:models ((fast "claude-haiku-5-5") (base "claude-opus-5-5") (heavy "claude-fable-5-2" #:effort high)))
(command commit #:template commit #:model-set fast)
(review agent #:agent second-opinion)                    ; reviewers on a different agent
(budget limits #:run-usd 5 #:step-usd 2 #:day-usd 50)
```

Which tier a step uses, first match wins:

| | Source | Example |
|---|---|---|
| 1 | an override for this run | `--model-set heavy`, or `AL_MODEL_SET=heavy` |
| 2 | the step itself | `(run build … #:model-set fast)` |
| 3 | the request | a task tag `{heavy}`, or `adw: sdlc heavy` in an issue |
| 4 | the prompt | `#:model-set` on the command (default: `base` for commands, `heavy` for prompts that take a plan) |

Which model a tier means, first match wins:

| | Source | Example |
|---|---|---|
| 1 | a flag, for this run | `--model heavy=claude-fable-5-2` (or a chain for pi: `--model heavy=a/x,b/y`) |
| 2 | an environment variable, for this run | `AL_MODELS="heavy=claude-fable-5-2,base=claude-opus-5-5"` |
| 3 | the local setting of this machine | `al models myapp.al --set heavy=claude-fable-5-2`, or the dashboard's Models panel |
| 4 | the layer | `(agent claude-code #:model-heavy "claude-fable-5-2")` or `#:models ((heavy …))` |
| 5 | the built-in default | `claude-opus-5-5` for `base` and `heavy` (codex: `gpt-5.4-mini`, `gpt-5.4`) |

`--max-cost 3` (or `AL_MAX_COST`) caps one run. The compiler rejects a workflow that could use a tier its
agent does not declare.

The local setting is for switching without editing `agentic.rkt` or typing flags, also for runs that
triggers start. It lives in `agents/settings/models.json`, which is never committed (`al check` reports
it as a problem if it is), and only changes which model id a tier means, never which tier a step uses
or its `#:effort`:

```console
$ al models ~/code/myapp.al --set heavy=claude-fable-5-2
base     claude-opus-5-5      (built-in default)
heavy    claude-fable-5-2     (local setting)
settings: ~/code/myapp.al/agents/settings/models.json (local to this machine, never committed); applies to runs started from now on
```

`al models LAYER` shows the table without changing anything, `--reset heavy` drops one tier's setting
and `--reset` all of them. A tier's value may also be a list of model ids, a chain for the pi agent
(`--set heavy=a/x,b/y`, written as a JSON list; see *A chain of pi models per tier* below). A model id al does not know is accepted with a `note:` and passed to the
agent as is; a tier no agent declares is an error. The dashboard's Now view has the same switch: a
Models panel with one row per tier, its current model and where it comes from, a selector of the known
models (or a custom id) and a Reset button. It writes the same file in the same format.

Runs in flight keep the models they started with; fan-out candidates use their parent's. Every run
records which model each tier meant and why: the `tiers:` line of its summary, `models` in its
`state.json` and its `run.start` event, and the run's page in the dashboard.

**Choose the agent CLI: claude-code, grok or pi.** A layer's `claude-code` agents run on the `claude`
CLI by default. Per layer and per machine you can run them on the `grok` CLI instead; agents of
other kinds (codex, custom, mock) are never switched. Which CLI a run uses (first match wins):
`--agent grok` (or `--agent claude-code`) on `adws/adw_*.py`, then `AL_AGENT=grok`, then the local
setting `agents/settings/agent.json` (`{"agent": "grok", "version": 1}`, never committed, written by
the dashboard's Models panel after a confirmation; no file means claude-code), then the layer's
`(agent claude-code …)`. The choice is read when a run starts and kept in its `state.json`
(`overrides.agent`); a run in flight keeps its agent, and fan-out candidates inherit it through
`AL_AGENT`.

**Or on pi, a local model.** `--agent pi` (or `AL_AGENT=pi`, or the Models panel) runs the layer's
`claude-code` agents on the [pi coding agent](https://github.com/earendil-works/pi-coding-agent) CLI,
which talks to any model pi is configured for, including a model served on this machine (llama.cpp,
Ollama). `kit/runtime/adw_modules/pi_stream.py` runs `pi --mode json` and prints Claude Code
stream-json, so transcripts, the dashboard's journal and the result parser read a pi call unchanged.
The model of each tier is a pi `provider/model` id from `AL_PI_MODEL` (every tier), `--model`,
`AL_MODELS` or the local model setting; else the layer's own `pi` agent (kind `pi`); else the built-in
`PI_TIERS` (`qwen4-local/qwen4-35b-a3b`). `AL_PI_THINKING` sets pi's thinking level (default `low`).
For the `qwen4-local` provider the translator starts the local server (`systemctl --user start
qwen4-server`) when it is not answering. Inside an agent-inside podman environment pi runs in the run's container
(the image installs Node.js and the pi CLI, pinned like grok in `tools/al` `CLI_PINS`), with the
host's `~/.pi/agent/models.json` mounted read-only and the ports of loopback model servers it names
forwarded to the host (`pasta:-T,PORT`), so a local server on 127.0.0.1 is reachable unchanged; the
translator stays on the host. A hosted pi provider works the same way: for `openrouter/…` models (e.g.
`openrouter/meta/muse-ember-1.1:free`) set `OPENROUTER_API_KEY` in the environment of the process that
starts the run (the dashboard's unit, or your shell); it is forwarded into the container by name only
(`-e OPENROUTER_API_KEY`), never its value on podman's command line, and pi's `auth.json` is not mounted. Without a container pi runs on the host, where it has no permission
sandbox: use it where the work tree is a disposable worktree. Preflight checks the agent the run's
switch chose (`pi --version`, `grok --version`), not only the declared one. `al create`, `al author` and `al scout` take `--agent pi` (and
`--agent grok`) too, and the dashboard's create, adopt and reauthor confirmations have an agent
picker (`al dashboard --author-agent pi|grok` sets its default).

**A chain of pi models per tier.** A tier may name an ordered list of pi models instead of one, so a
step gets the stronger hosted model when its provider takes the call and a working local model when it
does not:

```console
$ al models myapp.al --set heavy=openrouter/meta/muse-ember-1.1:free,inkling2-local/inkling-2-mini,qwen4-local/qwen4-35b-a3b
```

The local setting then holds a JSON list (`{"models": {"heavy": ["openrouter/meta/muse-ember-1.1:free",
"inkling2-local/inkling-2-mini", "qwen4-local/qwen4-35b-a3b"]}, "version": 1}`); `--model` and
`AL_MODELS` take the same comma form (`heavy=a/x,b/y,base=c/z`: an item without `=` continues the
previous tier's chain), and so does the Models panel's custom field. The first model is the route.
When pi or the provider refuses a pi call, the call is retried once on the next model of the chain.
A refusal is one of these codes, read from pi's error (never the task's own output): `limit:rate`
(429, too many requests), `limit:quota` (402, insufficient credits), `provider:overloaded` (5xx),
`provider:auth` (401/403), `provider:unreachable` (no network, connection refused) and
`provider:local-server` (the `qwen4-local` / `inkling2-local` server did not come up within
`AL_PI_SERVER_WAIT` seconds). A task failure (pi ended without an answer, a too-long context, a
failing tool) never hops. The chain is walked once, forward only: a refusal on its last model fails
the step as before. Each hop is recorded like the Claude fallback: `ranOnFallback {from, to, reason}`
on the step and the agent call, a `model.fallback` event, and, when the provider names a reset time
(`Retry-After`, `X-RateLimit-Reset`), that model in `agents/model-limits.json`; until then calls skip
it and start on the next model of the chain. `AL_PI_MODEL` overrides every tier and turns chains off.
A chain is only for the pi agent: a run whose workflow has an agent with that tier that does not run
on pi (a `claude-code` agent without `--agent pi`, a codex agent) refuses to start with a message
that says so, and `al models` prints a note when a chain is set. Moving between `inkling2-local` and
`qwen4-local` swaps the GPU server (`inkling2-server` and `qwen4-server` conflict through systemd
`Conflicts=`), so each such hop may wait for a server start. The values of `OPENROUTER_API_KEY` are
redacted from a pi call's error, transcript, `stderr.log` and `output.txt` before anything is recorded.

On grok, the model of each tier is a `grok-…` id given for that tier by `--model`, `AL_MODELS` or the
local model setting; else that tier of the layer's own `grok` agent when it declares one (the agent of
the limit fallback below, which the switch then uses); else the built-in table `GROK_TIERS`: `base` →
`grok-4.7-build-fast`, `heavy` → `grok-4.7` (any other tier → `grok-4.7`). A model id that is not a
grok id is ignored for a grok call. A step the switch sent to grok is recorded with `agent: "grok"`,
`agent_kind`, `model` and `agent_from` (`--agent`, `AL_AGENT` or `local setting`) on the step record
and the agent call, and no `ranOnFallback`; the dashboard's step page shows a neutral line
"agent grok (grok), model grok-4.7; the layer's chosen agent (local setting)". The Claude
subscription threshold (`#:limit-stop-percent`) is not applied to a call that runs on grok by choice.

One resolver (`models.route`, with `models.after_limit` for the hops) decides every call, so the
switch and the limit fallback never disagree:

| The call ran on | Refused at a usage or rate limit |
|---|---|
| claude-code, Fable (choice claude-code) | retried once on Opus 5.5 |
| claude-code, Opus 5.5, the layer declares a `grok` agent | retried once on that grok agent, strongest tier, unless the run has a cost limit: then the step stops and the step record's `fallbackRefused` says why (grok reports no cost) |
| claude-code, Opus 5.5, no declared `grok` agent | the step stops |
| grok, chosen by the switch | the step stops with the error: grok is the end of the chain, with no hop back to Claude and no loop |
| grok, reached by the fallback | the step stops |
| pi, a tier with a model chain | refused by the provider or pi (see the codes above): retried once on the next model of the chain; a refusal on the last model, or any task failure, stops the step as before |

Sandbox: the agent-inside image of a workflow with a `claude-code` agent installs the grok CLI
too when the layer can use grok, that is when it declares a `grok` agent or its local agent setting
(`agents/settings/agent.json`) is grok at `al gen`; a claude-only layer's image does not download
it (switching to grok later needs `al gen` and a rebuild). The CLI is release `1.0.106`, downloaded from `x.ai/cli/` and checked by its sha256 for the image's
architecture (`al gen` writes the line into `env/Containerfile` from `tools/al` `CLI_PINS`; a failed
download, a wrong sha256 or a wrong `grok --version` fails the image build with an `al:` error, see
*Pinned agent CLIs*). A `#:setup` line that contains `x.ai/cli/` replaces it. When grok is
chosen but the CLI is not where the call runs, the step fails with a clear error ("the grok CLI is
not available …: install it …, or set the agent back to claude-code"); a sandboxed agent is never
moved to the host. Flags the installed CLI does not list in `grok --help` (`--add-dir`,
`--no-memory`) are left off. Keys: al reads no key to make the call; the values of `XAI_API_KEY` and
`GROK_API_KEY` are redacted from a grok call's transcript, logs and records. With `#:agent-inside #t`,
and only when the layer declares a `grok` agent or the run's switch chose grok, the run's container
gets `~/.grok/auth.json` read-only (when it exists) over a writable `~/.grok`, and
`XAI_API_KEY` / `GROK_API_KEY` by name only, whichever is set; a claude-only run gets neither.
Each login folder in the container (`~/.claude`, `~/.grok`) is a tmpfs owned by the run user with
mode 0700, so no other user in the container can write it. The run's copies of the logins,
`agents/<run>/credentials/`, are deleted when the run ends; the host's own login files stay. A remote
self-run (`host.py start`) gets `XAI_API_KEY` / `GROK_API_KEY` from the host's env file, by name and
in its environment only, when grok is in use (the run's switch chose it or the layer declares a
`grok` agent), the same way as the other agent keys.

**When Fable hits its usage limit.** An agent call of a `claude-code` agent that is routed to
`claude-fable-5-2` and refused at a usage or rate limit (a provider "usage limit reached" message
counts) is retried once on `claude-opus-5-5`. The retry never goes below Opus 5.5 and is never used
for other agents. It is recorded as `ranOnFallback` (`{from, to, reason}`, for example
`reason: limit:seven_day` or `limit:provider`) on the step record in `state.json` and on the agent
call, and written as a `model.fallback` event. When the limit's reset time is known, it is kept in
`<layer>/agents/model-limits.json` (`{"version": 1, "models": {MODEL: {"until", "reason", "run",
"step", "at"}}}`), beside `subscription-usage.json`, and later calls skip Fable and go straight to
Opus 5.5 until that time. The file is local to this machine and never committed; deleting it clears
the memory. `agents/settings/models.json` is never edited, so `al models --reset` stays your choice.
A run that stopped on Fable's limit is resumed on the fallback by the decider, the stand-in and
`al assign`, whose summary reads
`resume from STEP on the fallback model claude-opus-5-5 (Fable usage limit)`. The dashboard's step panel shows the note (see [the dashboard's README](../kit/dashboard/README.md)).

**When Opus 5.5 hits its limit too.** An Opus 5.5 call refused at a usage or rate limit (the
original route or the Fable fallback) is retried once on the layer's agent with the id `grok`, for
example `(agent custom #:id grok #:command "…" #:models …)`, on that agent's strongest tier (`heavy`,
else `base`); its command, models and own way of reading its key are used unchanged. It is recorded
as `ranOnFallback: "grok (opus usage limit)"` on the step record in `state.json`, as
`{from, to, reason, agent}` on the agent call, and as a `model.fallback` event; the dashboard's note
reads "ran on fallback model grok (opus usage limit)". A limit or any error on the Grok call stops
the step as before, with no further hop. A layer without a `grok` agent behaves exactly as before:
the Opus limit stops the run. This is an explicit exception to the Opus 5.5 floor, decided by the
project owner and scoped to limit fallbacks in al's router
(`models.LIMIT_FALLBACK_AGENTS`). The hop is decided by the same resolver as the agent switch above
(`models.route` / `models.after_limit`). Grok is never selected by normal routing (only by this
fallback, or by the agent switch when you choose it), and `FALLBACK_MODELS` still only maps Fable to
Opus 5.5. Keys: al reads no key to make the call; it passes the
environment to the grok agent's own command, which reads `XAI_API_KEY` from the environment or
`~/.claude/.env`. The values of `XAI_API_KEY` and `GROK_API_KEY` are redacted from that call's
transcript, logs and records.

A run that goes over a limit stops and hands over like any other stopped run: a `[needs human]` pull
request with the reason `budget:run: spent $X of $Y`, and the work so far kept. When today's limit is
reached, new runs refuse to start (exit code 3).

### The ship-without-review limit

An auto review option (`(review auto …)`) ships a run with no person when every rule of its gate
holds. One rule is the size of the change: at most `#:max-diff-lines` changed lines. A larger diff
goes to a person with the reason `diff-too-large:N>LIMIT`, which `al runs` and the dashboard show as
`diff 2500 lines > limit 2000 (review option zero-touch), 31 files changed`.

`al review LAYER` shows the limit of each auto review option and where it comes from: the layer
definition, al's default (the definition does not write `#:max-diff-lines`), or a local override:

```console
$ al review ~/code/myapp.al
zero-touch: max-diff-lines 2000 (layer definition)
settings: ~/code/myapp.al/agents/settings/review.json (local to this machine, never committed); applies to every gate from now on

$ al review ~/code/myapp.al --set zero-touch=3000 --who Ada
zero-touch: max-diff-lines 3000 (local override; declared 2000)
settings: ~/code/myapp.al/agents/settings/review.json (local to this machine, never committed); applies to every gate from now on

$ al review ~/code/myapp.al --reset zero-touch
zero-touch: max-diff-lines 2000 (layer definition)
settings: ~/code/myapp.al/agents/settings/review.json (local to this machine, never committed); applies to every gate from now on
```

`--set ID=N` takes a whole number from 1 to 50000 and can be given several times; `--reset ID` drops
one option's override and `--reset` alone all of them (a broken file too). `--who` records a name
other than your login name, `--json` prints the options as JSON. The override lives in
`agents/settings/review.json`, with who set it, how and when. It is local to this machine and never
committed (`al check` reports it as a problem if it is), so `EXPLAIN.md` keeps stating the declared
limit. It changes this one number: the checks, the review, the allowed classes and the protected
paths stay as they are. Every gate prints the limit it decides with, `gate: max-diff-lines 3000
(local override; declared 2000)` or `gate: max-diff-lines 2000 (declared)`, into the run's log. A file
that cannot be read never raises a limit: the declared value applies and the gate's line says the
setting was ignored.

A layer whose gate does not read the local limit yet (it was generated before the setting existed)
refuses the change with `al review: refused: this layer's gate does not read the local limit: run
`al gen LAYER``, exit code 2, and writes nothing; an override that is there anyway is shown as
`zero-touch: max-diff-lines 2000 (layer definition; the local override 3000 is not read by this
layer's gate: run al gen)`. `al runs LAYER` ends with the same lines, prefixed `limit:`, and
`al explain LAYER` with them under `Ship without review, on this machine`. The dashboard's layer
page has the same switch: the "Ship without review" card lists every auto review option with what
it ships by, its limit, its allowed classes and its required checks, each with its source, and
changes or resets the limit after a confirmation.

### The Bash time limit of an agent step

Claude Code's Bash tool stops a command at a time limit: on its own 2 minutes for a call that names
no timeout and 10 minutes at most. You would raise it in your `settings.json`, but a step's `claude`
process is started with al's own environment and does not read your `settings.json`. So al sets the
limit for every agent call, with built-in defaults:

- build, test and check steps: 45 minutes at most, 10 minutes for a call that names none;
- every other step: 20 minutes at most; a call that names none keeps Claude Code's own 2 minutes.

A step counts as build, test or check when its command's template is `build`, `implement`, `test`,
`resolve-test`, `e2e-test`, `run-plan` or `plan-build-improve`, or when the call is the resolve agent
of a `check` step. Declare other values, in minutes, for the whole layer on the agent and for one
step on the step (a run step, or a check step for its resolve agent):

```racket
(agent claude-code #:bash-timeout-min 60 #:bash-default-timeout-min 15)
…
(run build #:command implement #:args ("$plan") #:bash-timeout-min 90)
```

Each of the two values is decided on its own, first match wins: the step, the layer (the agent), a
`BASH_MAX_TIMEOUT_MS` / `BASH_DEFAULT_TIMEOUT_MS` already in the environment the run was started in,
the built-in default. A default longer than the maximum is cut to the maximum. Both keywords take a
whole number from 1 to 240; anything else stops `al check` and `al gen`, e.g. `(agent claude-code):
#:bash-timeout-min must be 1–240 minutes (got 0)`. A maximum above the agent's `#:timeout` (the wall
clock of a step, 9000 seconds by default) gains nothing.

The limit applies to agent steps started after the layer is regenerated (`al gen`), not to a step
that is already running, and only to claude-code agents: codex and custom agents have no such
setting. Build, test and check prompts also have a "Long commands" section, which tells the agent to
start a long suite in the background with a log, wait for it in a loop and never split it by hand.
The dashboard's step page shows the limit and its source, e.g. `Bash limit: max 45 min, default 10
min (built-in default)`. al passes the two values to the CLI as `BASH_MAX_TIMEOUT_MS` and
`BASH_DEFAULT_TIMEOUT_MS`, in milliseconds; the names were checked against Claude Code 2.1.326.

## Step 10 — Hand out work without typing commands

**A task file.** Add lines to `tasks.md` in the layer folder:

```markdown
## readme-note
- [ ] Add a note to the README about running the tests {sdlc}
- [>] Mention the lint command in that note {sdlc}
```

`[ ]` is ready, `[>]` waits for the task above it, and the tag in braces names the workflow. Then:

```bash
uv run adws/triggers/trigger_cron.py --once     # one pass
uv run adws/triggers/trigger_cron.py            # keep polling
```

Each task is claimed, run, and marked `[x]` with the run id, or `[!]` with the reason.
`uv run adws/triggers/trigger_cron.py --once --dry-run` rehearses this with the stand-in agent and charges nothing.

**Issues on a forge.** Declare `(forge github #:repo "you/myapp")` or
`(forge forgejo #:host "https://…" #:repo "you/myapp")`, a `(prompt-input issue)`, and either
`(trigger webhook)` (run `adws/triggers/trigger_webhook.py` and point the forge's webhook at it, with
the secret in the environment variable the layer names) or `(trigger forge-actions)`, which generates a
CI workflow file under `forge/` for you to copy into your repository. Runs comment on the issue when
they start and finish.

**Voice.** Declare `(voice kokoro)`, `(prompt-input voice)` and `(trigger voice)`, then run
`adws/triggers/trigger_voice.py`. Speech is recognised and spoken locally. To talk with the dashboard
about runs instead, and approve what it proposes with a click, see
[Talk to the dashboard](#talk-to-the-dashboard).

## Step 11 — Add proof

What a reviewer, human or agent, can judge depends on the evidence. Declare what your checks produce
and collect it on the check that produces it:

```racket
(artefact junit  #:glob "reports/*.xml")
(artefact image  #:id screenshots #:glob "e2e-results/*.png")
(artefact video  #:id recording   #:glob "e2e-results/*.webm" #:keyframes 8)
…
(check e2e #:cmd e2e #:resolve resolve-test #:collect (log screenshots recording))
```

For anything a user can see, add an end-to-end command to your codebase that drives the real
application and saves screenshots or a video; the two demo applications show one way
([`tests/webdemo/app/e2e`](../tests/webdemo/app/e2e)). On Forgejo the pictures are attached to the pull request.

What each kind of proof looks like, with real recordings you can play: [ARTEFACTS.md](ARTEFACTS.md).

### Proof plan, pre-approvals and `al approve`

A plan ends its *How it is proven* with a **Proof plan** table: one row per criterion, the command
and test ids that prove it, what it writes, and what it needs.

```markdown
### Proof plan
| # | Criterion | Proven by | Writes | Needs |
|---|---|---|---|---|
| C1 | the run page shows the proof | `uv run pytest -q` `tests/test_page.py::test_proof` | shots/*.png (3) | tool:chromium |
```

Right after the plan, the step `prove` (no agent) checks that every criterion can be proven where the
run runs. `tool:chrome`, `tool:chromium`, `tool:google-chrome` and `tool:playwright` are one browser
family: whichever of `google-chrome`, `google-chrome-stable`, `chromium` or `chromium-browser` is
installed meets them, and the row records which binary it found; a `playwright` command also meets
`tool:playwright`. When one cannot, the run stops **before the build** and names the party who can clear it:
the **layer author** (a declaration is missing, e.g. an image limit below the screenshots the plan
writes; the stop prints the exact declaration to add), an **approver** (a decision only a person may
take, such as new vocabulary), or a **person** (the operator: it cannot be proven here at all). A plan
without the table changes nothing. Files a criterion writes for this run only go under
`.al-proof/` and are named `proof:GLOB` in the Writes column; they reach the reviewers without a
layer change ([ARTEFACTS.md](ARTEFACTS.md#run-scoped-proof-and-what-the-evidence-step-adds)).

**Pre-approve when you start.** `al run … --approve WHAT [--who NAME]` approves, for this run only, a
decision only a person may take, so `prove` does not stop for it. WHAT is `vocabulary`, `edit:PATH` or
`dependency:NAME`; repeat the flag for more than one. `--who` defaults to your login name. The approval
is recorded with who and when. The gate is unchanged: an edit of a protected path still goes to a
person.

```bash
tools/al run ~/code/myapp.al /change add a search command --approve vocabulary --approve dependency:rapidfuzz
```

**Clear a stop afterwards.** A run stopped for an approver resumes from the step that stopped once you
approve what it asks for:

```text
usage: al approve [-h] [--all] [--note TEXT] [--who NAME] layer RUN [WHAT ...]
```

```bash
$ tools/al approve ~/code/myapp.al b1000005 vocabulary
approve: approved vocabulary for run b1000005; resuming from step prove
$ tools/al approve ~/code/myapp.al b1000002 vocabulary
al approve: refused (not-stopped-for-an-approver): run b1000002 is failed, stopped for the layer author; only a run stopped for an approver takes an approval
```

Exit: 0 resumed, 1 refused (unknown run, or not stopped for an approver), 2 bad use (e.g. an approval
that is not of the three forms, or neither WHAT nor `--all`). `--who NAME` defaults to
`AL_APPROVED_BY`, else your login name. The dashboard's **Approve** button does the same. `--all`
approves everything the run waits for: see [Approving an escalation](#approving-an-escalation).

The run summary has a `proof:` line for a plan with the table: what the Proof plan came to, or where
the run stopped and for whom:

```text
proof:     3 criteria, 3 proven; 1 round; 2 debt tasks filed
proof:     stopped at prove: needs-declaration (layer author)
```

### Approving an escalation

Some runs under **Needs you** wait for one thing only: your approval. The runtime works out, for
every stopped run, whether that is so, what exactly you would approve, the step the run resumes from
and what happens after (`adw_modules/approvable.py`). You then approve and resume in one step, from
the dashboard or the command line.

What can be approved:

- what a plan's Proof plan needs with `approval:…` (`vocabulary`, `edit:PATH`, `dependency:NAME`): the
  run stopped at `prove`, one item per approval;
- protected paths the `evidence` step found the run changed: one item for all of them;
- a proposal of the stand-in that waits for an answer: approving it is the answer `go`;
- a "needs a person" item of give-to-an-agent (a `REQUIRES HUMAN` blocker of the review, a protected
  path): offered only when the plan can start once it is approved; the approval then starts that plan;
- the `approve` step of an integration run whose checks and review passed;
- the protected paths the gate named for a handed-over run whose review passed, **once the gate takes
  approvals**. It does not yet: `kit/runtime/adw_modules/review.py` is a protected path, and a person
  has to wire it. Until then this item is never offered, and a run you resumed after approving
  protected paths at the `evidence` step still ends handed over at the gate, now reviewed: a person
  merges its pull request.

What is never approvable here: a stop for the layer author or the operator (`needs-declaration`, a
tool this machine does not have), a spending or usage limit, a git-integrity failure, a workflow that
changes the layer, and a promotion (that is `al promote`). A failing check, a login failure or a time
limit is not an approval either: give such a run to an agent, or start it again.

**In the dashboard.** The Needs-you view has a chip **waiting for approval (N)** that keeps only these
runs. Each such row has **Approve & resume** with what it approves beside it, and **Approve & resume
all N** does the same for every shown run of one layer. A run's page starts with a banner, "This run
waits for your approval", with the same button. The button opens a confirmation that lists every item
in full, where the run resumes and what happens after; you give your name (remembered in the browser)
and, when you want, a one-line note. A run whose process is alive, or whose state changed since the
page drew it, is refused and nothing is recorded.

**From the command line.** `--all` lists the items, approves them and resumes the run:

```bash
$ tools/al approve ~/code/myapp.al 4ddebf7e --all --who ana --note "agreed in review"
approve: run 4ddebf7e waits for your approval of 1 item(s):
approve:   vocabulary: needed by C1: the tests pass
approve: after:     resume from prove
approve: approved vocabulary for run 4ddebf7e; resuming from step prove
```

Give either WHAT … or `--all`, not both; `--note TEXT` goes with `--all` or `ship`. Exit: 0 resumed
(or merged or shipped, below), 1 refused (`al approve: refused (REASON): …`, e.g. `not-waiting` with
why nothing is offered, or `running`), 2 bad use.

**A gate stop that only needs your yes.** A run can pass its checks and its review and still be handed
to you by the gate: the diff is larger than the review allows (`diff-too-large:N>M`), its class is not
one the gate ships (`class-not-allowed:CLASS`), or the ship failed and fell back to a pull request
(`ship-failed:…`). Nothing is wrong with the work; the gate asked for a person. Under Needs you such
a row has **Approve & merge** (the target is a stage branch agents may merge into) or **Approve &
ship** (the run has a pull request, or the target is a branch only a person merges), and **Approve &
ship all N** takes every shown run of one layer. The confirmation lists exactly what you approve: the
gate's reasons, the size of the diff and the changed files, the target branch or the pull request,
and every check with its state. From the command line the one word `ship` does the same (and so does
`--all`):

```bash
$ tools/al approve ~/code/myapp.al f4000001 ship --who ana --note agreed
approve: run f4000001 waits for your approval of 1 item(s):
approve:   diff-too-large:3148>400: 3148 lines in 1 file(s) → integration; checks: 1 passed
approve:   target:    integration
approve:   diff:      3148 lines, 1 file(s)
approve:     shelf_f4000001.py
approve:   checks:    test passed
approve: after:     the run's branch is merged into integration (fast-forward)
approve: approved by ana: chore/f4000001-ship-fixture is merged into integration (70feac6)
```

The usage line is the one above (`usage: al approve [-h] [--all] [--note TEXT] [--who NAME] layer RUN
[WHAT ...]`), with `ship` as WHAT. The approval is recorded in the run's `state.approvals` as
`ship:<reason>` with who, when, how and the note, and in its events (`approval.granted`, then
`ship.approved` with what was done). Then the runtime acts, never the dashboard:

- **a merge** only into a stage branch agents may merge into, never into the default branch or the
  final stage, and fast-forward only, so what lands is exactly the commit the gate judged; the run is
  settled as landed. When that stage branch is checked out in a working tree, the result goes to
  `al/ship/STAGE` and the answer names the `git merge --ff-only` to run;
- **a pull request** the run already has is kept, or one is opened where the forge takes pull
  requests; the run is settled as shipped to it and listed as landed once git shows it;
- **anything else** (the default branch, a stage only a person merges into) is settled as shipped by
  its commit: a person merges the branch.

It is never offered when the review rejected the run, when a check failed, did not run or is stale
(`checks-not-green`), when the gate also named a protected path (that is Approve & resume, above), for
a spending limit, a `REQUIRES HUMAN` blocker or a workflow that changes the layer, when someone
changed the run's branch since the gate judged it (`branch-changed`), or when the stage branch moved
(`target-moved`: give the run to an agent, or merge it by hand). A refusal says why and records
nothing:

```bash
$ tools/al approve ~/code/myapp.al f4000001 ship --who ana
approve: run f4000001 does not wait for an approval: checks are not all green: test failed
al approve: refused (checks-not-green): checks are not all green: test failed
```

A layer generated before this needs `al gen` first (the command says so).

Every approval is recorded with who, when, how (`cli` or `dashboard`) and the note, where the runtime
already reads it: `state.approvals` of the run, `agents/<run>/assign.json`, the answers of the
stand-in's decision, or an integration's `approval.json`. An approval of protected paths holds for
that run only and is marked for the gate; an approval given at the start (`al run --approve`) or
with `al approve LAYER RUN WHAT` never lowers the gate. Nothing ships because of an approval, with
the one exception above (`ship`, which is the yes the gate asked for): the resumed run goes on
through its checks, its review and the gate.

## Step 12 — Let small things ship by themselves

Only after a streak of runs you merged without changes. A workflow may ship without you when its review is
`auto`, and the compiler insists on the safety net:

```racket
(review auto #:id zero-touch #:reviewers 2
        #:artefacts (log screenshots recording)
        #:require-checks (lint test e2e)          ; proven on the final result (a pass on the same tree is reused)
        #:allowed-classes (chore bug)             ; features still go to you
        #:max-diff-lines 300
        #:ship merge)
```

The workflow needs at least one check before its review, and a container in its environment. A change
then ships only if both reviewers approve **and** every rule holds; anything else becomes a pull
request for you, with the reasons listed.

A review whose reviewers refuse in every round ends `rejected`
(`step review (review) rejected: fail after N round(s): …`), and the run still reaches its ship step,
where the gate hands the work to you. Such a run, or any run whose gate fell back, ends
`status: handed-over` with exit 0. Its summary prints the review line
(`review:    rejected (auto) after 3 round(s), 2 blocker(s)`) and a `handoff:` line with the reasons.
It sends `needs-human` notifications, and the dashboard shows it in amber, not as passed.

Before turning this on:

- [ ] `al verify` passes for every command in `#:require-checks`.
- [ ] Protected paths cover CI, migrations, permissions code, lock files and anything you would never
      want changed unseen.
- [ ] Your tests would fail if the thing you care most about broke. (For a multi-customer system:
      a test that proves one customer cannot see another's data.)
- [ ] You have looked at what the reviewers say on a few human-reviewed runs.

### Checks that need a container engine

Integration tests that build or start containers skip inside an ordinary sandbox: it has no
container engine. The check still exits 0 and the gate would count it as green. Two things fix that.

**Give the sandbox an engine of its own**, and make a skip for that reason fail the check:

```racket
(environment podman #:id box #:packages ("git" "python3-pytest") #:nested-engine #t)
(adw zte #:environment (worktree box) #:review zero-touch
  (steps (run plan #:command plan #:args ("$prompt"))
         (check test #:cmd test)
         (check engine-test #:cmd engine-test #:forbid-skip-reason "no podman")
         (review) (ship)))
```

`al gen` adds the engine to the image and writes its configuration next to the Containerfile:

```text
$ cat notes.al/env/Containerfile
# Generated by al from agentic.rkt — do not edit.
FROM docker.io/library/debian:stable-slim
RUN apt-get update && apt-get install -y --no-install-recommends git python3-pytest podman fuse-overlayfs && rm -rf /var/lib/apt/lists/*
COPY al-engine/ /etc/containers/
ENV HOME=/tmp/home
ENV ANDROID_USER_HOME=${ANDROID_USER_HOME:-/tmp/home/.android}
RUN mkdir -p /tmp/home && chmod 1777 /tmp/home
WORKDIR /work
```

The inner engine stores everything in a volume of its own per run, cannot see your containers, images
or socket, and everything it starts stays inside the run's network and memory, CPU and process
limits. The container gets `/dev/fuse` and that volume, nothing else: every capability stays dropped.
It has one uid inside, so an inner image whose process switches user (postgres, for one) does not
run. `docs/DESIGN.md`, "An engine for the sandbox", lists every flag and why.

`al sandbox notes.al doctor --env box` and every run's preflight check the engine (`engine:*` rows).
Until a person has applied the one-line change to the protected `envs.py` that passes the engine's
flags (see `docs/DESIGN.md`), the run's container has no `/dev/fuse`, and a run is refused before its
first step. The preflight then fails on the `engine:fuse` row, and its fix reads: "the protected kit/runtime/adw_modules/envs.py does not pass the nested-engine flags yet: a person applies the change in docs/DESIGN.md "An engine for the sandbox"; until then this environment cannot run".

An `engine:userns` miss means the host does not let the container create a user namespace
(`user.max_user_namespaces`, or `kernel.apparmor_restrict_unprivileged_userns=1` with a container
profile that does not allow it). al never turns AppArmor or seccomp off to get around it.

**Or run one check somewhere else.** `(check engine-test #:cmd engine-test #:in engine)` runs that
check in the run's worktree inside another podman option (its own container, e.g. one with
`#:nested-engine #t`) or a nix-devshell option (on your machine), instead of the workflow's own
stack. The gate's re-run of the same command runs there too. For a workflow that ships without you a
check `#:in` a nix-devshell option runs outside the sandbox, and the compiler says so:

```text
$ al compile notes.al > /dev/null
al: warning: workflow zte ships without a person, but check engine-test runs #:in nix-devshell (a nix-devshell environment), outside its podman sandbox
```

**Skipped tests are counted.** Every check records how many tests were skipped and why, from the output
of pytest (`-rs` prints the reasons), `go test -v`, `cargo test` or mocha, or from the JUnit report it
collects. The run summary shows them next to the exit code, the dashboard puts an `N skipped` badge
next to it, and the reviewers get them in their artefact list:

```text
checks:    test=0 (3 skipped: no podman ×2, needs network ×1)
```

`#:max-skipped N` fails a check when more than N tests were skipped; `#:forbid-skip-reason "TEXT"` when
a test was skipped for a reason that contains TEXT. `al explain` says so
(`check engine-test: run the engine-test command; fails when a test is skipped because of "no podman"`).
A broken rule turns the check's exit 0 into 1 and ends its log with the reason, which the resolve agent,
the gate's re-run and you all see:

```text
SKIPPED [1] test_engine.py:3: no podman
SKIPPED [1] test_engine.py:7: no podman
SKIPPED [1] test_engine.py:11: needs network
========================= 1 passed, 3 skipped in 0.02s =========================

al: check test fails: 2 tests skipped because "no podman", forbidden by #:forbid-skip-reason "no podman"
```

With a rule set, output al cannot read fails the check too, with a line that says what to add
(`pytest -rs`, `go test -v`, or `#:collect` a JUnit report): a gate never passes on tests it could not count.

**al's own gate.** al's `zte` runs the sandbox, isolation and nested-engine suites of the runtime as
the check `test-podman`, `#:in` a nix-devshell option on the host, with
`#:forbid-skip-reason "podman is not installed"`, and its zero-touch review names `test-podman` in
`#:require-checks`. They do not run in a nested engine because they need what the nested engine
leaves out by design (`docs/DESIGN.md`, "An engine for the sandbox"): the cgroup freezer for
`podman pause`, cgroup limits for memory, CPU and processes, a user-mode network with `/dev/net/tun`
for published ports, and a subuid range, whose setuid `newuidmap` needs `no-new-privileges` off.
`test-runtime` still runs in the run's container and still lists their skips. On disk, the git test
image and the engine image are each built once per session from a local `python:3.12-slim` with one
`apt-get install git`, and nothing is pulled. The label shim removes everything the session built,
and leftovers older than six hours go when the next session starts, so nothing accumulates on the
host.

### Run only the checks a change needs

A workflow runs every check it lists for every change: in its check steps, again in each review
round, and again at the gate. For a change to a README that is an hour of suites nothing in the
change can affect. Two things bring the cost down to what the change needs.

**The same check never runs twice on the same tree.** This needs nothing from you. Every result is
recorded with a hash of the worktree's content; when the same command is asked for again on an
identical tree (the gate after a passing check step, a review round that changed nothing), the
pass is used again and shown as `reused from STEP, same tree HASH`. A command whose answer can
differ between two runs on the same files says so, and is then always run:

```racket
(cmd load-test "./scripts/load-test.sh" #:reuse #f)
```

**A command says what it covers, and a workflow asks for the affected checks only.**

```racket
(codebase #:root "../myapp" #:languages (python)
  (cmd suite-a "sh a/test.sh"    #:covers ("a") #:always #f)
  (cmd suite-b "sh b/test.sh"    #:covers ("b") #:always #f)
  (cmd docs    "sh check-docs.sh" #:covers ("README.md" "docs") #:always #f)
  (cmd lint    "ruff check"      #:covers ("a" "b")))          ; #:always #t is the default
```

`#:covers` lists directories, files or globs (`"*.md"`, `"docs/**"`) relative to the repository
root. `#:always #f` means: where affected checks are asked for, run this one only when a changed
path is under what it covers. Without `#:always #f` a command runs for every change, so a layer
that declares nothing behaves as before. A workflow asks in one of three places:

```racket
(check tests #:cmds affected #:resolve resolve-test)   ; one check step per cmd with #:covers, named after it
(check e2e #:cmd e2e #:when-affected #t)                ; one step
(review auto #:id zero-touch #:require-checks (suite-a suite-b docs) #:require affected #:ship merge)
```

The runner compares the paths the run changed (against the branch it started from; in a review
round, since the check last passed) with the declared coverage. A check it does not run is
recorded as **not affected**, with the reason and the paths compared, never as passed. A run that
changed `a/x.txt` only:

```text
[adw afec0001] step suite-a (check) passed: exit 0, log agents/afec0001/checks/suite-a.1.log
[adw afec0001] check suite-b not run: not affected (no covered path changed; 1 paths compared)
[adw afec0001] step suite-b (check) not affected: not affected: no covered path changed (1 paths compared)
…
checks:    docs=not affected (no covered path changed; 1 paths compared), suite-a=0, suite-b=not affected (no covered path changed; 1 paths compared)
gate:      suite-a=reused from suite-a, same tree 428c44f0, suite-b=not affected (no covered path changed; 1 paths compared), docs=not affected (no covered path changed; 1 paths compared)
```

It is careful where it cannot know. Every check runs, and the record of each names the path that
caused it, when

- the change touches the agentic layer itself (`the change touches the agentic layer (agentic/commands/plan.md)`),
- a changed path is covered by no check (`other/x.txt is covered by no check`),
- a changed file is declared by two or more `#:always #f` checks (`shared/util.py is declared by several checks (suite-a, suite-b)`),
- or the changed paths cannot be computed.

**Making a documentation change cheap.** Because a path no check covers runs everything, a README
change is not made cheap by leaving the README out. Give the documentation paths a cheap check of
their own, as `docs` above (a link checker, a spelling check, `true` if you have nothing better).
A run that only reorganised `README.md` then runs that one command, once, and ships:

```text
checks:    docs=0, suite-a=not affected (no covered path changed; 1 paths compared), suite-b=not affected (no covered path changed; 1 paths compared)
gate:      suite-a=not affected (no covered path changed; 1 paths compared), suite-b=not affected (no covered path changed; 1 paths compared), docs=reused from docs, same tree a4003e51
review:    pass (auto) after 1 round(s)
ship:      merge -> main (shipped=True)
```

**The gate.** By default (`#:require all`) the gate accepts nothing less than a passing result for
the exact tree that ships: it reuses a pass recorded for that very tree, and runs every other
required command, also the ones a check step recorded as not affected. A pass on an earlier tree
is never used, even when nothing the command covers changed since. `#:require affected` lets the
gate record a required `#:always #f` command as not affected instead, which is what makes the
README change above ship without a code suite. It is your decision, and the compiler says what it
costs when the workflow merges without a person:

```text
al: warning: review `zero-touch` has #:require affected and #:ship merge: a required check no changed path touches is not run before the change ships without a person; a wrong #:covers then ships unproven code
```

**Where you read it.** In the run summary, as above. In the pull request: a section is appended to
`PR.md`, or posted as one comment on the run's pull request:

```markdown
## What the checks proved

| Check | Where | Result | Evidence |
| --- | --- | --- | --- |
| `suite-a` | suite-a | not affected (no covered path changed; 1 paths compared) | 1 paths compared, tree `a4003e51` |
| `suite-a` | gate | not affected (no covered path changed; 1 paths compared) | 1 paths compared, tree `a4003e51` |
| `suite-b` | suite-b | not affected (no covered path changed; 1 paths compared) | 1 paths compared, tree `a4003e51` |
| `suite-b` | gate | not affected (no covered path changed; 1 paths compared) | 1 paths compared, tree `a4003e51` |
| `docs` | docs | passed | log `agents/afec0005/checks/docs.1.log`, tree `a4003e51` |
| `docs` | gate | reused from docs, same tree a4003e51 | log `agents/afec0005/checks/docs.1.log` |

Paths compared:

- `README.md`
```

(The "Checks" list in the pull request body itself still prints `exit 0` and a
`NAME.not-affected.log` for a check that was not run; the table is what to read.) On the
dashboard's run page a step that was not run is shown as `not affected`, and the outcome has the
same table under "What the checks proved". `al explain` says what each command covers and which
steps run only when affected; `al verify` and `al sandbox doctor` list the checks that declare no
`#:covers` and the source paths no check covers (Step 7).

*If it goes wrong:*

| Symptom | Usual cause | Fix |
|---|---|---|
| `#:always #f needs #:covers: without declared paths the command would never run` | a selective command without paths | add `#:covers`, or drop `#:always #f` |
| `#:cmds affected, but no codebase cmd declares #:covers` | the step stands for nothing | declare `#:covers` on the commands it should run |
| `step name … used twice` | `#:cmds affected` names its steps after the commands, and a step of that name exists | rename the other step |
| every check runs although the change was small | a changed path no check covers, or one two selective checks declare; the summary and the log of each check name it | cover the path with one check, or make one of the two `#:always #t` |
| a check always runs again at the gate | it changed files in the worktree while it ran (its result then belongs to no tree), or it is `#:reuse #f` | write reports to an ignored directory |

### Test what a change touches, prove the whole per batch

Affected checks decide which suites run; a depth decides how much of a suite runs. Give a test
command a targeted form, where `{tests}` is filled with the test files that concern the change, and
say in one clause how deep runs go and how often the whole is proven:

```racket
(codebase #:root "../myapp" #:languages (python)
  (cmd unit "pytest -q" #:covers ("shop" "tests") #:always #f
       #:targeted "pytest -q {tests}"            ; also {files} (changed files) and {packages} (Go, Rust)
       #:smoke "pytest -q tests/test_cart.py"     ; when selection finds nothing
       #:select (changed-tests imports)))         ; also path-map, coverage, command

(testing targeted
  #:batch ((every 5) (after-hours 24))            ; the full suites, once per batch
  #:escalate ((paths "shop/core/**") (lockfile) (layer) (unmapped))
  #:on-batch-failure (bisect open-fix))
```

A layer without `(testing …)` runs every check in full, as before; `al explain` and `al verify` say
so. With it, a run that changed `shop/cart.py` runs the tests that import it and none of the 40
others:

```text
[adw a0000001] check unit: targeted: ran 2 of 43 tests (imports 2): 1 s instead of about 1 s
…
testing:   targeted (layer policy)
checks:    unit=passed (targeted: ran 2 of 43 tests (imports 2): 1 s instead of about 1 s)
gate:      unit=reused from unit, same tree 439be255
```

"Instead of about" is the last passing full run of that command; until there is one the line says
the full suite's size is not known yet. A change under a core path, a lockfile, the layer, a large
diff or a covered path no strategy maps to a test runs the whole suite and says why:

```text
testing:   targeted (layer policy); escalated: core path shop/core/rules.py (shop/core/**)
checks:    unit=passed (full (escalated: core path shop/core/rules.py (shop/core/**)))
```

**Choosing the level.** `al testing LAYER` shows the policy, this machine's level and how long a
run's checks typically take at each level:

```text
testing: targeted per run, targeted in review rounds, full per batch (layer policy, depth targeted)
testing: a batch runs the full suites (full) every 2 landed changes
level: standard = targeted (layer policy)
  light     smoke     -
  standard  targeted  -                 <- this machine
  heavy     full      -
miss rates (targeted runs a batch verified; above 10% a command runs full):
  no targeted runs yet
settings: ~/code/myapp.al/agents/settings/testing.json (local to this machine, never committed); applies to runs started from now on; one run: al run … --testing LEVEL
```

`al testing LAYER --set heavy` (or the dashboard's Testing panel) makes the next runs use the full
suites; `--reset` goes back to the layer's policy; `al run LAYER /zte … --testing full` changes one
run. `al testing LAYER --full-before-ship RUN` asks a running run to prove the full suites at its
gate. A level below full is refused while a zero-touch workflow lands on the default branch and no
batch rhythm is declared, with the compiler's words.

**Batches.** The kit workflow `verify-batch` runs every check at full depth on a stage head or the
default branch. It starts by itself when a landing makes it due, when a cycle closes, and a
promotion's checks on a stage head count as that stage's batch; `al batch LAYER run [--stage S]
[--if-due]` starts one by hand. A batch run that failed is run again the same way, with `al batch LAYER
run [--stage S]`, or settled (`al settle`); it is never started again as a request or given to an agent,
and the earlier failed batch run stays under Needs you until you settle it. `al batch LAYER status`:

```text
main: no batch yet
  delivered since: none
  next: not due: 0 of 2 changes landed
```

When a batch fails, `bisect` runs only the failing tests on the commits since the last green batch
and names the run that broke it (its run page says "broke the batch"), `open-fix` starts a fix run
with the failing tests, that run and its plan, and `revert` prepares a branch `al/revert/<batch>`
(created, never moved). If the culprit's check of that command had passed below full depth, it is
a **miss**: counted, and its changed files are mapped to the failing tests, so the next change to
them runs them. `al kpis` shows the miss rate per command and per strategy; above
`#:max-miss-percent` (default 10) a command runs full until the rate drops:

```text
Testing
  command  targeted runs  misses  miss rate        by strategy                                   targeted s  full s
  test                 2       1  50% (runs full)  changed-tests 1/2, imports 1/2, coverage 0/1         36s  9m 00s
```

`al verify` prints the same `testing:` lines next to its `coverage:` lines.

### Pinning a check command's environment

A check runs its command with the environment the cmd pins, not whatever al was started with. Say
which interpreter, umask and worker count it gets:

```racket
(cmd test "pytest -q -n ${workers}" #:interpreter (host-tool python) #:umask "022" #:workers-max 8)
```

`#:interpreter` takes a directory relative to the repository root (`".venv/bin"`) or `(host-tool
NAME)`: a directory of this machine, never written into the committed `agentic.rkt`. Name it in the
layer's untracked `agents/settings/toolchain.json`, or on the layer page's **Toolchain** card in the
dashboard:

```json
{"tools": {"python": "/path/to/python/bin"}}
```

Without an entry the check runs with the inherited PATH and its log says `host tool python not
configured`; a directory that is missing or not executable fails the check with an error naming the
tool, the directory and the file. `al check` refuses a committed `toolchain.json`. `#:env (("LC_ALL"
"C.UTF-8"))` exports variables, `#:workers-max 8` fills `${workers}` with the CPUs this host has free
(2 to 8), and `#:data-paths` with `#:data-exclude "--deselect {test}"` defers tests whose data a sparse
worktree leaves out to forge CI. `al explain` adds one sentence per cmd, e.g. "runs with host tool
`python` first on PATH (this machine's agents/settings/toolchain.json; the inherited PATH without an
entry), umask 022 and ${workers} sized to the free CPUs, 2 to 8".

## How work is delivered

Without anything declared, every run starts from `(codebase #:default-branch …)` and ships into it (or hands a
branch to you). If your team collects work somewhere else first, a sprint branch, `develop`, a release branch,
say so with one line. The run's private copy then starts from that branch, and its ship step delivers into it.
`al scout` proposes the line from the history it finds (see the end of this section).

Each **stage** is a branch (or a branch pattern) where work collects: the stage it is cut from, the stage it
goes into once accepted, which kinds of work it takes, whether agents may merge into it, and how changes enter
it. A **preset** writes the stages for you. These are the five, with what each stands for:

**Trunk** — everything goes straight into `main`:

```racket
(delivery trunk)
;; stands for:
(stage main #:branch "main" #:entry squash)
```

**Sprints** — work collects in a branch per sprint; you accept the sprint into `main`:

```racket
(delivery sprint #:length-days 14)
;; stands for:
(cycle sprint #:stage sprint #:length-days 14 #:name "{year}-s{week}")
(stage sprint #:branch "sprint/{cycle}" #:from main #:accepts (feature bug chore patch) #:entry merge)
(stage main #:branch "main" #:accepts () #:agents-may-merge #f)
```

`al explain` says:

```
How work is delivered
  Work is delivered the sprint way through 2 stages: sprint/{cycle} → main. The sprint stage repeats
  every 14 days (cycles named {year}-s{week}): al cycle LAYER start opens the next branch, al cycle
  LAYER close closes one. Agents may not merge into main: a person takes the work there.
```

and for each workflow, where it delivers: `It delivers into sprint (sprint/{cycle}).`

A sprint branch is opened, and closed, with `al cycle`. Opening one creates the branch from `main` with
`git branch`; nothing is checked out and nothing is pushed unless you add `--push`:

```
$ al cycle ../shop.al start
cycle: sprint 2026-s47 opened: branch sprint/2026-s47 from main at e745d25
$ al cycle ../shop.al status
cycle: sprint 2026-s47 open since 2026-11-16 (14 days, 14 left)
branch: sprint/2026-s47 (from main at e745d25)
ahead of main: 0 commits · behind main: 0 commits
$ al cycle ../shop.al close
cycle: sprint 2026-s47 closed (not merged into main; a person accepts it)
next: a person merges sprint/2026-s47 into main (git merge --no-ff sprint/2026-s47)
```

`al cycle … start` while a sprint is open closes it first. Closing never merges: accepting a sprint is your
step. A run started while no sprint is open is refused before it does anything
(`refused: delivery:no-open-cycle`).

**Gitflow** — work collects in `develop`; release branches per version, hotfix branches from `main`:

```racket
(delivery gitflow)
;; stands for:
(cycle release #:stage release #:name "{version}")
(stage develop #:branch "develop" #:from main #:accepts (feature bug chore patch) #:entry merge)
(stage release #:branch "release/{version}" #:from develop #:into main #:accepts () #:agents-may-merge #f)
(stage hotfix #:branch "hotfix/{date}" #:from main #:into main #:accepts (bug) #:agents-may-merge #f)
(stage main #:branch "main" #:accepts () #:agents-may-merge #f)
```

Bugs still go to `develop` (declared first) unless a workflow says `#:deliver-to hotfix`.

A release branch is opened with `al cycle LAYER start --version 1.4`.

**Release train** — a train branch that leaves on a schedule (`#:length-days 0`: one per version):

```racket
(delivery release-train)
;; stands for:
(cycle sprint #:stage train #:length-days 14 #:name "{date}")
(stage train #:branch "train/{cycle}" #:from main #:accepts (feature bug chore patch) #:entry merge)
(stage main #:branch "main" #:accepts () #:agents-may-merge #f)
```

**Phase gates** — work enters the first phase; you promote it through the others:

```racket
(delivery phase-gate)
;; stands for:
(stage build #:branch "phase/build" #:from main #:into verify #:accepts (feature bug chore patch))
(stage verify #:branch "phase/verify" #:from main #:into accept #:accepts () #:agents-may-merge #f)
(stage accept #:branch "phase/accept" #:from main #:into main #:accepts () #:agents-may-merge #f)
(stage main #:branch "main" #:accepts () #:agents-may-merge #f)
```

### Add or change a stage

A `(stage NAME …)` with the name of one of the preset's stages replaces it; any other name adds one. An
urgent route for bugs, which a person merges:

```racket
(delivery sprint #:length-days 14)
(stage hotfix #:branch "hotfix/{date}" #:from main #:into main #:accepts (bug) #:agents-may-merge #f
       #:environment-name "production")

(adw hotfix #:description "Urgent bugs: straight to a hotfix branch, a person merges"
     #:review human #:classes (bug) #:deliver-to hotfix
  (steps (compose plan-build) (check test #:cmd test) (run commit #:command commit) (review) (ship)))
```

A workflow delivers to its `#:deliver-to` stage, else to the first stage that takes its class, else to the
final stage. With `(delivery gitflow)` the hotfix stage already takes bugs, so only the
`(adw hotfix … #:deliver-to hotfix)` is needed. A run whose class changes on the way (the classify step says `bug`, which goes elsewhere) is
handed to you instead of delivered to the wrong branch.

### What the compiler refuses

- A zero-touch workflow (`review auto` with `#:ship merge` or `deploy`) whose work would go to a stage only
  people may change:
  `(adw zte): review `zero-touch` ships without a human, but class feature is delivered to stage `main` (branch main), where agents may not merge; deliver to a stage with #:agents-may-merge #t (e.g. #:deliver-to sprint) or use a human or agent review`.
- Stages that do not lead to one final stage, two final stages, a final stage whose branch is not
  `#:default-branch`, two stages on one branch, an invalid branch name or an unknown placeholder.
- `#:entry fast-forward` with any forge (`github`, `forgejo`): a pull request is merged by merge, squash or
  rebase.
- `#:deliver-to` without any stage, or to a stage that does not take the workflow's classes.

### When the stage moved meanwhile

Before shipping, the run looks at the stage branch again. If others delivered into it in the meantime, their
work is merged into the run's copy and checked with it (`delivery.stale` in the run's events). If it
conflicts, the review's patch commands get one round to resolve it, the checks run again and the reviewers
look again; without `#:patch`/`#:implement` on the review step, or if the conflict stays, the run is handed
to you (`delivery:conflict`).

Without a forge, changes enter a stage by merge; a stage with `#:entry squash`, `rebase` or `fast-forward`
is handed to you until shipping supports it (`delivery:entry-unsupported`). Through a forge, the pull request
is merged with the stage's method.

### Let `al scout` propose it

`al scout` reads the branch names, the merges on the default branch, tags, CI triggers and the contribution
docs, and writes a `## Delivery` section into the `LLM.txt` draft:

```
## Promote a stage

Work that collects in a stage (a sprint, `develop`, a release or hotfix branch, a phase) moves into the next
stage when people accept it. `al promote` does that move: it shows them the evidence, records who accepted
what, takes out what they refused, and then merges, versions, tags, deploys and merges back.

### Declare how a stage is promoted

Every stage that goes into another has a promotion: the one you declare, or one with the defaults (one
person approves; the stage's checks must pass; every change is accepted or refused, or the whole is
approved; merged by merge; no version, no tag):

```racket
(delivery sprint)
(promotion sprint -> main #:approval human #:approvers 1 #:version (bump minor) #:tag "v{version}")
(promotion hotfix -> main #:approvers 2)                ; an urgent fix needs two people
(promotion develop -> main #:after (deploy production) #:back-merge (sprint))
```

`#:method` is `merge`, `squash`, `fast-forward` or `cherry-pick`; `#:version` is `(bump major|minor|patch)` or
`(keep)` and is written where the repository keeps it (`VERSION`, `pyproject.toml`, `package.json`,
`Cargo.toml`; else the latest `vX.Y.Z` tag), with a changelog entry in the style `CHANGELOG.md` already has
(Keep a Changelog, or the format of its last version heading). `#:present` chooses the sections of the
presentation pack. `al explain` says each promotion in words.

`#:requires` may add `forge-ci` (it needs a `(forge github …)` or `(forge forgejo …)`): the commit TO will
point at is pushed to the forge, and every check run and commit status the forge reports for it must
succeed within `#:forge-ci-timeout` minutes (default 60). Otherwise the promotion stops with
`promotion:forge-ci-failed`, `promotion:forge-ci-timeout` or `promotion:forge-ci-missing`, names the failing
check and its link, and merges nothing. `fast-forward` is the method to use with it: TO becomes the very
commit the CI passed on. With `merge` or `squash` the merge commit is first pushed to `al/ci/<branch>`, so
the forge's CI must run on pushes to that branch. A forge declared with `#:pull-requests #f`
(`(forge github #:repo "owner/name" #:pull-requests #f)`) keeps runs and promotions merging locally, as
without a forge, and pushes each branch they move; the forge is used for its CI and nothing else.

### Run it

```
$ al promote LAYER sprint main
promotion 3f680cec: sprint/2026-s47 -> main (merge; 1 human approval)
changes: 3 delivered since the cycle opened (3 to decide)
checks on sprint/2026-s47 at cd991ef: test=0
pack: artefacts/3f680cec/pack/index.html
approval item: promotions/3f680cec/approval.md
waiting: 1 human approval missing; 3 changes undecided
decide: al decide LAYER sprint main accept|refuse|approve [CHANGE …] --by NAME [--comment TEXT]
then:   al promote LAYER sprint main
```

(The run's own progress lines and its summary are left out here.) The changes are the runs that delivered
into the sprint (or whose pull request into it a person merged) and are not in `main` yet. The checks of
both stages run on the sprint's head. The command ends with exit 75: the promotion is a run like any other
(`agents/<id>/`, the dashboard's run page) and it now **waits** for people.

The **presentation pack**, `artefacts/<id>/pack/index.html`, is one page to open in a browser or show in a
review meeting: a plain summary; per change the request, what was done, the files, risk notes the reviewers
raised, and each acceptance criterion of its plan with the proof that covers it (the checks, screenshots,
playable recordings and their keyframes, the reviewer's verdict; a criterion nothing covers is marked);
the checks on the stage head; release notes and the changelog entry; and what is not included. Beside it
are `summary.md`, `release-notes.md`, `changelog-entry.md` and `acceptance.md`.

### Decide

```
$ al decide LAYER sprint main refuse 0000aaa2 --then revert --by "Ada Example" --comment "not this sprint"
recorded: Ada Example refuses 0000aaa2 (then revert): "not this sprint"
waiting: 1 human approval missing; 2 changes undecided
$ al decide LAYER sprint main approve --by "Ada Example"
recorded: Ada Example approves all
ready: run `al promote LAYER sprint main` to continue
```

Accept or refuse single changes, or `approve` the whole (which accepts what is undecided). `--by`
defaults to the application's `git config user.name`. The same decisions can be made on the dashboard
(the promotion card) and, with a forge, on the pull request: an approving review, or a comment
`/accept ID…`, `/refuse ID… [revert|patch] why` or `/approve`. Each decision is one line in
`promotions/<id>/acceptance.jsonl`, rendered as `promotions/<id>/sign-off.md` (who, when, what, comment).
`promotions/` is not ignored by git: commit it, it is the audit trail.

### Continue

```
$ al promote LAYER sprint main
continuing promotion 3f680cec (opened 2026-11-16)
excluded: 0000aaa2 reverted out of sprint/2026-s47 (refused by Ada Example: "not this sprint")
approved: by Ada Example
version: 0.1.0 -> 0.2.0 (VERSION); CHANGELOG.md: keepachangelog entry with 2 changes
merged: sprint/2026-s47 into main by merge at 4adce8c
tagged: v0.2.0
closed: cycle sprint 2026-s47 (accepted)
```

A refused change is reverted out of the stage first (an agent round, with the review step's
`#:patch`/`#:implement`, resolves a revert that does not apply cleanly), the checks run again and the pack
is rebuilt; `--then patch` also starts a patch run of the change's workflow with your comment. Then the
version and changelog commit, the merge, the tag, `#:after (deploy …)` and the back-merges. Nothing is ever
checked out in your working tree: a target branch you have checked out gets `al/promote/<branch>` and a note
(`git merge --ff-only al/promote/main`). All changes refused: nothing is merged and nothing tagged.

`al promote LAYER sprint main --dry-run` builds the pack and says what would happen (`would merge …`,
`would set version …`, `would tag …`) without changing a branch, a tag or a record. A stage whose
`{date}` branch pattern matches several open branches needs `--branch`.

### Check evidence: the forge's CI or the local checks

A stage's check matrix can take long, and the forge's CI usually ran it already. So before any local check
runs, the `checks` step asks the forge for the workflow runs of the pinned commit (the stage head the
promotion opened on). When every job of them succeeded **on that exact commit**, the matrix is not run
again. A smoke runs instead: `al check` on the layer, and the `#:smoke` form of each check cmd that has one
(a cmd without one is not run: the forge's CI is its evidence). pytest's temp files of the smoke go under
`agents/<id>/smoke-tmp`, one kept at most, and are removed afterwards.

```
checks on sprint/2026-s47 at cd991ef: forge CI passed (run 101; 6 jobs); smoke: al check=0, test=0
```

Anything else (no run for that commit, a run for another commit, a job that failed or is still running, no
network) and the full local checks run, as without a forge:

```
forge CI on cd991ef: failed: tools (3.12) (run 101)=failure; running the local checks
checks on sprint/2026-s47 at cd991ef: test=0
```

`al promote LAYER FROM TO --checks MODE` chooses, and the environment variable `AL_PROMOTE_CHECKS` sets the
default of a new promotion; a continued promotion keeps the mode it was opened with unless you pass the
option again.

| `--checks` | what the `checks` step does |
|---|---|
| `ci-or-local` (the default) | a green forge CI run on the exact commit and the smoke; else the full local checks |
| `ci-required` | a green forge CI run on the exact commit and the smoke; else it stops, and no local check runs |
| `local` | the full local checks; the forge is never asked |

With `ci-required` the promotion stops with the commit, the run and the jobs, and nothing is merged:

```
promotion:ci-required: the promotion requires a green forge CI on cd991ef4a1b2 (sprint/2026-s47): failed: tools (3.12) (run 101)=failure; no local check was run; push the commit or wait for its CI, then run `al promote` again (or pass --checks ci-or-local)
```

Which jobs must be green: every job of the workflow runs the forge reports for the commit. A job that was
`skipped` is not required. Runs started by a push and by a pull request both count; per workflow a fully
green run is taken, else its newest run decides. If only a small workflow ran on the commit, it alone
would decide, so name the jobs that must be there with `--ci-jobs runtime,tools,docs` (or
`AL_PROMOTE_CI_JOBS`): each must be present and successful (`tools` matches the matrix jobs `tools (3.12)`
and `tools (3.15)`), else the line says `missing jobs: docs` and the run does not count.

The token is the one the forge declares (`#:token-env`), else `GH_TOKEN`, else `GITHUB_TOKEN`, from the
environment or the layer's private env files; without one the calls are unauthenticated, which is enough
for a public repository. It is sent as a request header only and never printed or stored. Workflow runs
are read from GitHub only for now: a layer without a forge, or with a Forgejo forge, runs the local
checks as before (and `ci-required` refuses). After a refused change is reverted, the stage head is a new
commit the forge has not seen, so the local checks run on it, whatever the mode. Every other gate is as
before: the approval, and `#:requires forge-ci` on the commit that enters TO.

Which path was taken is recorded: `artefacts/<id>/pack/summary.md` has a line `Check evidence: forge CI on
…` with the run ids and each job's conclusion (or `Check evidence: local checks (forge CI on …: …)`), the
pack page lists the jobs under the checks, and `promotions/<id>/promotion.json` has the key `checks`
(`path`: `ci` or `local`, `mode`, `commit`, `runs`, `jobs`).

### The demo video of a promotion

A team that accepts a stage wants to watch what the promotion brings: one video with a chapter per
feature or fix, with the real interaction where the change is graphical (a click, typed text, a drag that
draws a tool on a chart) and a terminal recording or a note otherwise. The layer declares a **recipe**,
written once; the scenes are generated from whatever is being promoted. Nothing is written per feature.

```racket
(demo #:require #f
  #:fixture "node scripts/demo-data.js {work}"
  #:start "node server.js --port {port} --data {work}"
  #:url "http://127.0.0.1:{port}/"
  #:viewport (1280 720)
  #:programs ("node")
  #:focus ("The demo data holds one symbol, DEMO, with 300 daily bars; its chart is at /#/chart/DEMO."
           "Browser tests are under test/e2e; reuse their selectors.")
  (show browser #:paths ("src/ui/**" "public/**")
        #:hint "Show the interaction itself, e.g. drag on #chart to draw a tool.")
  (show terminal #:paths ("cli/**") #:hint "Run the command the change adds or fixes.")
  (show terminal #:paths ("src/server/**") #:classes (bug)
        #:hint "Run the test that proves the fix: node --test FILE.")
  (show note #:paths ("docs/**")))
```

(`racket/al/examples/demo.rkt`; the fields are in `docs/AL-DSL.llms.txt`, records `demo` and `demo-rule`.)
The recipe says how the application is started on demo data (`#:fixture`, `#:start`, `#:url`, the
viewport), which kind of change gets which kind of scene (`(show KIND #:paths … #:classes …)`, tried in the
order written, the first match wins), which steps, assertions and programs a scene may use (`#:steps`,
`#:assertions`, `#:programs`), and whether a reviewed mark is required. `al demo LAYER --from FROM --to TO`
then does this:

1. **Units.** It reads the commits FROM has and TO lacks and groups them: a run is any `[adw ID]` in a
   message, or a run id in a merge subject that the layer knows (its folder `agents/ID` or its spec); a
   merge commit that names a run brings the commits it merged; a commit naming a pull request (`(#7)`) and
   no run belongs to that pull request. Every other commit is listed as "no visual change". A unit's
   title is its document's heading, else its spec's, else its commit subject, else its request's first
   line, always without a requester's preamble such as `FEATURE (who, where): `, and `Change ID` when
   nothing is left.
2. **Kind.** Each unit's changed paths and class are matched against the rules. No rule matches: a note.
3. **Material.** For a run: its spec, its document with the demo hint (below), its request, the tests
   that changed with it, its screenshots and recordings, and its diff. For a pull request: its commits and
   diff.
4. **The demo-author.** For each unit that gets a browser or terminal scene, the layer's own agent (base
   tier, read only, the prompt `meta/commands/demo-author.md`) writes one scene script as JSON from that
   material. It takes selectors, routes and commands from the tests, the diff and the code, and answers a
   note when nothing can be shown. A unit of kind `note` is a card with one sentence and asks no one.
5. **Validation.** The script is checked against the recipe: only its steps and assertions, a `run` only
   of a program in `#:programs` and without a shell, `navigate` only on the application's own host, the
   lengths. A script that is not valid is asked for once more with the validator's sentence; if it still
   is not, the scene becomes a note that says why on its card (`Not recorded: …`); so does a unit over
   `#:max-scenes`, and a note the demo-author answers with its reason.
6. **Recording.** Each scene is recorded for real (`tools/showcase/review.py`): a browser scene in Chrome
   or Chromium with Playwright, a terminal scene by running the commands. A page or console error, private
   text on the page (a home folder, an address) or a failed assertion records nothing: the scene becomes a
   note with the reason. Everything is joined into one 1280×720 video: a title card, then per unit a card
   and its recording.

| step of a script | keys | kind |
|---|---|---|
| `navigate` | `text`: a path or fragment of the application | browser |
| `click` | `selector` | browser |
| `drag` | `selector`, `points`: at least two `[X, Y]` from the element's corner | browser |
| `type` | `selector`, `text` | browser |
| `key` | `text`: a key name, e.g. `Enter` | browser |
| `wait-for` | `selector` or `text`, `timeout` | browser |
| `pause` | `seconds` (at most 30) | browser |
| `run` | `text`: one program of `#:programs` with its arguments; `exit` | terminal |
| assertion `visible` / `text` | `selector` / `text` | browser |
| assertion `exit` / `output` | `code` / `text` | terminal |

Every step takes a `caption` (one line of at most 90 characters, shown at the bottom). A scene needs at
least one assertion, so the video proves something.

```
$ al demo agentic --from integration --to main --out review
demo: integration -> main, 103 commits, 15 changes, 15 commits without one
run dff32db5: note — No visual change.
run 88ac53c4 (browser): recorded, 21.9 s — Show and set a layer's ship-without-review diff limit
run 4efe1767 (browser): NOT RECORDED — the voice helper needs a microphone and speech engines that the recorded demo site does not provide; shown as a note
run 38f7dc24 (browser): recorded, 20.2 s — A half-written change to the stand-in survives a page refresh
run 9a5d352c (browser): NOT RECORDED — assertion failed: (visible "[data-role='timeline-lines'] li[data-step='plan-chore'] a.tl-line-step") is not visible on the page; shown as a note
run 94f79ca7 (browser): recorded, 19.9 s — Switch on the stand-in's standing delegation
run 8cb207bd (browser): recorded, 19.7 s — Widen the stand-in's scope and set its limits locally
15 commits without a change: no visual change
video: review/review.mp4 (139.8 s, sha256 5a1e271d328b…)
chapters: review/chapters.md
```

(al's own recipe on al's own stages, some lines left out; the dashboard pages are the dashboard tests'
fixture layers, served by `tools/showcase/demo_site.py`.) The command exits 0 when the video was written,
also when a scene became a note; 1 when it could not do its work; 4 when a tool is missing.

- `al demo LAYER --from FROM --to TO --list` says which runs the range holds, which kind of scene each
  would get and what material it has (`run 0000aaaa (feature): browser — Draw on the pad [spec, document,
  hint, 1 test, 1 screenshot]`); it asks no one and records nothing. `--json` gives the same as JSON.
- `--scripts DIR` takes each unit's script from `DIR/<run id>.json` (`pr-7.json` for a pull request)
  instead of asking the demo-author: to record again without a model call, from the `scripts/` folder of an
  earlier recording, or to test a recipe. A script from there is validated like an authored one.
- `--worktree DIR` records in a checkout that already holds FROM's work instead of an export of FROM's
  head; `--promotion ID` takes the open promotion's pinned range and writes into its folder.

The files land in `--out DIR`, else in the promotion's folder `artefacts/<promotion id>/review-video/`,
else in `artefacts/review-video/<from>-<to>/`:

| file | holds |
|---|---|
| `review.mp4` | the video |
| `chapters.json`, `chapters.md` | where each chapter starts; why each note scene is a note; the commits in no unit |
| `manifest.json` | the range, the video's checksum, and per scene: `status` (`recorded` or `note`), `kind`, `wanted` (the recipe's kind), `why`, the assertions with their results, `author` (`agent`, `scripts`, `pinned` or `none`, with the model), and `sources`: the spec, document, hint, tests, screenshots and diff it was generated from |
| `scripts/<id>.json` | the scene script of each unit, as it was recorded |
| `scenes/` | each scene's own clip, the browser's raw recording and a terminal scene's transcript |

No path of your machine is in the manifest. The demo-author's transcripts are kept beside the video in
`authors/` (with `--promotion`, in the promotion run's own `agents/<id>/demo-author/`); they hold local
paths and are not for publishing.

**The demo hint.** A run's document (the `document` step, `LAYER/docs/…`) may end with a section
`## Demo hint`: three short lines, `Interaction:`, `Where:`, `Result:`, or the one word `none`. The
generator hands it to the demo-author; it works without one. The video is built where the layer lives:
on a fresh clone without the layer's `specs/`, `docs/` and `agents/`, only `[adw ID]` commits are
recognised as runs and their material is the diff alone.

**A pinned scene** is the exception, for one run whose scene you want to write yourself:

```racket
(scene export #:kind terminal #:shows "Export from the command line" #:source (run "0a1b2c3d")
  (steps (run "node cli.js export" #:caption "As CSV"))
  (expect (exit 0) (output "61.8")))
```

It goes inside `(demo …)`, is held to the recipe's steps, assertions and programs, and is used instead of
a generated scene for that run or pull request (`#:source (pr "42")`).

**In a promotion.** With a `(demo …)` clause every promotion gets a step `review-video` after `checks`: it
runs `al demo LAYER --from FROM --to TO --promotion ID` and links the video from the summary (the pull
request's body or `approval.md`), the sign-off and `promotion.json`:

```
review video: artefacts/3f680cec/review-video/review.mp4 (2 scenes recorded, 1 note, 15.2 s; 2 commits without a change)
```

The video is **advisory** by default: the promotion never waits for it, and a tool that is missing is a
line, not a stop. With `#:require #t` the promotion merges only after the video exists and a person
marked exactly that file reviewed:

```
$ al decide LAYER sprint main reviewed --by "Ada Example"
```

(or **Mark reviewed** on the promotion card). The mark records who and when and the video's checksum, so a
mark for an older recording does not count. A scene that became a note does not block. A promotion whose
workflow runs in a sandbox does not record; it prints the command to run on the machine that holds the
layer, and reads the folder again on every `al promote`.

**What you need:** ffmpeg (with ffprobe), Chrome or Chromium for browser scenes (`AL_DASHBOARD_CHROME`
names another one), uv, and the layer's agent for the demo-author. List only programs that read in
`#:programs`: a generated `run` step is a model's text, run on your machine.

### A forge

With `(forge github …)` or `(forge forgejo …)` the request is a pull request from the stage branch into the
next one, whose body is the pack's summary; with Forgejo the pack's pictures and the page itself are
attached. Approvals and `/accept` / `/refuse` / `/approve` comments are read each time the promotion
continues, and the pull request is merged through the forge (`merge` or `squash`).

#### The privacy gate before a push

A run pushes branches and tags and writes pull requests, issues and comments by itself. Before each of
those, one gate, `privacy-scan`, looks at exactly what is about to leave the machine:

- **before a push** (ship, the handoff of a stopped run, the stage branch of a delivery, a promotion's
  branches and its tag, an approved ship, a run's branch pushed from another host, `al cycle … --push`): the
  commits the push adds (their messages, every line they add, the names of the files they touch), the
  branch or tag name, and for ship also the title, the commit subject and the pull request body;
- **before a forge write**: the title and the body of every pull request and issue, and every comment.

Two detectors run each time:

- **gitleaks** finds secrets. Its allow-list is `.gitleaks.toml` of the application's main checkout, never
  the copy in a run's worktree, so a run cannot allow its own findings. The program is `gitleaks` on `PATH`,
  or the one `AL_GITLEAKS` names.
- **your denylist** finds what is private to you: names, places, anything that must not become public. It
  is a file of your own, `~/.config/al/private-denylist.txt` (or the file `AL_PRIVATE_DENYLIST` names): one
  regular expression per line (Python's, matched without regard to case), blank lines and lines starting
  with `#` skipped. It lives outside every repository; al reads it and never copies it, prints it or stores
  any part of it. A file with no pattern is valid.

```text
# ~/.config/al/private-denylist.txt
frobnitz-project
quillmoor (street|lane)
```

A finding names where it is and which rule found it, never what was found:

```text
[adw 1a2b3c4d] privacy-scan: refused: denylist line 3 at src/app.py:12 (commit 0f1e2d3c4b5a); generic-api-key at PR body
```

`denylist line 3` is line 3 of your denylist file; a gitleaks finding shows gitleaks' rule id. A file whose
own name matches is shown as `a file name`, and branch and tag names are never printed. Open your denylist
at that line, look at the place the finding names, and take the text out of the commit, the request title or
the description.

The gate **fails closed**. A finding, a missing gitleaks, a denylist file that is missing or cannot be read,
a denylist line that is not a valid expression (`denylist line 4 is not a valid pattern`) or a scanner that
fails refuses the push or the write: nothing is pushed, nothing is posted, and the run ends `failed` at the
step that would have pushed, which is how it reaches you. When the scan refuses the handoff of a stopped
run, no branch is pushed and no pull request is opened; the work stays in the run's worktree. So once a
layer pushes anywhere, the machine that ships, and every host that pushes a run's branch, needs gitleaks
and the denylist file, or its runs stop at ship; the refusal says which of the two is missing.

A run that passed says so in its summary and in `state.json` (`privacy`), and each scan is one `privacy.scan`
event:

```text
ship:      merge -> origin/main (shipped=True)
privacy-scan: passed (gitleaks 3 commits, denylist 12 patterns)
```

Where no base commit is known, a push is scanned as "what the remote's tracking refs do not hold yet", so a
stale clone scans more, never less; `git fetch` makes the scan small again. Titles al derives itself (the
title of an issue it opens for a request, a promotion's title) drop parenthesised attributions, chat
references, addresses and long numbers first; a request title that still holds a private word is refused
by the gate.

The gate is off only when the layer says its forge and remote are private:

```racket
(forge forgejo #:host "https://forge.example.org" #:repo "acme/webshop" #:visibility private)
```

The run then records `privacy-scan: skipped (the forge is declared private (#:visibility private))`. The
default is `public`. A layer that pushes nowhere (`(forge none)` without `#:remote`) is not scanned: nothing
leaves the machine.

### Hotfixes

A hotfix stage (cut from `main` and going straight back into it, as in `(delivery gitflow)`) is promoted
under its own gate: `#:approval auto` is refused, and without `#:back-merge` the fix is merged back into
every other stage that takes work (`develop`, the sprint). A back-merge that conflicts gets one agent round;
a stage agents may not merge into gets the back-merge as a branch `al/back-merge/<id>-<stage>` (and a pull
request with a forge) instead.

### Freezes

```racket
(stage sprint #:branch "sprint/{cycle}" #:from main #:frozen ("2026-12-21..2027-01-03") #:frozen-while-promoting #t)
```

A run that would deliver into a frozen stage ends `waiting` at its `deliver` step and says until when
(`delivery.frozen` in its events); resume it afterwards with the command it prints. With
`#:frozen-while-promoting #t` the stage takes no delivery while a promotion out of it is open; when the
promotion closes, its summary lists the runs that waited, with their resume commands.

### Agents as approvers

Between intermediate stages agents may approve: `(promotion dev -> qa #:approval agent #:approvers 2)` runs
two independent reviewer agents on the whole stage and the pack; both must pass. The compiler (and the
runtime again) refuses `#:approval agent` or `auto` into a stage where agents may not merge.

### What the compiler refuses

- A promotion without stages, between stages that are not FROM and FROM's `#:into` (default `#:from`), or
  two promotions of one stage.
- `#:approval agent|auto` into a stage with `#:agents-may-merge #f`; `#:approvers` outside 1–9; `auto` on a
  hotfix promotion.
- A `#:tag` with a placeholder other than `{version}` `{cycle}` `{date}`, that is not a valid tag name,
  with `{version}` but no `#:version`, or with `{cycle}` on a stage that is not the cycle's.
- `#:after` other than `(deploy)` / `(deploy ENV)`, a deploy into a stage without `#:deploy-cmd`, or an ENV
  other than its `#:environment-name`; `#:back-merge` naming FROM or TO.
- A `#:frozen` period that is not `"YYYY-MM-DD..YYYY-MM-DD"` with real dates, the first not after the second.

### The delivery request

Every hands-off cycle ends with one delivery request: what is waiting to go one stage further. A
hands-off cycle is a run of a workflow that ships without a person (zte and every other auto review
that merges or deploys), an integration run, a verify batch and a promotion run.

The source and the target come from the declarations, never from a fixed branch name:

- A hands-off run that did not merge (the gate said `pr`, a fallback, a handoff) already left its own
  request: the pull request or `PR.md` of its branch into its stage. That request is adopted: recorded and
  shown, not rewritten.
- A run or an integration run that merged into stage S, or a batch on S, requests S's branch into the
  branch of S's next stage.
- A promotion that moved its TO stage requests TO into TO's next stage. A promotion that waits for its
  approval keeps its own request.
- When S is the final stage, or the layer has no stages, there is no request. When the source is not ahead
  of the target, no new request is made. A dry run makes none and says so.

With `(forge github …)` or `(forge forgejo …)` and pull requests on, the request is a pull request on the
forge. Otherwise, and with `#:pull-requests #f`, the same title and body go to
`agents/requests/FROM-TO.md`. Either way `agents/requests/FROM-TO.json` records it.

The request carries the marker `<!-- al:delivery-request FROM->TO -->`. The next cycle finds it by head and
base and updates it in place, so a stage pair has one request that always shows the current state. An
open pull request without the marker is a person's: it is recorded and left alone. Merged and closed
requests are never touched; a new one is opened only when none is open and the source is ahead. al never
merges a request and never pushes a branch for one: a source branch that is not on the forge gets the
file. A forge that fails does not fail the run: the error is recorded and the file is written.

The body says who opened it and how it moves on (`al promote LAYER FROM TO` and the declared approval),
then:

- **Runs and commits**: each run in it, with its delivered commit.
- **What changed**: files and lines per area.
- **Checks**: what each run's checks proved (tests passed, or not run and why), and the latest batch on
  the source. A failure that is also red in the last batch of the target is named as a baseline failure.
- **Unblocks**: runs waiting on either stage, and an open promotion waiting for approval.
- **Not included**: refused changes, runs handed over to a person, and runs still open.

The promotion step `request` writes the same request, so `al promote` adopts what the cycles opened
instead of opening a second one.

The run summary prints it on a `request:` line, for example
`request:   written to agents/requests/sprint-main.md (no forge)` or
`request:   PR #3 sprint/2026-s47 → main (updated) https://…`. `al explain` says for each workflow what
its request will be. On the dashboard the run page shows the request's link or path and its state, and
the layer page's promotions show the request of each stage pair.

### How al itself delivers

Runs of al's own layer (`agentic/agentic.rkt`) land on the branch `integration`, which is cut from `main`.
They never land on `main`. A run's gate integrates against `integration`. The layer declares:

```racket
(stage integration #:branch "integration" #:from main #:accepts (chore bug feature patch) #:entry merge)
(stage main #:branch "main" #:accepts () #:agents-may-merge #f
       #:checks (test-docs test-compiler test-runtime test-tools test-dashboard test-integration))
(forge github #:repo "dancegit/al" #:pull-requests #f)
(promotion integration -> main #:approval human #:approvers 1 #:requires (checks acceptance forge-ci) #:method fast-forward)
(testing targeted #:on-stage full #:batch ((every 5) (after-hours 24)))
```

The full suites run on the `integration` head per batch, after 5 changes or 24 hours. They run again
before a promotion is offered, because they are the checks of `main`. They are not the checks of
`integration`: a stage's checks are added to every run that delivers into it.

The branch has to exist before the first run delivers to it. Until then a run ends `stage-missing`. A
person creates `integration` once from `main` and publishes it to the remote.

Every delivered run merges into `integration` here and then pushes it to GitHub, so GitHub's CI runs on
`integration` after every run. A person moves a batch into `main` by fast-forward: `main` becomes exactly
the `integration` commit that was checked. The promotion waits for GitHub's CI on that `integration` head
and moves `main` only when every check run passed, so `main` only ever points at a commit whose CI passed:


```bash
al promote agentic integration main --dry-run   # what would happen; changes nothing
al promote agentic integration main             # checks, pack, waits for a person's approval
al decide agentic integration main approve --by NAME
al promote agentic integration main             # merges into main
```

The promotion button on the dashboard does the same.

Because the layer declares `#:pull-requests #f`, its delivery request is the file
`agents/requests/integration-main.md`, updated after every run that lands on `integration`.

A fast-forward needs `main` to be contained in `integration`. It is, as long as `main` changes only by
promotions; a commit made on `main` directly stops the next promotion with `not-fast-forward`. The matching
guard on GitHub is a branch protection rule on `main` with required status checks, a setting of the
repository that al does not make for you.

CI runs on pushes to `main` and `integration` and on pull requests into `main`. A difference between
Python versions therefore shows on `integration` first.

al's own layer is generated from this repository's kit. A change under `kit/` (runtime, dashboard,
templates), `tools/` or `racket/` therefore implies a regenerated `agentic/`: run `tools/al gen agentic` and
include the regenerated files in the same change. `tools/al gen agentic --check` fails and names every
stale file. It runs in `tests/tools/test_own_layer.py`, which GitHub CI runs on every push to
`integration`, and in `tests/integration/test_own_layer_current.py`, which a zero-touch run must pass
before it ships. A run whose change includes regenerated files under `agentic/` goes to a person at the
gate (`protected-path:`), like every change to the layer.

## Delivery

- Style: sprint
- Proposed preset: `(delivery sprint #:length-days 14)`
- Default branch: main
- What speaks for it:
  - 7 sprint branches: sprint/2026-s01, sprint/2026-s02, …
  - cut every 14 days from main (median gap)
```

With no signal it proposes `(delivery trunk)`, marked UNVERIFIED. `al scout APP --layer LAYER` also asks the
layer's forge which branches are protected. It only reads: nothing in the repository changes.

## Step 13 — Run several at once

Every run already has its own copy of the code. For more:

```racket
(concurrency slots #:max-runs 4 #:max-agents 2 #:max-checks 2)        ; shared by everything that starts runs
(service container #:id db #:image "docker.io/library/postgres:16-alpine"
         #:env ("POSTGRES_PASSWORD=dev") #:ready-cmd "pg_isready -U postgres")
(environment podman … #:services (db) #:publish (8000))               ; a database per run; port 8000 reachable from the host
```

Inside its container each run binds its usual ports; nothing collides. To race several agents on one
task and keep the best result, see `(fan-out …)` in the language reference.

When one machine is not enough, `(placement auto #:hosts (home build-1 build-2))` lets runs execute
on other machines you have deployed the layer to, while the merge stays on yours: see
[Run on several machines](#run-on-several-machines).

### Runs that change the same files wait their turn

Runs started side by side that all change one large file conflict when they deliver: the second one to
merge hits a conflict, spends a resolve round of an agent on it and runs every check again, so starting
it early saved nothing. Tell the layer which parts of the code are such areas and which files are hot,
and a run that would change what another live run is changing waits its turn instead, before it builds.
Runs that do not overlap start and run in parallel as before.

The declaration is a committed file of the layer, `templates/areas.json` (`al gen` never writes it):

```json
{"version": 1, "serialize": true, "areas": {"dashboard": ["kit/dashboard/**"]}, "hot": ["tools/al"]}
```

- `"areas"`: a name (lower case, digits and `-`) and its path patterns. `dir/**` is the folder and
  everything under it; a plain path is that file or folder; anything else is a glob (`*.css`).
- `"hot"`: single files (or patterns) that almost every change touches.
- `"serialize"`: `true` puts runs that change the same area or hot file in a row; it is the default.
  `"serialize": false` switches it off and keeps the declaration.
- `"version"`: 1.

Without the file nothing is declared and every run starts and runs exactly as before. A file that is
not valid JSON, has an unknown key or a wrong type never stops a run: the run says what is wrong in its
log and runs as without the file; `al overlap LAYER` names the problem too.

**When it is decided.** At the start the request text gives an estimate: the paths it names, mapped to
the areas and hot files. When that overlaps a run that is changing the same area, the start says so:

```text
run 2b3c4d5e started (layer: myapp, workflow sdlc)
note: it will wait after planning for run 1a2b3c4d (same area: dashboard)
```

The decision itself is taken after planning, before build, from the paths the plan names. A run whose
plan names an area or hot file that a live run has claimed (or that an earlier waiting run is queued for)
waits in a step of its own, `overlap`, and gives its run slot back while it waits:

```text
[adw 2b3c4d5e] waiting for 1a2b3c4d (same area: dashboard)
```

When the other run has ended (delivered, handed over, failed, died, or stopped for a person's approval,
for example for a protected path after green checks), the waiting run goes on. A stopped run no longer
blocks, so the runs queued behind it go ahead; if it is approved and resumed later, it keeps its claim and
goes on without waiting, so the two may then meet at delivery, where the usual conflict handling applies.
The waiting run takes a run slot again, ahead of newly started runs and without the slot wait limit, and
merges the target branch into its worktree. That is a merge commit when the plan step committed. A merge
that conflicts is aborted, the summary says so in a note, and the build continues from the old base
(freshen-review brings the target in later). Its summary says what happened (`overlap: area dashboard; waited 12 min for 1a2b3c4d
(same area: dashboard); base refreshed: 3 commits of main`), and the dashboard's Now card and run page
show the same `waiting for …` line, with a "queued" badge, as for a run waiting for a slot. A plan that
names a file only in prose ("the dashboard script") is not seen, so that run runs in parallel as before;
the paths a run was matched on are in its `state.json` (`overlap.paths`).

**Who waits for whom.** `al status LAYER` lists the live runs, oldest first:

```text
$ al status myapp.al
3 running (1 waiting for another run)
1a2b3c4d  sdlc            Make the cart button blue               ▶ build: working · changing area dashboard
2b3c4d5e  sdlc            Show the cart total                     ▶ overlap: waiting for 1a2b3c4d (same area: dashboard) for 6 min
3c4d5e6f  sdlc            Round invoice totals                    ▶ build: working
```

`--json` gives the same rows with each run's `overlap` record; `al runs LAYER --view running --json`
carries it too. `al overlap LAYER` shows the setting, the areas and hot files, and who waits for whom.

**Letting a run go.** `al run LAYER /NAME … --parallel` starts a run that never waits for another one.
For a run that is already waiting, however it was started, `al overlap LAYER RUN --go [--who NAME]` lets
it go on at its next look (within seconds); the run records who let it go. A run that waits for a run
that hangs alive keeps waiting on purpose (a real build can take hours): this is how you end it.

**What does not wait.** Runs of workflows without a plan step (single-command runs, workflows that do
not plan), integration, promotion and batch runs, fan-out candidates, and runs placed on another host
neither wait nor claim an area.

## Step 14 — Change the layer later

You will want to change how agents work on your codebase: a new way to hand out work, a rule every
plan should follow, a stricter review. There are three ways, from most to least automatic. In all of
them the rule is the same: **change the definition or a template, never a generated file.**

### Ask for the change in words

```bash
al improve ~/code/myapp.al "Every plan must end with a 'Rollback' section that says exactly how to undo the change."
al improve ~/code/myapp.al "I want to queue work in a text file: add a task-file input and a poller." --dry-run
```

An agent plans the smallest change that satisfies the request, makes it in a private copy of the layer,
and six checks must pass: the definition compiles; it regenerates, and regenerating twice changes
nothing; only layer files changed; `al check` passes; every workflow still completes a dry run; and
any codebase command that changed is verified for real. The result is a pull request (or a branch and
`PR.md` without a forge) written for someone who does not read the layer language: the request, "What
changes for you", each affected block explained before and after, and the generated prompts that changed.

A person always decides. `--review agent` adds an agent reviewer before you; there is no automatic
mode for layer changes, and asking for one is refused. The layer must be committed on its default
branch first. `--dry-run` rehearses the mechanics with a stand-in agent.

After you merge: if the layer lives in your repository (see below), you are done, because the pull
request includes the regenerated files. Otherwise run `al gen ~/code/myapp.al`.

### Edit a prompt template yourself

```bash
al eject ~/code/myapp.al --list                    # every template, where it comes from, and whether it drifted
al eject ~/code/myapp.al command plan-chore        # copy that command's template into the layer
$EDITOR ~/code/myapp.al/templates/commands/plan-chore.md
al gen ~/code/myapp.al
```

A template in the layer's `templates/` folder wins over the built-in one and survives every
regeneration. Keep its `{{…}}` placeholders; they are how your commands and paths get filled in.
An ejected command or hop template keeps the line `{{step_block}}` at its top, right after the front
matter: it becomes the "Your step" block that tells the agent which step it is and what it must leave undone.
`--list` tells you when the built-in version has changed since you took your copy. For a one-line
instruction, a `#:focus` line on the command in `agentic.rkt` is simpler than a template. A focus line
now takes precedence over the format a template prescribes (a commit message, a pull request body, a
plan's sections). It cannot change what the tool itself reads back, such as a path or a JSON answer; for
anything beyond that, eject the template.

### If you edited a generated file by mistake

`al gen` will not silently throw your edit away. It stops, writes nothing, and lists each file that
was changed by hand together with the command that makes the change permanent:

```text
al gen: 1 generated file(s) in ~/code/myapp.al were edited by hand since the last `al gen`.
Generating now would overwrite those edits, so nothing was written:

  commands/plan-chore.md   al eject ~/code/myapp.al command plan-chore   (copies its template to templates/commands/plan-chore.md)

Two ways forward:
  1. Keep the change: make it in a layer-local template, which every `al gen` uses from then on. …
  2. Throw the edit away:  al gen ~/code/myapp.al --discard-edits
```

Either eject the template and move your edit into it, or discard the edit with
`al gen ~/code/myapp.al --discard-edits`. `al check` reports the same thing.

`al gen LAYER --check` writes nothing and fails when generating now would change a generated file:
a kit change (after updating al) or a definition change that was not regenerated yet. It names each file,
and lists hand edits separately with the command that keeps them. `.al-manifest.json` is compared too: a
manifest that does not match what `al gen` writes is reported as stale. Scaffolding (`tasks.md`,
`expertise.yaml`) and files that name this machine's paths are never reported; a prompt generated from
your own `templates/` is reported as stale when you changed its template but did not run `al gen` yet.

### Back up, regenerate or write the definition again

Take a snapshot before a big change; you can always go back to it:

```bash
al snapshot ~/code/myapp.al --note "before a big change"
al snapshot ~/code/myapp.al --list
al snapshot ~/code/myapp.al --restore 20261119T101500Z --dry-run
al snapshot ~/code/myapp.al --restore 20261119T101500Z
al gen ~/code/myapp.al --list-edits
al author ~/code/myapp.al --set-aside
al author ~/code/myapp.al --diff-set-aside
```

A layer folder that is its own git repository is snapshotted as a commit (by `al <al@localhost>`, with
the message `al snapshot: NOTE`) plus an archive of `agents/`, the run history git ignores. Any other
layer folder, such as one inside the application repository, is snapshotted as a dated archive and
nothing is committed into the application. Each snapshot has a record in `.work/snapshots/`. Left out of
every snapshot: `.work/`, `trees/`, `.al-improve/` and the quarantined git objects of each run
(`agents/RUN/objects/`).

A restore takes a snapshot of the current state first and prints its id, so the restore itself can be
undone. It writes back the files that differ and removes the ones the snapshot does not have, and it only
adds run folders back: an `agents/RUN` that exists is never touched. `--dry-run` lists what it would
change and writes nothing. In a layer that is its own git repository the restored state is left
uncommitted.

`al gen --list-edits` lists the hand-edited generated files `--discard-edits` would overwrite, and writes
nothing. `al author --set-aside` moves `agentic.rkt` to `agentic.rkt.before-DATE` (nothing else moves), so
`al author` can write the definition again from the repository's facts; `--diff-set-aside` then shows
what changed. Which one to use (the dashboard's Repos panel says the same):

- gen: you changed agentic.rkt; generate the files again (stops on hand-edited generated files)
- regen: gen stopped on hand edits you do not want; snapshot, then overwrite them
- reauthor: the definition is old or wrong; snapshot, then have it written again from the repository's facts
- improve: say in words what to change; al's reviewed workflow changes the definition and opens a pull request

### Run a script you already have

An existing workflow script does not have to be rewritten. Declare it as a codebase command and call it
as a step:

```racket
(cmd legacy-release-notes "uv run scripts/release_notes.py")
…
(script notes #:cmd legacy-release-notes #:args ("$prompt"))
```

It runs in the run's private copy (and container, if there is one), receives the run's context in
`ADW_ID`, `ADW_PROMPT`, `ADW_CLASS` and `ADW_PLAN`, and fails the run if it exits non-zero. It is not a
check: the shipping rules never count it as verification.

A script that may have to wait for something outside (a review queue, a deploy) can say so with an exit
code, and a script that keeps its own run journal can have it followed. This is what `al adopt` proposes
for the watch command of a hand-built suite:

```racket
(cmd legacy-adw-orbit-watch "uv run adws/adw_orbit.py watch ${ADW_RESUME:+--resume \"$ADW_ID\"}")
…
(script run #:cmd legacy-adw-orbit-watch #:args ("--adw-id" "$adw_id")
            #:waiting-exit (75)
            #:journal ".work/adw/{adw_id}")
```

- `#:waiting-exit (75)`: when the script exits 75 the run ends **waiting**, not failed. It exits 75
  itself, keeps its worktree, sends no failure notification and prints how to resume it:
  `uv run adws/adw_legacy-adw-orbit-watch.py --resume --adw-id <id>`. The resumed run runs that step
  again with `ADW_RESUME=1` in its environment (empty otherwise), so the command line above passes
  `--resume <id>` on to the script. An exit 75 that is not declared still fails the run.
- `#:journal ".work/adw/{adw_id}"`: a folder, relative to the run's worktree, where the script writes
  its own journal (`{adw_id}` is the run id). While the script runs, each line of its `events.jsonl` is
  mirrored into the run's events, and each inner step's `prompt.md` and output files are copied into
  the run as documents. A missing folder is not an error.

On the dashboard the run shows as `waiting` (⏸) with its resume command, and the script step lists the
journal's inner steps with their time, tokens, cost and documents.

### Keep the layer in your repository

Up to here the layer has been a folder beside your repository. Most teams will want it versioned with
the code, so that changes to it go through the same pull requests:

```bash
al init ~/code/myapp --in-repo            # creates ~/code/myapp/agentic
```

In `agentic.rkt`, the codebase root is then `".."` and the layer says where it lives:

```racket
(codebase #:root ".." …)
(layer in-repo #:dir "agentic")
```

Then `al gen ~/code/myapp/agentic`, commit the `agentic` folder, and run workflows from the repository:
`uv run agentic/adws/adw_sdlc.py "…"`. What is committed: the definition, your templates and the
generated prompts and workflows. What is ignored: everything a run produces (working copies, logs,
proof, the task list). Runs leave `git status` clean.

One rule comes with this. An ordinary workflow that changes anything under `agentic/` is stopped and
handed to a person, whatever its review setting: agents do not get to rewrite their own instructions
on the way past. Layer changes go through `al improve`.

## When al cannot find a tool: `al doctor`

`al doctor` shows where al finds each program it runs, and its version:

```bash
al doctor ~/code/myapp.al
```

```
tool    found where                              version
racket  ~/racket/bin/racket (~/racket/bin)       Welcome to Racket v9.0 [cs].
raco    ~/racket/bin/raco (beside racket)
uv      ~/.local/bin/uv (PATH)                   uv 0.9.2
git     /usr/bin/git (PATH)                      git version 2.47.0
claude  ~/.local/bin/claude (PATH)               2.1.0 (Claude Code)
```

With a layer its settings count too (`local.env`, `~/.config/al/<name>.env`) and the agent CLIs are the
ones its workflows use; without one, `claude`. `--json` prints the same rows as a document
(`{"ok": …, "tools": [{"tool", "found", "path", "source", "version", "looked", "sentence"}], "dashboards": […], "disk": …}`).
`al doctor` also reports a running dashboard whose Python no longer exists (a pruned or rebuilt uv cache),
one line below the table, such as `dashboard (pid 4242): its Python … no longer exists; restart the
dashboard`; `--json` lists these under `"dashboards"` (`[{"pid", "python", "sentence"}]`).

After the table, `disk:` lines say where the disk space went: the layer's worktrees (and how many belong
to settled runs), its run records, al's podman images (the layer's current one, its old ones, those of
al's test suites and any other `al-*`), what the test suites left, pytest's temporary directories and the
free space where the layer is. Below 10% free a warning line follows. The figures here are invented:

```
disk: worktrees 14 (6.2G), 9 of settled runs
disk: run records 212 (310M)
disk: images layer 1 (1.9G), old 2 (3.6G), test 3 (2.4G), other al 4 (5.1G)
disk: test leftovers 2 containers (0 running), 3 images (2.4G); al sandbox LAYER prune --tests removes them
disk: pytest temp /tmp/pytest-of-ada (1.2G)
disk: free 7.8G of 98G (8%) on /home/ada/code/myapp.al
disk: warning: only 8% free on /home/ada/code/myapp.al; settled worktrees (al runs LAYER prune), test leftovers (al sandbox LAYER prune --tests) and pytest temp dirs can go
```

Without a layer there are no worktree and record lines; without podman the images line says
`disk: images: podman not found`. The disk lines never change the exit code.
`--for gen,author --agent mock` checks only what those subcommands need and prints `ok`, or one sentence
per missing tool. It exits 4 when a tool is missing; every other subcommand that finds a prerequisite
missing stops the same way, before any work:

```
al: author: racket is missing: al looked at AL_RACKET (not set), PATH, ~/.nix-profile/bin, ~/.local/state/nix/profile/bin, /etc/profiles/per-user/$USER/bin, /nix/var/nix/profiles/default/bin, ~/.local/bin, ~/racket/bin, /usr/local/racket/bin, /opt/racket/bin; install Racket (https://racket-lang.org) or set AL_RACKET=/path/to/racket in the layer's local.env or ~/.config/al/tools.env.
```

A setting that names something that is not an executable file is reported as such; al never falls back
to another copy behind it.

**On a deployed host** (`al deploy`), the same search runs on the host: a setting in
`~/.config/al/tools.env` (or `<name>.env`) there, the login `PATH`, the per-user folders. The units'
`Environment=PATH=` holds the folder of each tool it found, then the login `PATH`, so a unit finds `uv`
and the agent CLI even when only an interactive shell would. Racket is required on the host only when the
dashboard unit is installed and the host has an al tool (the dashboard's actions compile layers there);
otherwise it is `not needed`. A missing tool fails the deploy with its preflight row, before anything is
changed. The paths are recorded in `~/.config/al/<name>-tools.json` on the host, and
`al deploy LAYER --to HOST --status` lists the tools now and at the deploy, with a line such as
`drift: uv moved: was …, now …; run al deploy again so the units' PATH follows` or
`drift: claude vanished: was …`.

## Running a layer on another machine

A layer that is committed with its repository (`(layer in-repo …)`) can run on a server. Say in
`agentic.rkt` what that machine must have, once per kind of machine:

```racket
(registry #:address-env "AL_REGISTRY")
(host #:id server #:provision script #:units (cron dashboard) #:dashboard-port 8770 #:images pull)
(host #:id nix #:provision home-manager #:images load)
```

`al gen` then writes three files for each host under `env/hosts/<id>/`, and you commit them with the
layer: `home-manager.nix` (a Home Manager module), `nixos.nix` (a NixOS module) and `provision.sh` (a
shell script for Debian/Ubuntu, Fedora and Arch). None of them names a host, a user, an address or a
secret. `#:provision` picks the one `al deploy` uses:

- `script`: the shell script installs the missing distribution packages (podman and its rootless
  helpers, git, curl), adds the user's subuid/subgid ranges and turns on lingering, each through
  `sudo -n`. Without privilege it installs uv and the agent CLI at pinned versions into
  `~/.local/bin`, after checking their sha256. `sh provision.sh --check` shows the plan and changes
  nothing.
- `home-manager`: `al deploy` writes `~/.config/al/<name>/home.nix` on the host, a small file that
  imports the module from the checkout and sets the checkout's path, then runs `home-manager switch`.
  You import that file from your Home Manager configuration once; the module then owns the units.
- `nixos`: the same with `~/.config/al/<name>/nixos.nix`, and `sudo -n nixos-rebuild switch`.

`al deploy LAYER --to HOST --as ID --provision` reads what the host has, prints the plan with every
privileged command, asks once (`--yes` skips the question; without a terminal it stops with exit 4)
and applies it. Then it checks the host again and deploys. The units' PATH comes from the tools that
second check finds, so it holds what provisioning installed (`~/.local/bin` for the script style), and
those paths are what `~/.config/al/<name>-tools.json` records. Without `--provision`, deploy installs
nothing and prints the command that would. On a Debian host that lacks podman, uv and the agent CLI:

```
provisioning plan for notes (host server):
  packages (debian): missing podman uidmap slirp4netns
    privileged: sudo -n apt-get install -y --no-install-recommends podman uidmap slirp4netns
  subids: ok
  uv 9.9.1: missing; installs into ~/.local/bin (sha256 checked)
  claude 9.9.2: missing; installs into ~/.local/bin (sha256 checked)
  linger: off (the units would stop when alhostuser logs out)
    privileged: sudo -n loginctl enable-linger alhostuser
provisioning: 4 item(s) to do; nothing was changed (--check)
installed uv 9.9.1 into ~/.local/bin
installed claude 9.9.2 into ~/.local/bin
+ sudo -n apt-get install -y --no-install-recommends podman uidmap slirp4netns
+ sudo -n loginctl enable-linger alhostuser
provisioning: done
preflight after provisioning:
…
image: pulled notes:recipe-8061e87a059a, recipe 8061e87a059a checked, tagged al-notes:8061e87a059a and al-notes:latest
units:
  unit                        enabled  active
  al-notes-cron.service       enabled  active
  al-notes-dashboard.service  enabled  active
  linger: yes
```

A second run finds nothing to do and says `provisioning: nothing to do`. When the host refuses
privilege, deploy stops before it touches the repository or the units, and prints the privileged
commands for a person to run.

`al deploy … --as ID --status` adds a drift table: what the declaration wants next to what the host
has. It changes nothing:

```
provisioning (host server, #:provision script):
  fact             wanted        on host
  podman rootless  yes           yes                        ok
  subids           yes           yes                        ok
  uv               9.9.1         uv 9.9.1 (fake)            ok
  claude           9.9.2         9.9.2 (Claude Code, fake)  ok
  linger           yes           no                         drift
  units            2 active      2 active                   ok
  image recipe     8061e87a059a  8061e87a059a               ok
1 fact(s) drifted: al deploy …/notes/agentic --to deploy-host.example --as server --provision
```

**The sandbox image.** By default (`#:images build`) every host builds the image from
`env/Containerfile` at its first run. With a `(registry …)`, one machine builds and tests the image,
and every host uses exactly that one. It is the image a run asks for, `al-<name>:<recipe hash>`
(see `al sandbox LAYER status`): the hash covers `env/Containerfile`, the files it copies from `env/`
and the base image, and the image carries it as its label `al.recipe`:

```
$ al sandbox agentic push
image: al-notes:8061e87a059a is missing; building it from env/Containerfile
…
pushed al-notes:8061e87a059a to the registry as notes:recipe-8061e87a059a (recipe 8061e87a059a)
```

The registry declaration holds only names of variables. Put the address (and, with
`#:username-env` / `#:password-env`, the login) in the environment or in `local.env`, and on the host
in `~/.config/al/<name>.env`. A host with `#:images pull` pulls the image of the layer's recipe. With
`#:images load`, `al deploy` sends the image over the ssh connection and no registry is needed.
Either way the host checks the label first and then tags the image `al-<name>:<hash>` and
`al-<name>:latest`. If the label differs, the host untags both and builds its own at the first run:

```
image: recipe eeeeeeeeeeee on the host, 8061e87a059a in the layer: it will be built on the host at the first run
```

With `#:fallback-build #f` the deploy stops instead.

A deploy also works while runs are in flight on the host. The checkout is updated through a
temporary repository, so commits that live only in a run's private object store never get in the way.
## Let a stand-in decide when a run stops

Many stops need only a small decision: run a flaky check again, build again with one more
instruction, start a run that died again, or mark a run nobody needs as abandoned. The **stand-in**
makes that decision for you, or proposes it. It makes one agent call, on the heavy tier of the
workflow's agent (so `al models --set heavy=…` applies), reads what you would read (why the run
stopped, what the agents asked for, the review's verdict, the gate's reasons, the end of the log,
its own earlier decisions) and answers with one action.

Each action belongs to a **decision kind**, one of the decisions a person is asked for today:

| kind | when | what the stand-in does |
|---|---|---|
| `resume` | a run stopped and was handed to you | runs it again from a step, unchanged (`resume`) or with an instruction (`resume-with`) |
| `restart` | a run failed or died and nothing replaces it | starts the same request again; the new run records that it replaces the old one |
| `answer` | a run waits at a script step | continues it, optionally with an instruction |
| `integrate` | a handed-over run whose target moved | starts a run of the same workflow that integrates its branch onto the current target |
| `land` | a handed-over run whose automatic review passed | runs its ship step again: the gate decides on the current target |
| `settle` | a finished run that needs nothing more | marks it landed, superseded or abandoned; you can undo it |
| `promote` | a promotion waits for an approval | records approve or refuse as `stand-in` and continues the promotion: its approval rule decides |
| `retry-job` | a dashboard job failed | retries it from its first step that did not pass |

It can also say `ask-human` (it cannot decide) or, for a stopped run, `abandon` (leave the hand-off
as it is); both leave the item with you.

It has two modes. With **suggest**, nothing happens until you answer. With **auto**, it takes the
decisions in its **scope** by itself and proposes the others. The default is **off**, which changes
nothing.

**Declare the scope** in `agentic.rkt`. Without a declaration the scope is `resume` only, at most
twice per run:

```racket
(stand-in auto #:model-set heavy #:may (resume restart answer integrate settle)
          #:never (land promote) #:max-actions-per-run 3 #:max-per-hour 12
          #:escalate-to (dashboard notify))
```

`#:may` lists the kinds it may take alone, every other kind it only proposes, and a kind in
`#:never` it neither takes nor proposes. After `#:max-actions-per-run` actions on one run (and the
runs that replace it) or `#:max-per-hour` in the layer, the item goes to you with the history; with
`notify` in `#:escalate-to` you also get a message. `al explain` says it in plain words:

```text
Who stands in for a person  (lines 7–9)
  A stand-in (auto) reads what a person would read when a run needs one. Alone it may: resume,
  restart, answer, integrate and settle. It only proposes: retry-job. It never touches: land and
  promote. At most 3 actions per run and 12 per hour; after that, and whenever it is unsure, the item
  goes to a person (the dashboard's Needs you list and a notification).
    - It never acts on a run a person touched since it stopped
    - It never overrides a rejected review
    - It never lands work that touches a protected path or has a failing required check
    - It never approves its own work
    - It never changes a file: a call that did is discarded
    - land and promote only ask the gate again; the gate and the promotion's approval rule decide
```

Those six lines are **hard limits**: they are checked in code after the model answered and again
before the action, and no setting lifts them.

**Switch it** on this machine, like `al models`. The setting lives in `agents/settings/decider.json`
and is never committed (`al check` fails if it is). It wins over the declared mode. Its `--may` list
is what the stand-in takes alone on this machine: any kind except the layer's `#:never` kinds, also
one beyond the declared `#:may` (the dashboard marks it "beyond the layer's declaration (local
setting)"). The dashboard's Stand-in panel writes the same file and also sets the two limits there
(per run, 1 to 20; per hour, 1 to 1000), which then take the place of the declared ones:

```console
$ al decider ~/code/myapp.al --set suggest
mode: suggest (local setting)
scope: may resume; suggests restart, answer, integrate, settle, land, promote, retry-job
limits: 2 actions per run, 12 per hour
declared: not declared
delegation: off
modes: off (a person reads every hand-off), suggest (the stand-in proposes, a person answers on the dashboard or with `al answer`), auto (the stand-in takes the decisions in its scope by itself, at most 2 per run, and proposes the others)
settings: ~/code/myapp.al/agents/settings/decider.json (local to this machine, never committed); applies to runs that stop from now on; one run: --decider MODE
```

For a layer that declares `(stand-in auto #:may (resume restart) #:never (promote) #:max-actions-per-run 4)`:

```console
$ al decider ~/code/myapp.al --may resume
mode: auto (layer)
scope: may resume; suggests restart, answer, integrate, settle, land, retry-job; never promote
limits: 4 actions per run, 12 per hour
declared: (stand-in auto #:may (resume restart) #:never (promote))
…
$ al decider ~/code/myapp.al --may resume,promote
al decider: promote is in the layer's (stand-in … #:never): the stand-in neither takes nor proposes it
$ al decider ~/code/myapp.al --pause
mode: auto (layer), paused
```

`al decider LAYER` alone shows all of it, `--unpause` continues after a pause and `--reset` drops the
local setting. `AL_DECIDER=auto` in the environment wins over the setting, and `--decider MODE` on
one run wins over both (`uv run adws/adw_change.py "…" --decider auto`; the dashboard's start form
has the same choice).

**On the dashboard** the Now view has a **Stand-in** panel per layer: the mode as three choices, the
scope as check boxes, the limits, **Pause**, how many items it handled today and how many wait on
you, and a live log. A run that waits on a suggestion shows it on its page with three buttons: **Go
ahead**, **Yes, with this change** and **No, I decide**; the runs list shows `proposes: …` in the
row. **Ask the stand-in** on a failed, died, handed-over or waiting run gets you a proposal for an
old item, whatever the mode, and changes nothing else. The stand-in only takes items that stopped
after it was switched on; for the older ones the panel offers **Handle the N items already
waiting**, which first lists what it would do with each and then **Do these M**. A run's page lists
every decision (who, what, why, what happened next) and what the stand-in's calls cost. To keep the
loop running without the page, add `#:systemd #t` to the declaration: `al gen` writes
`systemd/al-<name>-stand-in.service`, which runs `adws/dashboard.py --stand-in-only`.

### A standing delegation

With a **standing delegation** the stand-in decides the items under Needs you instead of leaving them
there, and hands an item to you only for a fixed list of **reserved classes**. It is one person's
delegation, so it is a local setting of this machine (in the same `agents/settings/decider.json`,
never committed), off by default, and it acts only in mode **auto**:

```console
$ al decider ~/code/myapp.al --set auto --delegate on --sweep-minutes 30
mode: auto (local setting)
…
delegation: on (sweep every 30 min; reserved: live-trading, money, credentials, promotion, holdout, gate-waiver, delete-data, protected-path, irreversible)
```

`--delegate off` ends it; the dashboard's Stand-in panel has the same switch. Under the delegation:

- **Always the heavy tier.** Every call of the stand-in runs on tier `heavy` with the layer's current
  local model for it (`al models --set heavy=…`), whatever the run itself was started with
  (`--model-set base` no longer carries over to the stand-in, in any mode). The decision records the
  tier and the model.
- **Reserved first, without a model call.** A spending or usage stop, a promotion, a protected path,
  a credential the run asks for, a change under `live/` or `live.d/`, a rejected review (setting the
  gate aside), and whatever the agents addressed to a person about money, credentials, holdout data or
  forward looks, deleting data or anything irreversible: the item is not decided. You get one
  `needs-human` message, `[al] LAYER: reserved: CLASS — run ID`, with one question, whatever
  `#:escalate-to` says, and the item stays under Needs you marked `reserved: CLASS`. A request text
  alone never makes an item reserved.
- **The baseline rule.** A run's failing checks are compared with the target branch: when every
  failing test of the run also fails in the last batch of the target at its current tip (the kit
  workflow verify-batch, `al batch LAYER run`), the failures are the target's own. Then, and with
  green checks, the stand-in may choose `approve`: what the run waits for is approved as `stand-in`
  (Approve & resume, Approve & ship), or, for a run that stopped at such a check, the approval
  `baseline:CHECK` is recorded and the run goes on from the next step. The gate still answers
  `check-failed`; the ship approval shows the check as `baseline` and is offered only while the batch
  still proves it. Without a batch for the target's tip the stand-in starts one and looks again when
  it is done; a log without test ids can never be baseline.
- **A defect becomes a bug run.** `bugfix` starts a new run whose request begins with `Bug:` (the
  defect, the run it was found in, the failing tests), linked from the decision.
- **Never loop.** When a run stops with the same failure set an earlier automatic attempt (the
  stand-in's resume, restart, answer, integrate or land, or the Automatic switch) was meant to cure,
  or the per-run limit is reached, those actions are not offered again: the stand-in approves, starts
  a bug run, settles, or escalates. The Automatic switch refuses an identical failure set too, with
  or without a delegation.
- **The sweep.** The run's own decide step steps aside; the stand-in's loop (the dashboard, its
  `--stand-in-only` unit or the cron trigger) offers every stuck run again once it waited
  `--sweep-minutes` (also runs from before the switch-on), at most three times per stop. Without one
  of them running nothing decides. To see what it would do, without a model call and without writing
  anything:

```console
$ uv run adws/standin.py sweep --dry-run
delegation: on (sweep every 30 min, mode auto)
dec1de01  95 min  escalate reserved: money  [heavy claude-opus-5-5]
dec1de02  95 min  ask the heavy model (actions: approve, resume, resume-with, restart, settle, bugfix, escalate)  [heavy claude-opus-5-5]
```

`escalate` with the class `none` (it could not decide) is recorded as failed. The Stand-in panel
counts per day what it decided, escalated and failed.

History: why items sat under Needs you before the delegation. The run logs named in the request were
not readable from the run that added it, so these causes come from the code:

| # | What was seen | The cause |
|---|---|---|
| A | "decider: not used: auto rounds used up" left runs stuck | at the per-run limit a call still ran, then ended as escalated, and with `#:escalate-to (dashboard)` nothing was sent and nothing looked again |
| B | an item was looked at exactly once | any entry for a stop, also a failed call, marked it as seen for good |
| C | existing items were never offered | the loop only takes runs that stopped after the switch-on |
| D | the call ran below the heavy tier | a run's own tier override and its old model remap applied to the stand-in's call |
| E | `ask-human` when the only failures were the target's own | nothing compared a run's failing tests with the target |
| F | the same failing run restarted about hourly, three times | two separate budgets and no comparison of failure sets |
| G | proof rows no check can satisfy made it ask a person | a stop for the layer author, the operator or an approver is not the stand-in's (unchanged) |
| H | a pull request carrying a protected file an earlier reviewed commit changed was refused | the gate's refusal (unchanged); such an item now reaches you as one `reserved: protected-path` question |

A suggestion for a stopped run also goes into `agents/<run id>/decision.md` and into the run's
`needs-human` message (e-mail or command notifier), whose subject ends in `[decide <run id>-<code>]`.
A round that resumes by itself sends no `needs-human` message, because the resumed run reports its
own outcome.

In mode **auto** the decider can also start `al integrate` for a run that ended handed over because it
could not merge (see "Resolve with an agent"). That is off until the layer says so with `"decider":
true` in `templates/integrate.json` (`al integrate LAYER --set decider=true`). It needs no agent call:
whether a run can be integrated is decided by rules, the same ones `al integrate` applies. The run's
log then ends with `decider: integrating with an agent: run <id>`. With `"decider": true` the stand-in
also starts the `blockers` and `proof` plans of `al assign` for a run whose review rejected it (see
"Give a stopped run to an agent"), once per run and never for an item only a person may decide; the
log then ends with `decider: given to an agent (blockers): run <id>`. In mode **suggest** nothing is
started.

A suggestion, as `decision.md` records it:

```text
# Decision for run dec1de0a

- mode: suggest
- action: resume
- from step: test
- stopped at: test
- status: suggested
- round: 0

## Summary

The test check looks flaky: the build is fine, run it again.
```

**Answer it** with one word, on the command line or with the buttons on the run's page. `go` applies the suggestion, `alter TEXT` applies it with your changes
added (a suggestion to abandon or ask a human then becomes a resume from the step that stopped,
with your text as the instructions), `explain` sends the decider's full explanation through the
same notifiers, and `reject` leaves the run with you:

```console
$ al answer ~/code/myapp.al dec1de0a go
run dec1de0a: go: resuming (from step test)
$ al answer ~/code/myapp.al dec1de0a go
al answer: run dec1de0a has no suggestion waiting for an answer (decision status: resuming)
```

The resumed run starts in the background, in the same worktree and on the same branch. Its request
now ends with a `## Decision` section holding the instructions, so every later step sees them.

**Answer by e-mail.** Reply to the `needs-human` message with one line (`go`, `yes`, `alter: use the
v2 API`, `yes but keep the old column`, `explain more`, `reject`, `no`) and keep the subject, because it
carries the code. To have replies read, give the layer a mailbox in `local.env`:

```text
AL_DECIDE_IMAP_URL=imaps://USER:PASSWORD@imap.example.org/INBOX
```

The cron trigger reads unseen replies on every poll, and `al answer LAYER --mail` reads them once. A
reply counts only if it carries the code and comes from an address in the e-mail notifier's `#:to-env`
variable. Messages without a `[decide …]` token are left unread. Plain `imap://` is accepted only
to this machine.

**Answer by webhook.** A layer with a webhook trigger that enables `payload` events accepts:

```json
{"decision": {"run": "dec1de0a", "code": "<the code from the subject>", "answer": "go"}}
```

It is signed like every other payload. The reply is 200 when the answer was applied, 409 when it was
refused (wrong code, or nothing waiting), and 400 for a bad payload.

**What the stand-in never does.** It never merges, deploys or approves in the gate's place: a
resumed run passes every check, the review and the shipping gate again, `land` asks that gate again,
and `promote` adds one approval that the promotion's own rule counts. Besides the hard limits above,
it is never used for a workflow with `#:changes layer` (a person always approves those), for a run
that a spending or usage limit stopped (money is your decision) or for a fan-out candidate. If its
own call fails or answers something invalid, the run and its hand-off stay exactly as they were. An
answer on the dashboard goes through the same entry as `al answer`, a mail reply and the webhook,
so the channels cannot disagree; `alter` does not apply to `land` or `promote`.

## Where it runs: platforms

`al doctor --platform` says what this machine can run. It asks only podman and Nix about themselves and
changes nothing:

```
$ al doctor --platform
al doctor --platform: what this host can run

  os                 Linux x86_64
  podman             5.2.1, rootless
  nix                2.24.9, flakes enabled
  host browser       chromium
  environment kinds  worktree, nix-devshell, podman
  browser feature    nix-devshell, podman
  zero-touch         yes

zero-touch: a workflow that ships without a person can run here (it runs in podman)

notes:
  - podman runs natively; rootless podman is what al expects
  - the browser feature of a nix-devshell option (#:browser #t) works: Chromium from nixpkgs
```

| Host | worktree | nix-devshell | podman | zero-touch |
|---|---|---|---|---|
| Linux x86-64 / arm64 | yes | yes (browser feature: yes) | yes, rootless | yes |
| macOS | yes | yes (browser feature: no, use podman) | through `podman machine`: bind mounts slower, only shared folders (home) mountable, ports forwarded to 127.0.0.1 | yes, with a running machine |
| Windows | inside WSL | inside WSL | through `podman machine` (WSL); keep app and layer in the WSL filesystem | yes, with a running machine |
| neither podman nor Nix | yes | no | no | no (compiler rule) |

On arm64, the images you use must exist for `linux/arm64`. `--json` prints the same facts as JSON.

## Run on several machines

One machine fills up: every run, every check and every agent call share it. A layer can say which
other machines its runs may execute on. The machine that holds the layer is called `home`; every
other one is a `(host …)` you have deployed to (the section above).

```racket
(host #:id build-1 #:images pull)
(host #:id build-2 #:images pull)
(placement auto #:hosts (home build-1 build-2)        ; where runs may execute, in this order
           #:prefer least-loaded                       ; or first: the first host with a free run
           #:max-runs-per-host 2                       ; replaces (concurrency #:max-runs) on every host
           #:reserve ((host build-2) (classes (chore bug))))   ; keep one host for small work
```

No address is written in the layer. On the home machine, put each host's address (what `ssh HOST`
accepts) and the git source in `local.env` in the layer folder, or in `~/.config/al/<name>.env`:

```
AL_HOST_BUILD_1=build-1.example
AL_HOST_BUILD_2=build-2.example
AL_GIT_SOURCE=git@forge.example:team/notes.git
```

The **git source** is the one repository every machine reaches: the forge's clone URL, or the home
repository over ssh. Each host holds its own `AL_GIT_SOURCE` (the URL as seen from there) in its
`~/.config/al/<name>.env`; `al deploy` lists it as missing until it is there. Then:

```
al gen agentic && git commit && git push          # hosts run what the git source holds
al deploy agentic --to build-1.example --as build-1
al hosts agentic status
```

```
placement: auto, prefer least-loaded, at most 2 runs per host
host     runs  cpus  load   memory free  disk free  image  login                   state
home     0/2   12    13.70  39.6 GB      20.9 GB    no     claude-code: own login  ok
build-1  0/2   12    13.70  39.5 GB      20.9 GB    yes    claude-code: own login  ok
build-2  0/2   12    13.70  39.6 GB      20.9 GB    yes    claude-code: own login  ok
```

That table is what the scheduler sees when a run starts: it asks every host once, picks one by
`#:prefer` and starts the run there. A host that does not answer shows `no answer` and is skipped.
`al host agentic build-1 doctor` checks one host and says which login it has:

```
host build-2:
  ok      git                found
  ok      uv                 found
  ok      podman             rootless
  ok      agent claude-code  found
  MISSING login claude-code  none
          fix: log in on it, or name a token (ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN) in its env file
  ok      git source         answers
1 missing
```

A host without a login for the workflow's agent is never picked, and naming it refuses the run
before anything starts (exit code 3):

```
adw_change: refused: host build-2 has no usable login for claude-code: log in on it, or name a token (ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN) in its env file; see: al host LAYER build-2 doctor
```

Nothing else changes in how you start work: the dashboard, the triggers and `al run` all go through
the scheduler. `al run agentic /change "tidy the readme" --on build-1` picks the host by hand. The
run's steps, logs and proof appear on your dashboard while it runs there, with the host next to the
run, and the summary says where it ran:

```
ship:      merge -> origin/main (shipped=True)
host:      build-1 (delivered chore/b1c5a4c8-tidy-the-readme at c2fd5ed8caa7; gate on home)
```

What a run on another host may do is small. It works in its own clone of the git source and pushes
one branch, its own, never forced. Your home machine then fetches that branch, checks that it is the
commit the run reported, runs the required checks again and only then merges: the review gate and
the default branch stay on the machine you sit at. A run that fails on a host is handed to a person
by the home machine, like any other stopped run.

Some workflows stay on `home`, and `al explain` says which and why: one that runs a command marked
`(cmd … #:needs-home #t)` (a local database, a licence, a device), one with a script step that
waits (`#:waiting-exit`), one that changes the layer, and one without a `worktree` environment.

If a host stops answering for `#:lost-after` seconds (default 120), its run is marked `lost` with
everything received so far. Start it again elsewhere:

```
al run agentic --restart b1c5a4c8                  # on another host, from the last commit it pushed
al run agentic --restart b1c5a4c8 --on build-2
al run agentic --follow b1c5a4c8                   # the host is fine, only the process on this machine died
```

Steps that finished before that push are skipped; later ones run again.

Two limits to know. A sandbox that publishes ports (`#:publish`) should keep `#:max-runs-per-host 1`
on other hosts: two runs that start in the same instant there could lease the same ports. And a
host with `#:images build` and no `(registry …)` builds the sandbox image itself at its first run;
`al gen` warns about it.

## When something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| a step fails with `step-discipline: the build step committed …` (or `created ref …`, `left validate-x at the top of the layer directory`) | the agent did another step's job: only the commit step commits, and nothing but the run's own state may appear at the top of the layer. This is a step-discipline violation, not a test failure | the detail lists what the runtime undid (HEAD reset with the changes kept, stray files moved to `agents/<run id>/scratch/stray/`) and what it left for you (a ref, the main checkout); delete a stray ref with `git branch -D` and run again |
| a check fails with `timed out twice (300 s, then 600 s)` | the check hit its time limit, was run once more with twice the limit (without the resolve agent), and hit that too; the detail quotes its last progress line | a slow or busy machine: raise the cmd's `#:timeout`, or run fewer runs at once (`#:max-checks`) |
| `al check` notes `template … (yours) has no "Your step" block` | a template you ejected before the block existed does not tell the agent which step it is | add a line `{{step_block}}` right after its front matter, as in the kit's version, then `al gen` |
| `al gen` says a template uses an unknown placeholder | a hand-written template has a typo in `{{…}}` | fix the name; use only the placeholder names that appear in the kit's templates (`kit/templates/`) |
| a run waits with `waiting for a free runs slot` | the concurrency limit is reached | wait, or raise `#:max-runs` |
| `status: failed` and a `[needs human]` pull request | the run stopped and handed over | read "Why this stopped" in it |
| `decision:  suggest … (suggested)` in the run summary | the stand-in proposes a next step | the buttons on the run's page, or `al answer LAYER RUN go`, `alter TEXT`, `explain` or `reject` |
| `git-integrity` failure | something in the container altered git metadata it should not | inspect `trees/<run id>`; nothing was shipped |
| `al gen` stops with "edited by hand" | a generated file was changed directly | see step 14: eject the template, or `--discard-edits` |
| the agent cannot edit files or run commands | permission mode or allowed tools too narrow | adjust `#:permission-mode` / `#:allowed-tools` on the agent |
| leftover branches or copies after experiments | runs you interrupted | `git -C ~/code/myapp worktree prune`, then delete the branches |
| a run refuses to start with exit code 3 | today's spending limit is reached | raise `#:day-usd`, or wait until tomorrow |
| an `al` command exits 4 with `… is missing: al looked at …` | a prerequisite (racket, uv, git, the agent CLI) is not where al looks | install it, or name it in `~/.config/al/tools.env`; `al doctor` shows what al sees |
| `al adopt` refuses to write | a file it wrote earlier was edited by hand | move your change into `agentic.rkt`, or `--force` |
| a run fails at `preflight` with a table | its container lacks something the workflow needs | the `fix` column names the declaration to change; `al gen`, then `al sandbox LAYER doctor` until it passes |
| the image did not change although you changed `env/Containerfile` by hand | the Containerfile is generated: `al gen` overwrites it from `agentic.rkt` | change `#:packages` / `#:setup` in `agentic.rkt`; `al sandbox LAYER status` shows the recipe hash |
| the image is older than the pinned packages you expect | with a toolchain, `env/flake.lock` and the toolchain's declaration are part of the recipe: a changed lock or declaration is a new recipe | it is built at the next run or by `al sandbox LAYER build`; `al sandbox LAYER update` re-pins nixpkgs in `env/flake.lock` |
| `nix flake lock` / `update` fails with `HTTP error 403 … API rate limit exceeded` | Nix resolves `github:` inputs through the GitHub API, which allows 60 anonymous requests an hour per IP address; a shared address (mobile network, VPN, CI) runs out | log in with `gh auth login` or set `GITHUB_TOKEN`/`GH_TOKEN`: al hands the token to every nix call it makes as `extra-access-tokens` in `NIX_CONFIG` (the process environment, never a command line or file); tokens you set in `NIX_CONFIG` yourself win, `AL_NIX_GITHUB_TOKEN=off` turns this off |
| a podman or Nix environment does not start on this machine | podman or Nix is missing, stopped or not set up for al | run `al doctor --platform`: it says what is missing and what can run here |
| a run fails at its `prepare` step | an install command of `#:prepare` (or the dev container's `postCreateCommand`) failed | read its log on the dashboard or in `agents/<run id>/scripts/prepare.1.log` |

Every run leaves `agents/<run id>/`: `state.json` (what happened), `run.log`, each step's exact prompt
and raw agent output, and each check's log. Start there.

## What it costs

From the real runs in this repository (all measured with Claude Opus 5.5 on every step, before the
default for planning, building and review became Fable 5.2): a small change with tests costs about
$0.50 to $0.70 and takes two to three minutes; a feature with a recorded video and two reviewers costs
$1.30 to $2.40; a change that is rejected, fixed and reviewed again about $3. Every agent step costs
roughly $0.08 to $0.16 before it does anything, for reading its prompt, so a workflow with five agent
steps starts at about $0.60. On this repository itself, with five test suites as checks, one small
change took 12½ minutes and $1.01. Dry runs, `al verify` and `al check` cost nothing.

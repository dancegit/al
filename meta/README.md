# meta — commands that build a layer for a new codebase

These prompts run in the `al` repository, not inside a generated layer. They drive an LLM through the two
things only an LLM authors: the descriptor (`LLM.txt`) and the layer declaration (`agentic.rkt`).
Everything after that is deterministic. Arguments are plain positional (`$1`, `$2`, `$3`).

## Order of use

| # | Step | Consumes | Produces |
| --- | --- | --- | --- |
| 1 | `tools/al scout APP --into LAYER` (deterministic) | an application checkout | a draft `LLM.txt` and `scout.json` with each command's measured exit code and duration |
| 2 | `commands/scout-codebase.md` | `$1` checkout path, `$2` draft `LLM.txt`, `$3` `scout.json` (optional); reads `LLM.txt.template.md` | the final `LLM.txt`: verified, every command evidenced, gaps marked `UNVERIFIED` |
| 3 | `commands/author-layer.md` | `$1` `LLM.txt`, `$2` output path, `$3` preferences (`al author` builds them from `scout.json`); reads the layer's `AL-DSL.llms.txt` | an `agentic.rkt` that compiles |
| 4 | `commands/repair-layer.md` (only on a compile error) | `$1` `agentic.rkt`, `$2` compiler error text | the same file with the reported clause fixed, recompiled |
| 5 | `commands/review-layer.md` | `$1` `agentic.rkt`, `$2` `LLM.txt` | findings with severity and a pass/fail verdict |
| 6 | compiler, then generator (deterministic) | `agentic.rkt` | JSON IR, then the layer instantiated from `kit/` |
| – | `commands/demo-author.md` (run by `al demo`, once per run in a promoted range) | the run's material, bound by `al demo`: its spec, document with the demo hint, tests, screenshots and diff; the recipe's allowed steps, assertions and programs | one scene script as JSON, validated against the layer's `(demo …)` recipe and then recorded |

Loop: a blocker from step 5 goes back to step 3 (wrong choice) or step 2 (wrong or missing fact).
A compile error at any point goes to step 4. Generate only on `verdict: pass`.

## Files

- `LLM.txt.template.md` — the descriptor format: fixed sections in a fixed order. Step 2 fills it; steps 3 and 5 read nothing else about the codebase.
- `commands/scout-codebase.md` — reads the repository read-only and never invents a command; each one is cited in `Evidence`. It confirms or corrects the `## Delivery` section (the branching style and the proposed `(delivery …)` preset) with branch names, merges and CONTRIBUTING lines.
- `commands/author-layer.md` — maps `LLM.txt` facts to DSL choices through its decision table, then iterates against the compiler. It writes the proposed `(delivery …)` preset when `## Delivery` is evidenced, a `(testing targeted …)` clause with `#:targeted` forms for test commands that take test files (and a batch rhythm when a zero-touch workflow lands on the default branch), never lets a zero-touch ADW deliver where agents may not merge, and uses `#:deliver-to` for urgent routes. When `LLM.txt` says how the team accepts work, it declares a `(promotion FROM -> TO …)` per stage a person accepts (never agent or auto approval into a stage where agents may not merge). Its report puts the decisions under `### Decisions` and the omissions under `### Left out and why`, which the dashboard's Job page and `al author` show as sections.
- `commands/repair-layer.md` — fixes exactly what the compiler reported, from the alternatives the error lists; never deletes a clause to silence it.
- `commands/review-layer.md` — checks truth and fitness, which the compiler cannot: commands traceable to `LLM.txt`, protected paths carried over, no zero-touch without checks and artefacts, focus lines specific.
- `commands/demo-author.md` — not part of authoring a layer: `al demo LAYER --from FROM --to TO` runs it on the layer's own agent, once per run or pull request in the promoted range, to write the scene script of that change for the promotion's review video. It reads only; a selector, route or command comes from the change's tests, diff or code, never from invention; when nothing can be shown it answers a note. The answer is checked against the recipe (`#:steps`, `#:assertions`, `#:programs`), asked for once more when it is not valid, and recorded by `tools/showcase/review.py`.

## Principles

- `LLM.txt` is the only source of codebase facts; `docs/AL-DSL.llms.txt` is the whole language. Anything in neither does not exist.
- The compiler is the closed loop for coherence; `review-layer` is the closed loop for truth.
- Correct the layer rather than what it produced: when a generated layer misbehaves, correct `LLM.txt` or `agentic.rkt` and regenerate; do not hand-edit the generated files.

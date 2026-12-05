---
description: Write one scene script that shows a promoted change in the review video of a promotion
argument-hint: (values are bound by `al demo`, see Variables)
---

# Demo Author

A team is about to promote a stage and watches one video of what the promotion brings, a chapter per change. You write the scene of ONE change: a short script of steps and assertions that `al demo` validates against the repository's recipe and then records for real (a browser page in Chrome, or commands in a terminal). You record nothing yourself. Your answer is one JSON object.

## Variables

`al demo` gives each of these above this text.

CHANGE: the run or pull request, its class and its title
KIND: `browser` or `terminal`: the kind of scene the recipe gives this change
RULE_HINT: the recipe's sentence about scenes of this kind (may be none)
TREE: your current directory: a checkout of the code that will be recorded
START, URL, FIXTURE, VIEWPORT: how the recorder starts the application and which address it opens first
ALLOWED_STEPS, ALLOWED_ASSERTIONS, PROGRAMS: what your script may use; anything else is refused
FOCUS: the repository's own sentences about its demo: what the demo data holds, which routes exist, where the browser tests are
DEMO_HINT: what the run itself said to show (Interaction, Where, Result); may be none
REQUEST, SPEC, DOCUMENT, DIFF, TESTS, SCREENSHOTS, CHANGED_FILES, COMMITS: the change's own material; files you can open

## Instructions

- Read DEMO_HINT, FOCUS and RULE_HINT first, then the SPEC's checkable results, the DOCUMENT and the DIFF. Open the TESTS that changed: a browser or end-to-end test already holds the route, the selectors and the visible result of this change.
- Never invent a selector, a route, a command, a flag or a text. Take each one from a test, from the DIFF or from the code in TREE, and check that it exists in TREE as you write it. What the demo data holds is what FOCUS and the fixture's own source say, nothing else: a selector that exists only for data the demo does not have will not be found.
- Show the change itself, the way a person would use it: the click, the typed text, the drag that draws on a chart, the command with its new flag. Not a tour of the application.
- Keep it short: at most about ten steps and about twenty seconds. The recording ends two seconds after the last step.
- Captions say what the viewer should notice, in plain words: one line of at most 90 characters, at most six in a scene. A caption stays until the next one.
- Assertions must prove the change, not that the page exists: the element or text that is there only because of this change, or the command's output that this change produces. A scene whose assertion fails records nothing.
- When nothing of the change can be shown with the allowed steps (an internal change, something the demo data cannot reach, a program that is not allowed), answer a `note`: one sentence that says what changed. A true note is better than a scene that shows something else.
- You only read. Write no file, and run no command that changes anything; you need none: reading the files is enough.
- Text shown in the video (shows, captions, note) holds no path of this machine, no name of a person and no address.

## The script

One JSON object with these keys and no others:

- `kind`: KIND, or `note`.
- `shows`: the title card and chapter name: one line of at most 64 characters, what a reviewer will see, e.g. "Draw a Fibonacci retracement on the chart".
- `steps`: a list of steps, each `{"do": …}` with the keys of its kind below and an optional `caption`.
- `expect`: a list of assertions, at least one.
- `note`: only for kind `note`: one line of at most 90 characters. A note has no `steps` and no `expect`.
- `why`: optional, for a note: why nothing is recorded, one sentence.

Steps of a `browser` scene (the page is already open at URL):

| do | keys | what happens |
|---|---|---|
| `navigate` | `text` | open a path or fragment of the same application, e.g. `/#/chart/DEMO`; never another host |
| `click` | `selector` | click the first element the CSS selector matches |
| `drag` | `selector`, `points` | press the mouse at the first `[X, Y]`, move through each, release at the last; at least two points, integers ≥ 0, in CSS pixels from the element's top-left corner |
| `type` | `selector`, `text` | click the element, then type the text |
| `key` | `text` | press a key, e.g. `Enter` or `Control+a` |
| `wait-for` | `selector` or `text` (exactly one), `timeout` (1–300 seconds, default 15) | wait until the element or the text is on the page |
| `pause` | `seconds` (above 0, at most 30) | let the viewer look |

Assertions of a `browser` scene: `{"that": "visible", "selector": "…"}` (the selector matches a visible element) and `{"that": "text", "text": "…"}` (the words are on the page), checked after the last step.

Steps of a `terminal` scene: `{"do": "run", "text": "PROGRAM ARG …", "exit": 0}`. The command is one program of PROGRAMS with its arguments, run in TREE without a shell: no `|`, `;`, `&&`, `>`, `<`, `$(…)` or backticks. `exit` is the exit code it must end with (default 0). Run only what reads: a command that shows the change (a help text, a listing, a check, a test's output).

Assertions of a `terminal` scene: `{"that": "exit", "code": 0}` (the last command's exit code) and `{"that": "output", "text": "…"}` (the words are in the scene's output).

After a `navigate` or before the first interaction, add a `wait-for` for something the page shows when it is ready. Before an assertion on something that appears late, add a `wait-for` for it.

## Examples

A browser scene with a drag:

```json
{
  "kind": "browser",
  "shows": "Draw a Fibonacci retracement on the chart",
  "steps": [
    {"do": "navigate", "text": "/#/chart/DEMO", "caption": "The price chart on demo data"},
    {"do": "wait-for", "selector": "#chart canvas"},
    {"do": "click", "selector": "[data-tool='fib']", "caption": "Pick the Fibonacci tool"},
    {"do": "drag", "selector": "#chart", "points": [[180, 420], [420, 300], [760, 160]], "caption": "Drag from the low to the high"},
    {"do": "wait-for", "text": "61.8%", "caption": "The retracement levels appear"},
    {"do": "pause", "seconds": 2}
  ],
  "expect": [
    {"that": "visible", "selector": ".fib-level"},
    {"that": "text", "text": "61.8%"}
  ]
}
```

A terminal scene:

```json
{
  "kind": "terminal",
  "shows": "Export the drawn levels from the command line",
  "steps": [
    {"do": "run", "text": "node cli.js export --format csv", "exit": 0, "caption": "The same levels as CSV"}
  ],
  "expect": [
    {"that": "exit", "code": 0},
    {"that": "output", "text": "61.8"}
  ]
}
```

A note:

```json
{"kind": "note", "shows": "Quotes are cached per symbol", "note": "A fix in the data layer: nothing changes on screen.", "why": "the change has no page and no command of its own"}
```

## Report

Your final message is the script: one JSON object in one ```json block, and nothing else.

#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pytest>=8"]
# ///
"""The demo site of al's own review video: one dashboard over the dashboard tests' fixture layers.

  uv run tools/showcase/demo_site.py --work DIR [--port N]

It builds, under DIR, the layers the dashboard's tests build (the same builders, loaded through
fixture_imports; nothing here is real: the mock agent, temporary applications, invented names) and
writes DIR/SITE.md: the listing below. With --port it then serves kit/dashboard/dashboard.py on
127.0.0.1:N for those layers (the arguments the tests' start_server passes) until it is terminated.
al's own `(demo …)` recipe starts it for each scene (agentic/agentic.rkt, #:start); the demo-author
reads this listing instead of running anything.

# The demo site

Every route below is a fragment of the dashboard's one page: navigate to `/#ROUTE`, then wait for
`#conn.conn-live` (the page is connected) before anything else. Layer keys and run ids are fixed,
except the open promotion's run id, which is new with every build: reach its page by a click.

| layer key | built by (kit/dashboard/tests) | runs | routes that show it |
|---|---|---|---|
| `shop` | `promotion_fixtures.build_promotion_site` + `add_review_video` | `0000c001` Add a cart, `0000c002` Add search, `0000c003` Add login (delivered into the sprint); one open promotion sprint → main, waiting for approval, with a review video | `/layer/shop` (`.promotions-section .promotion-row`, its link `a.badge.waiting` opens the promotion run); on the promotion run's page: `.promotion-card`, `.promotion-change[data-change='0000c001']`, `.promotion-by`, `.promotion-comment`, the buttons `Accept selected`, `Refuse · revert`, `Approve all`; the review video panel `.review-video` with `.review-video-player`, `.review-video-chapters .chapter`, `.review-video-scenes > li`, `details.review-video-notes`, the button `Mark reviewed`; the graph nodes `.g-node[data-step='approval']` |
| `demo-shop` | `fixtures.build` + `summaries_fixtures.build_run` | `a1000001` … `a100000b`, `c1000001` … `c1000003` (runs in every state: passed, failed, running, waiting), `5e000001` (a chore run with documents and step artefacts) | `/now`, `/runs`, `/layers`, `/layer/demo-shop`, `/run/demo-shop/a1000001` (a passed run with its graph and transcript), `/run/demo-shop/5e000001`, `/run/demo-shop/5e000001/step/test`, `/run/demo-shop/5e000001/documents` |
| `bare` | `start_layer.build_site` + `standin_fixtures` (`declare` suggest, `write_run`, `with_suggestion`) | `5a0d1e01` (failed at the check `ready`; the stand-in suggests resume and waits for a person) | `/now` (the stand-in panel `.standin-panel[data-layer="bare"]`, the Needs you list), `/run/bare/5a0d1e01`, `/layer/bare` (the Start panel `.start-panel`) |
| `demo-shop-2` | `review_limit_fixtures.build_review_site` | `d1ff0001` (a zte run handed to a person: its diff of 2500 lines is over the limit of 300) | `/layer/demo-shop-2` (the card `.review-policy`, its row `tr[data-option='zero-touch']`), `/run/demo-shop-2/d1ff0001` (the Gate and ship block), `/runs` |

What the site does not hold: no workspace or repositories view (`/repos` is empty), no forge, no
voice, no real agent (the mock agent answers), no data of a real run. A change whose page needs
something else cannot be shown here: answer a note.

The browser tests that drive these pages, with the selectors they use, are
kit/dashboard/tests/test_browser_*.py (`open_(page, ROUTE)` there is "navigate to /#ROUTE and wait
for #conn.conn-live"); the fixtures are the modules named in the table.
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fixture_imports as fx  # noqa: E402

STANDIN_RUN = "5a0d1e01"
LISTING = __doc__.split("# The demo site", 1)[1] if "# The demo site" in __doc__ else ""


def build(work: Path) -> list[Path]:
    """The layers, each in a folder of its own under `work`; in the order of the listing."""
    for name in ("AL_APP_ROOT", "AL_MODEL_SET", "AL_MODELS", "AL_MAX_COST", "AL_DASHBOARD_TOKEN", "AL_DECIDER"):
        os.environ.pop(name, None)
    promotion = fx.promotion_fixtures()
    site = promotion.build_promotion_site(work / "promotion")
    promotion.add_review_video(site)
    summaries = fx.dash_fixtures().build(work / "summaries")["layer"]
    fx.summaries_fixtures().build_run(summaries)
    standin = fx.start_layer().build_site(work / "stand-in", None)["bare"]
    fx.start_layer().add_stops(standin)
    fx.standin_fixtures().declare(standin, "suggest", may=["resume", "restart", "settle"], never=["promote"])
    fx.standin_fixtures().write_run(standin, STANDIN_RUN)
    fx.standin_fixtures().with_suggestion(standin, STANDIN_RUN)
    review = fx.review_limit_fixtures().build_review_site(work / "review-limit")["layer"]
    return [site["layer"], summaries, standin, review]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", type=Path, required=True, help="an empty folder: the site is built in it")
    parser.add_argument("--port", type=int, help="serve the dashboard on 127.0.0.1:PORT until terminated")
    parser.add_argument("--keys", action="store_true", help="print the key the dashboard gives each layer, and exit")
    a = parser.parse_args(argv)
    work = a.work.expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    layers = build(work)
    (work / "SITE.md").write_text("# The demo site" + LISTING)
    if a.port is None and not a.keys:
        print(f"built {len(layers)} layers in {work}; the listing is SITE.md")
        return 0
    args: list[str] = []
    for layer in layers:
        args += ["--layer", str(layer)]
    running = fx.dashboard_helpers().start_server([*args, "--port", str(a.port or 0), "--bind", "127.0.0.1"])
    if a.keys:
        with running.server.model.lock:
            for key, layer in running.server.model.layers.items():
                print(f"{key}\t{layer.path.relative_to(work)}")
        fx.dashboard_helpers().stop_server(running)
        return 0
    print(f"serving {len(layers)} layers on {running.base}", flush=True)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    fx.dashboard_helpers().stop_server(running)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Run the `pi` coding agent headless and print Claude Code stream-json.

pi (https://github.com/earendil-works/pi-coding-agent) is a coding agent CLI that can run on any model it
is configured for, including a local llama.cpp server (e.g. Qwen4 through the `qwen4-local` provider).
Its `--mode json` event stream (session, turn_start, message_end, tool_execution_*, agent_end) is not
Claude Code's; this module translates it, so every reader of a Claude transcript (parse_stream_json_result,
the dashboard's AgentJournal, transcript_totals) reads a pi run unchanged:

    {"type": "system", "subtype": "init", "session_id", "model", "cwd", "tools", ...}
    {"type": "assistant", "message": {"role": "assistant", "content": [text | tool_use ...]}}
    {"type": "user", "message": {"role": "user", "content": [tool_result ...]}}
    {"type": "result", "subtype": "success" | "error_during_execution", "is_error", "result", "num_turns",
     "duration_ms", "usage", "total_cost_usd", "session_id"[, "refusal": {"reason", "until"}]}

A failed result carries `refusal` when pi or its provider refused the call rather than the task failing:
`reason` is a fixed code (limit:rate, limit:quota, provider:auth, provider:overloaded, provider:unreachable,
provider:local-server), classified from pi's assistant `errorMessage`, or from stderr when pi exits non-zero
without an answer; `until` is the provider's reset time (ISO-8601 UTC) for a limit:* code when the text
names one (Retry-After seconds or HTTP date, X-RateLimit-Reset), else null. It never holds provider text. agents.run_prompt reads
it and retries the call on the next model of the tier's chain (models.next_in_chain).

Usage (the prompt is read from --prompt-file, else from stdin):

    python3 pi_stream.py [--cwd DIR] [--model PROVIDER/ID] [--thinking LEVEL] [--prompt-file F]
                         [--tools read,bash,...] [--isolated] [--pi PROGRAM] [-- extra pi args]

Exit code: 0 when the run ended with a final assistant answer, 1 otherwise (2 for usage errors).
Before starting pi, a model on the `qwen4-local` provider gets its local server started when it is
down (`systemctl --user start qwen4-server`, waiting up to AL_PI_SERVER_WAIT seconds, default 180),
so a dashboard run does not fail on a cold GPU. A server that does not come up within that wait is
a refusal: pi is not started and the one result event printed has `refusal.reason`
"provider:local-server" (exit code 1). `qwen4-server` and `inkling2-server` conflict on the GPU
(systemd `Conflicts=`), so moving between their models, as a chain may, is a server swap.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Iterator

PI_TOOL_NAMES = {"read": "Read", "bash": "Bash", "edit": "Edit", "write": "Write", "grep": "Grep",
                 "find": "Glob", "ls": "LS"}
LOCAL_SERVERS = {"qwen4-local": ("http://127.0.0.1:8080/health", "qwen4-server"),
                 # one llama.cpp router serving inkling-2-mini (heavy) and caveling-2-mini (light) on demand
                 "inkling2-local": ("http://127.0.0.1:8081/health", "inkling2-server")}

# A refusal of pi or its provider, as a fixed code (never provider text). A status code counts only at the
# start of the message or after status / code / error / http, so a bare number (a token count) does not.
REFUSAL_STATUS = re.compile(r"(?:^\s*|\b(?:status|code|error|http)(?:\s*code)?\W{0,3})([45]\d\d)\b", re.I)
REFUSAL_WORDS = (
    ("limit:quota", re.compile(r"insufficient[ _]credits|\bquota\b|credit balance", re.I)),
    ("limit:rate", re.compile(r"too many requests|\brate[ _-]?limit(?:ed|s)?\b", re.I)),
    ("provider:auth", re.compile(r"unauthori[sz]ed|forbidden|invalid api key|no api key|authentication failed", re.I)),
    ("provider:overloaded", re.compile(r"overloaded|service unavailable|bad gateway|gateway timeout", re.I)),
    ("provider:unreachable", re.compile(r"econnrefused|enotfound|etimedout|econnreset|eai_again|fetch failed|"
                                        r"connection (?:error|refused)|network error|getaddrinfo|socket hang up",
                                        re.I)),
)
RETRY_AFTER = re.compile(r"retry[-_ ]after[^\w-]{0,3}(-?\d{1,6})\b", re.I)
RETRY_AFTER_DATE = re.compile(r"retry[-_ ]after[^\w-]{0,3}([a-z]{3},\s*\d{1,2}\s+[a-z]{3}\s+\d{4}\s+\d{1,2}:\d{2}:\d{2}\s*GMT)",
                              re.I)
RATELIMIT_RESET = re.compile(r"x-ratelimit-reset[^\w-]{0,3}(-?\d{10,13})\b", re.I)


def _status_code(status: int) -> str:
    if status == 429:
        return "limit:rate"
    if status == 402:
        return "limit:quota"
    if status in (401, 403):
        return "provider:auth"
    if 500 <= status <= 599:
        return "provider:overloaded"
    return ""


def refusal(text: str) -> str:
    """The refusal code of an error text: from its first status code, else its first refusal words, else ""."""
    text = text or ""
    status = REFUSAL_STATUS.search(text)
    if status:
        return _status_code(int(status.group(1)))
    for code, words in REFUSAL_WORDS:
        if words.search(text):
            return code
    return ""


def reset_until(text: str, now: float | None = None) -> str | None:
    """The provider's reset time named in an error text as ISO-8601 UTC, or None. Read, in this order,
    from Retry-After seconds (from `now`), Retry-After as an HTTP date, and X-RateLimit-Reset epoch
    time: a value of 10^11 or more is epoch milliseconds, else epoch seconds (10^11 seconds is past
    the year 5000). A negative, malformed or unrepresentable value gives None; it never raises."""
    text = text or ""
    after = RETRY_AFTER.search(text)
    if after:
        seconds = int(after.group(1))
        if seconds < 0:
            return None
        at: float = (time.time() if now is None else now) + seconds
    else:
        dated = RETRY_AFTER_DATE.search(text)
        if dated:
            try:
                when = email.utils.parsedate_to_datetime(dated.group(1))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=dt.timezone.utc)
                return when.astimezone(dt.timezone.utc).isoformat()
            except (TypeError, ValueError, IndexError, OverflowError):
                pass  # a malformed date: as if absent
        reset = RATELIMIT_RESET.search(text)
        if not reset:
            return None
        value = int(reset.group(1))
        if value < 0:
            return None
        at = value / 1000 if value >= 10**11 else value
    try:
        return dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat()
    except (OverflowError, ValueError, OSError):
        return None


def _tool_name(name: str) -> str:
    return PI_TOOL_NAMES.get(name, name)


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


class Translator:
    """pi `--mode json` events in, Claude Code stream-json events out (one translator per run)."""

    def __init__(self, model: str = "") -> None:
        self.model = model
        self.session_id = ""
        self.turns = 0
        self.final_text = ""
        self.error = ""
        self.aborted = False
        self.ended = False
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0}
        self.started = time.monotonic()

    def feed(self, event: dict[str, Any]) -> Iterator[dict[str, Any]]:
        kind = event.get("type")
        if kind == "session":
            self.session_id = str(event.get("id") or "")
            yield {"type": "system", "subtype": "init", "session_id": self.session_id, "model": self.model,
                   "cwd": str(event.get("cwd") or ""), "tools": list(PI_TOOL_NAMES.values()),
                   "permissionMode": "acceptEdits", "agent": "pi"}
        elif kind == "turn_start":
            self.turns += 1
        elif kind == "message_end":
            message = event.get("message") or {}
            role = message.get("role")
            if role == "assistant":
                yield from self._assistant(message)
            elif role == "toolResult":
                yield {"type": "user", "session_id": self.session_id,
                       "message": {"role": "user", "content": [{
                           "type": "tool_result", "tool_use_id": str(message.get("toolCallId") or ""),
                           "content": _text_of(message.get("content")), "is_error": bool(message.get("isError"))}]}}
        elif kind == "agent_settled":
            self.aborted = bool(event.get("aborted"))
        elif kind == "agent_end":
            self.ended = True

    def _assistant(self, message: dict[str, Any]) -> Iterator[dict[str, Any]]:
        content: list[dict[str, Any]] = []
        text = ""
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and str(block.get("text") or "").strip():
                text += str(block["text"])
                content.append({"type": "text", "text": str(block["text"])})
            elif block.get("type") == "toolCall":
                content.append({"type": "tool_use", "id": str(block.get("id") or ""),
                                "name": _tool_name(str(block.get("name") or "")),
                                "input": block.get("arguments") or {}})
        usage = message.get("usage") or {}
        for ours, theirs in (("input_tokens", "input"), ("output_tokens", "output"),
                             ("cache_read_input_tokens", "cacheRead"), ("cache_creation_input_tokens", "cacheWrite")):
            if isinstance(usage.get(theirs), (int, float)):
                self.usage[ours] += int(usage[theirs])
        if message.get("errorMessage"):
            self.error = str(message["errorMessage"])
        if text.strip():
            self.final_text = text   # the last assistant text is the answer
        if content:
            yield {"type": "assistant", "session_id": self.session_id,
                   "message": {"role": "assistant", "model": self.model or str(message.get("model") or ""),
                               "content": content, "usage": dict(self.usage)}}

    def result(self, exit_code: int, stderr_tail: str = "") -> dict[str, Any]:
        ok = exit_code == 0 and not self.aborted and not self.error and bool(self.final_text.strip())
        reason = self.error or (stderr_tail.strip()[-500:] if exit_code else "") or (
            "pi ended without an answer" if not self.final_text.strip() else "")
        out = {"type": "result", "subtype": "success" if ok else "error_during_execution", "is_error": not ok,
               "result": self.final_text if ok else (reason or self.final_text), "num_turns": self.turns,
               "duration_ms": int((time.monotonic() - self.started) * 1000), "usage": dict(self.usage),
               "total_cost_usd": 0.0, "session_id": "", "agent": "pi"}   # never resumed: a retry reruns
        if not ok:
            text = self.error or (stderr_tail if exit_code != 0 and not self.final_text.strip() else "")
            code = refusal(text)
            if code:
                out["refusal"] = {"reason": code, "until": reset_until(text) if code.startswith("limit:") else None}
        return out


def translate_lines(lines: Iterable[str], model: str = "") -> Iterator[dict[str, Any]]:
    """Translate a finished pi transcript (for tests and replays); ends with the result event."""
    t = Translator(model)
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield from t.feed(event)
    yield t.result(0)


def server_wait() -> float:
    """How long a local model server may take to come up (AL_PI_SERVER_WAIT, default 180 seconds)."""
    return float(os.environ.get("AL_PI_SERVER_WAIT", "180"))


def ensure_local_server(model: str, say=lambda s: None) -> bool:
    """Start the local llama.cpp server of a `qwen4-local/...` or `inkling2-local/...` model when it is not
    answering. True when the model has no local server or its server is healthy; False when the wait
    (server_wait) ends without it answering."""
    provider = model.split("/", 1)[0] if "/" in model else ""
    if provider not in LOCAL_SERVERS:
        return True
    url, unit = LOCAL_SERVERS[provider]

    def healthy() -> bool:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                return response.status == 200
        except Exception:
            return False

    if healthy():
        return True
    say(f"pi: starting the local model server ({unit})")
    subprocess.run(["systemctl", "--user", "start", unit], check=False, capture_output=True)
    deadline = time.monotonic() + server_wait()
    while time.monotonic() < deadline:
        if healthy():
            return True
        time.sleep(2)
    return False


def local_ports(models_file: Path | None = None) -> list[int]:
    """The ports of pi providers whose baseUrl is this machine's loopback (e.g. a llama.cpp server on
    127.0.0.1:8080): an agent container forwards them to the host so pi inside it reaches the model."""
    path = models_file or Path.home() / ".pi" / "agent" / "models.json"
    try:
        providers = (json.loads(path.read_text(encoding="utf-8")) or {}).get("providers") or {}
    except (OSError, ValueError):
        return []
    ports: list[int] = []
    for provider in providers.values():
        url = urllib.parse.urlsplit(str((provider or {}).get("baseUrl") or ""))
        if url.hostname in ("127.0.0.1", "localhost") and url.port and url.port not in ports:
            ports.append(url.port)
    return ports


def pi_argv(args: argparse.Namespace, program: str | list[str]) -> list[str]:
    prefix = list(program) if isinstance(program, list) else [program]
    argv = [*prefix, "--mode", "json", "-p", "--no-session"]
    if args.model:
        argv += ["--model", args.model]
    if args.thinking:
        argv += ["--thinking", args.thinking]
    if args.tools:
        argv += ["--tools", args.tools]
    if args.isolated:
        # no AGENTS.md / CLAUDE.md, extensions, skills or prompt templates of the account
        argv += ["--no-context-files", "--no-extensions", "--no-skills", "--no-prompt-templates"]
    return argv + list(args.extra)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pi_stream", description=__doc__.split("\n\n")[0])
    parser.add_argument("--cwd", default="")
    parser.add_argument("--model", default=os.environ.get("AL_PI_MODEL", ""))
    parser.add_argument("--thinking", default=os.environ.get("AL_PI_THINKING", "low"))
    parser.add_argument("--prompt-file", default="")
    parser.add_argument("--tools", default="")
    parser.add_argument("--isolated", action="store_true")
    parser.add_argument("--pi", default=os.environ.get("AL_PI_PROGRAM", "pi"))
    parser.add_argument("--pi-argv", default="", help="a JSON list that runs pi (e.g. podman exec … pi) instead of --pi")
    parser.add_argument("extra", nargs="*")
    args = parser.parse_args(argv)
    wrapped = json.loads(args.pi_argv) if args.pi_argv else None
    program = wrapped or (shutil.which(args.pi) or args.pi)
    if wrapped is None and not shutil.which(program):
        print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                          "result": f"the pi CLI ({args.pi}) is not installed or not on PATH", "num_turns": 0}),
              flush=True)
        return 1
    prompt = Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else sys.stdin.read()
    if not prompt.strip():
        print("pi_stream: empty prompt", file=sys.stderr)
        return 2
    if not ensure_local_server(args.model, lambda s: print(s, file=sys.stderr, flush=True)):
        unit = LOCAL_SERVERS[args.model.split("/", 1)[0]][1]
        print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                          "result": f"the local model server ({unit}) did not come up within {server_wait():g}s",
                          "num_turns": 0, "usage": {"input_tokens": 0, "output_tokens": 0,
                                                    "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
                          "total_cost_usd": 0.0, "session_id": "", "agent": "pi",
                          "refusal": {"reason": "provider:local-server", "until": None}}), flush=True)
        return 1
    cwd = args.cwd or os.getcwd()
    # the prompt is the last argument (pi has no prompt file flag); `--` ends option parsing so a
    # template's `---` front matter or a leading dash is never read as an option
    proc = subprocess.Popen([*pi_argv(args, program), "--", prompt], cwd=cwd if wrapped is None else None, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    t = Translator(args.model)
    assert proc.stdout is not None and proc.stderr is not None
    for line in proc.stdout:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            for out in t.feed(event):
                print(json.dumps(out), flush=True)
    stderr = proc.stderr.read()
    code = proc.wait()
    result = t.result(code, stderr)
    print(json.dumps(result), flush=True)
    return 0 if not result["is_error"] else 1


if __name__ == "__main__":
    sys.exit(main())

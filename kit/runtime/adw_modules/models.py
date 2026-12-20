"""Model tiers: which model each agent call runs on, and why.

An agent declares named tiers in the IR (`models: [{tier, model, effort}]`; `base` and `heavy`
always exist for claude-code, codex and custom agents). Every agent call asks for a tier; this
module turns that into a model id, applying the run's overrides:

  1. `--model-set TIER` / AL_MODEL_SET           every agent call of the run uses TIER      (override)
  2. the request's tier (task tag, issue keyword)  run steps without their own #:model-set  (request)
  3. the run step's #:model-set                                                               (step)
  4. the command's / hop's #:model-set (base for commands, heavy for hops when not written)   (command)

and then, which model a tier means (first match wins):

  --model TIER=MODEL_ID > AL_MODELS > local setting (agents/settings/models.json, read when a run
  starts) > the layer definition > built-in default

The first two are this run's overrides (model_from "override"), the local setting is a per-layer,
never committed file written by `al models LAYER --set TIER=ID` or the dashboard (model_from
"local"); the last two are what the compiled IR says (model_from "agent"). Flags win over
environment variables. A run records the source of each tier's model in state.json (`models`).

Which agent runs a claude-code agent's calls: `--agent` > `AL_AGENT` > local setting
(`agents/settings/agent.json`, read when a run starts) > the layer's declaration (claude-code).
`grok` sends every call of a claude-code agent to the grok agent (`grok_agent`: the layer's declared
`grok` agent, else a built-in agent that runs the `grok` CLI), on the grok model of the tier asked for
(`grok_choice`). `pi` sends them to the pi agent (`pi_agent`: the layer's declared `pi` agent, else a
built-in agent that runs the `pi` CLI on PI_TIERS, a local Qwen4 by default), on `pi_choice`'s model.
`route` decides, per call, the agent, its kind, the tier and the model; `after_limit`
is the later hop of the same resolver: what a call refused at a usage limit is retried on, or nothing.

A tier's model may be a chain: an ordered list of two or more pi model ids (`heavy=a/x,b/y,c/z` in
--model, AL_MODELS and `al models --set`; a JSON list in the local setting). The run's `models[tier]`
is the chain's head, and `chains[tier]` the whole list (only for chained tiers). A chain applies to pi
calls only (check_overrides refuses it on a workflow whose agent does not run on pi): the head is the
route, a model with a remembered limit is skipped, and a call pi or its provider refuses (pi_stream's
`refusal`) is retried once on the next model (`next_in_chain`), never looping back. It sits beside the
unchanged Claude fallback (FALLBACK_MODELS / LIMIT_FALLBACK_AGENTS). AL_PI_MODEL turns chains off.

A layer compiled before tiers existed has `modelBase` / `modelHeavy` on its agents; those are read
as the tiers base and heavy. The mock agent (and an agent with no model information) accepts every
tier and has no model id.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .errors import LayerError

TIER_RX = re.compile(r"^[a-z][a-z0-9-]*$")
ENV_TIER = "AL_MODEL_SET"
ENV_MODELS = "AL_MODELS"
ENV_MAX_COST = "AL_MAX_COST"
TIER_FROM = ("override", "request", "step", "command")
SETTINGS_FILE = Path("agents") / "settings" / "models.json"   # the layer's local model setting, never committed
KNOWN_MODELS = ("claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5", "claude-haiku-5-5", "gpt-5.4",
                "gpt-5.4-mini", "gpt-6-astra")
# mirrors the defaults of racket/al/private/vocab.rkt; tests/tools/test_generated_references.py holds them equal
BUILTIN_TIERS = {"claude-code": {"base": "claude-opus-5-5", "heavy": "claude-opus-5-5"},
                 "codex": {"base": "gpt-5.4-mini", "heavy": "gpt-5.4"}}
ENV_AGENT = "AL_AGENT"
AGENT_CHOICES = ("claude-code", "grok", "pi")
AGENT_FILE = Path("agents") / "settings" / "agent.json"   # the layer's local agent setting, never committed
AGENT_SOURCES = ("--agent", ENV_AGENT, "local setting")
GROK_AGENT = "grok"
# the one grok model table: the built-in tiers of the grok agent, for the switch and the limit fallback
GROK_TIERS = {"base": "grok-4.7-build-fast", "heavy": "grok-4.7"}
PI_AGENT = "pi"
# the pi agent (the `pi` coding agent CLI): a "provider/model" id of pi's own model registry; the defaults run
# a local Qwen4 on llama.cpp (provider `qwen4-local`). AL_PI_MODEL overrides every tier of a run.
PI_TIERS = {"base": "qwen4-local/qwen4-35b-a3b", "heavy": "qwen4-local/qwen4-35b-a3b"}
PI_ENV_MODEL = "AL_PI_MODEL"
MODEL_ID_RX = re.compile(r"^[^\s\x00-\x1f\x7f]{1,200}$")   # non-empty, no whitespace, no control characters
# The model an agent call is retried on, once, when the CLI refuses the call at a usage or rate limit
# of the model it was routed to (see agents.run_prompt). A fallback is never below Opus 5.5: the
# Opus 5.5 floor holds for every route and for FALLBACK_MODELS. The only exception is
# LIMIT_FALLBACK_AGENTS, reached only after an Opus 5.5 call was refused at a limit (the project
# owner's decision).
# A pi call has its own fallback instead: the tier's model chain (`chains`, see chain_of / next_in_chain),
# which this table and LIMIT_FALLBACK_AGENTS do not touch.
FALLBACK_MODELS = {"claude-fable-5-2": "claude-opus-5-5"}
# A call routed to a key model that is refused at a limit is retried once on the layer's declared
# agent with that id, on that agent's strongest tier (strongest_tier); never selected by normal routing.
LIMIT_FALLBACK_AGENTS = {"claude-opus-5-5": GROK_AGENT}
UNPRICED_FALLBACK_REFUSED = ("no grok fallback after the Opus limit: grok reports no cost, and this run has a cost "
                             "limit (#:run-usd / #:step-usd / #:day-usd / --max-cost)")
GROK_FALLBACK_NOTE = "grok (opus usage limit)"   # the step record's ranOnFallback for the Grok hop
MODEL_FROM_FALLBACK = "fallback"
SOURCES = ("--model", "AL_MODELS", "local setting", "layer", "built-in default")


def agent_tiers(agent: Mapping[str, Any]) -> dict[str, dict[str, str]] | None:
    """tier -> {"model", "effort"}; None when the agent takes any tier (mock, or no model information)."""
    models = agent.get("models")
    if isinstance(models, list):
        return {str(m.get("tier")): {"model": str(m.get("model") or ""), "effort": str(m.get("effort") or "default")}
                for m in models if isinstance(m, Mapping) and m.get("tier")}
    if "modelBase" in agent or "modelHeavy" in agent:  # IR compiled before named tiers
        return {"base": {"model": str(agent.get("modelBase") or ""), "effort": "default"},
                "heavy": {"model": str(agent.get("modelHeavy") or ""), "effort": "default"}}
    return None


def strongest_tier(agent: Mapping[str, Any]) -> str:
    """"heavy" when the agent has a non-empty heavy model, else "base" when it has a non-empty base
    model, else "" (no tier to run a limit fallback on)."""
    tiers = agent_tiers(agent) or {}
    for tier in ("heavy", "base"):
        if (tiers.get(tier) or {}).get("model"):
            return tier
    return ""


def declared_tiers(layer: Any) -> list[str]:
    """Every tier any agent of the layer declares, in declaration order (base and heavy at least)."""
    seen: list[str] = []
    for agent in layer.ir.get("agents") or []:
        for tier in (agent_tiers(agent) or {"base": {}, "heavy": {}}):
            if tier not in seen:
                seen.append(tier)
    return seen or ["base", "heavy"]


def parse_models(text: str, where: str) -> dict[str, str | list[str]]:
    """"heavy=claude-x,base=claude-y" -> {"heavy": "claude-x", "base": "claude-y"}. An item without `=`
    continues the previous tier's chain: "heavy=a/x,b/y,base=c" -> {"heavy": ["a/x", "b/y"], "base": "c"}."""
    chains: dict[str, list[str]] = {}
    last = ""
    for item in (part.strip() for part in text.split(",")):
        if not item:
            continue
        tier, sep, model = item.partition("=")
        if not sep:
            if not last:
                raise ValueError(f"{where}: expected TIER=MODEL_ID (e.g. heavy=claude-fable-5-2), got {item!r}")
            chains[last].append(item)
            continue
        tier, model = tier.strip(), model.strip()
        if not TIER_RX.match(tier) or not model:
            raise ValueError(f"{where}: expected TIER=MODEL_ID (e.g. heavy=claude-fable-5-2), got {item!r}")
        chains[tier], last = [model], tier
    out: dict[str, str | list[str]] = {}
    for tier, chain in chains.items():
        if len(chain) == 1:
            out[tier] = chain[0]
            continue
        for i, model in enumerate(chain):
            try:
                check_model_id(model)
            except ValueError as exc:
                raise ValueError(f"{where}: {exc}") from None
            if model in chain[:i]:
                raise ValueError(f"{where}: model {model!r} appears twice in the chain of tier {tier}")
        out[tier] = chain
    return out


def check_model_id(model: str) -> str | None:
    """Raises ValueError for an id that cannot be a model id; returns a note for one al does not know."""
    if not isinstance(model, str) or not MODEL_ID_RX.fullmatch(model):
        raise ValueError(f"model id must be a non-empty string without whitespace, got {model!r}")
    if model not in KNOWN_MODELS:
        return f"{model} is not a known model id (known: {', '.join(KNOWN_MODELS)}); it is passed to the agent as is"
    return None


def check_chain(chain: Any) -> str | None:
    """A model chain: a list of two or more distinct model ids. Raises ValueError otherwise; returns
    the notes of check_model_id for the ids al does not know, or None."""
    if not isinstance(chain, list) or len(chain) < 2:
        raise ValueError(f"a model chain needs at least two model ids, got {chain!r}")
    notes = []
    for i, model in enumerate(chain):
        if not isinstance(model, str):
            raise ValueError(f"model id must be a non-empty string without whitespace, got {model!r}")
        note = check_model_id(model)
        if model in chain[:i]:
            raise ValueError(f"model {model!r} appears twice in the chain")
        if note:
            notes.append(note)
    return "; ".join(notes) or None


def check_setting(tier: str, model: str | list[str], known_tiers: list[str]) -> str | None:
    """A local setting TIER=MODEL (or TIER=[MODEL, …], a chain): the tier must be declared by an agent
    of the layer."""
    if not isinstance(tier, str) or not TIER_RX.fullmatch(tier) or tier not in known_tiers:
        raise ValueError(f"no agent of this layer has a tier `{tier}`; declared: {', '.join(known_tiers)}")
    if isinstance(model, list):
        return check_chain(model)
    return check_model_id(model)


def render_settings(mapping: Mapping[str, str | list[str]]) -> str:
    """The one format of agents/settings/models.json (the dashboard writes it byte for byte alike). A
    tier's value is a model id, or a list of them (a chain of pi models); a file without a list is
    byte for byte what it was before chains."""
    return json.dumps({"version": 1, "models": dict(sorted(mapping.items()))}, indent=2, sort_keys=True) + "\n"


def read_settings(layer_dir: Path) -> dict[str, str | list[str]]:
    """The layer's local setting, {tier: model id or [model id, …]}; {} when there is none."""
    path = Path(layer_dir) / SETTINGS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise LayerError(f"{path}: cannot read it ({exc.strerror}); fix or remove it (al models LAYER --reset)") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LayerError(f"{path}: not JSON ({exc.msg}); fix or remove it (al models LAYER --reset)") from exc
    mapping = data.get("models") if isinstance(data, dict) else None
    if not isinstance(mapping, dict) or not all(
            isinstance(k, str) and (isinstance(v, str) or (isinstance(v, list) and all(isinstance(m, str) for m in v)))
            for k, v in mapping.items()):
        raise LayerError(f'{path}: expected {{"version": 1, "models": {{TIER: MODEL_ID or [MODEL_ID, …]}}}}; '
                         "fix or remove it (al models LAYER --reset)")
    for tier, model in mapping.items():
        try:
            if not TIER_RX.fullmatch(tier):
                raise ValueError(f"{tier!r} is not a tier name")
            if isinstance(model, list):
                check_chain(model)
            else:
                check_model_id(model)
        except ValueError as exc:
            raise LayerError(f"{path}: {exc}; fix or remove it (al models LAYER --reset)") from exc
    return dict(mapping)


def write_settings(layer_dir: Path, mapping: Mapping[str, str | list[str]]) -> Path:
    """Write the local setting atomically ({tier: model id or [model id, …]}); an empty mapping removes
    the file."""
    path = Path(layer_dir) / SETTINGS_FILE
    if not mapping:
        path.unlink(missing_ok=True)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False,
                                         prefix=".models.", suffix=".tmp")
    try:
        with handle:
            handle.write(render_settings(mapping))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
    return path


def render_agent(agent: str) -> str:
    """The one format of agents/settings/agent.json (the dashboard writes it byte for byte alike)."""
    return json.dumps({"agent": agent, "version": 1}, indent=2, sort_keys=True) + "\n"


def read_agent(layer_dir: Path) -> str:
    """The layer's local agent setting; "claude-code" when there is none."""
    path = Path(layer_dir) / AGENT_FILE
    fix = "fix or remove it (the dashboard's Models panel)"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "claude-code"
    except OSError as exc:
        raise LayerError(f"{path}: cannot read it ({exc.strerror}); {fix}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LayerError(f"{path}: not JSON ({exc.msg}); {fix}") from exc
    agent = data.get("agent") if isinstance(data, dict) else None
    if agent not in AGENT_CHOICES:
        raise LayerError(f'{path}: expected {{"agent": one of {", ".join(AGENT_CHOICES)}, "version": 1}}; {fix}')
    return str(agent)


def write_agent(layer_dir: Path, agent: str) -> Path:
    """Write the local agent setting atomically; claude-code (the default) removes the file."""
    if agent not in AGENT_CHOICES:
        raise LayerError(f"agent must be one of {', '.join(AGENT_CHOICES)}, got {agent!r}")
    path = Path(layer_dir) / AGENT_FILE
    if agent == "claude-code":
        path.unlink(missing_ok=True)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False,
                                         prefix=".agent.", suffix=".tmp")
    try:
        with handle:
            handle.write(render_agent(agent))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
    return path


def is_grok_model(model: Any) -> bool:
    """True for a grok model id (`grok-…`)."""
    return isinstance(model, str) and model.startswith("grok-")


def local_settings(layer: Any) -> tuple[dict[str, str | list[str]], list[str]]:
    """The local setting's entries for tiers the layer declares, and notes about the ignored others."""
    known = declared_tiers(layer)
    settings, notes = {}, []
    for tier, model in read_settings(layer.layer_dir).items():
        if tier in known:
            settings[tier] = model
        else:
            notes.append(f"local setting for tier `{tier}` ignored: no agent declares it")
    return settings, notes


def parse_cost(text: str, where: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{where}: expected an amount in US dollars, e.g. 5 or 2.50, got {text!r}") from None
    if not value > 0 or value != value or value == float("inf"):
        raise ValueError(f"{where}: must be greater than 0, got {text!r}")
    return value


def put(over: dict[str, Any], tier: str, value: str | list[str], source: str) -> None:
    """Set tier's model in the overrides `over`: a list of two or more ids is a chain (its head in
    `models`, the whole list in `chains`); anything else is one id and drops an earlier chain."""
    over.setdefault("models", {})
    over.setdefault("models_from", {})
    if isinstance(value, list) and len(value) >= 2:
        over["models"][tier] = str(value[0])
        over.setdefault("chains", {})[tier] = [str(m) for m in value]
    else:
        over["models"][tier] = str(value[0] if isinstance(value, list) else value)
        (over.get("chains") or {}).pop(tier, None)
    over["models_from"][tier] = source


def overrides(model_set: str | None, models: list[str] | None, max_cost: str | None,
              environ: Mapping[str, str] | None = None, settings: Mapping[str, str | list[str]] | None = None,
              agent: str | None = None, agent_setting: str = "") -> dict[str, Any]:
    """The run's overrides from command-line flags and environment variables (flags win), on top of
    the layer's local setting (`settings`, see local_settings). `models` is the tier remap and
    `models_from` names the source of each of its entries; `chains` holds the model chain of each
    chained tier (absent when there is none). `agent` (--agent) > AL_AGENT >
    `agent_setting` (read_agent) chooses the agent CLI of claude-code agents; without one the
    result has no `agent` key. Raises ValueError with a message for the person who typed it."""
    environ = os.environ if environ is None else environ
    result: dict[str, Any] = {"tier": "", "models": {}, "models_from": {}, "max_cost": None, "from": {}}
    tier = (model_set or "").strip()
    if tier:
        result["from"]["tier"] = "--model-set"
    elif environ.get(ENV_TIER, "").strip():
        tier = environ[ENV_TIER].strip()
        result["from"]["tier"] = ENV_TIER
    if tier and not TIER_RX.match(tier):
        raise ValueError(f"{result['from']['tier']}: {tier!r} is not a tier name (lowercase letters, digits, dashes)")
    result["tier"] = tier
    for k, v in (settings or {}).items():
        put(result, str(k), v, "local setting")
    environment_models = parse_models(environ.get(ENV_MODELS, ""), ENV_MODELS)
    if environment_models:
        result["from"]["models"] = ENV_MODELS
        for k, v in environment_models.items():
            put(result, k, v, ENV_MODELS)
    flagged: dict[str, str | list[str]] = {}
    for item in models or []:
        flagged.update(parse_models(item, "--model"))
    if flagged:
        given = {**environment_models, **flagged}
        result["from"]["models"] = "--model" if len(flagged) == len(given) else f"--model and {ENV_MODELS}"
        for k, v in flagged.items():
            put(result, k, v, "--model")
    if not result.get("chains"):
        result.pop("chains", None)
    if max_cost:
        result["max_cost"], result["from"]["max_cost"] = parse_cost(max_cost, "--max-cost"), "--max-cost"
    elif environ.get(ENV_MAX_COST, "").strip():
        result["max_cost"] = parse_cost(environ[ENV_MAX_COST].strip(), ENV_MAX_COST)
        result["from"]["max_cost"] = ENV_MAX_COST
    for given, source in ((agent, "--agent"), (environ.get(ENV_AGENT), ENV_AGENT),
                          (agent_setting if agent_setting != "claude-code" else "", "local setting")):
        given = (given or "").strip()
        if given:
            if given not in AGENT_CHOICES:
                raise ValueError(f"{source}: expected one of {', '.join(AGENT_CHOICES)}, got {given!r}")
            result["agent"], result["from"]["agent"] = given, source
            break
    return result


def check_overrides(layer: Any, adw: Mapping[str, Any], over: Mapping[str, Any]) -> None:
    """A forced tier must exist on every agent the workflow uses; a remapped tier on at least one; a
    model chain only on pi model ids and only when every agent of the workflow with that tier runs on pi; the
    grok switch is refused under any cost limit, since grok reports no cost to count against it; a per-run
    switch (--agent / AL_AGENT) to grok or pi is refused when the workflow's agent runs inside its podman
    environment and the sandbox image's recipe (env/Containerfile) does not install that CLI."""
    tier = str(over.get("tier") or "")
    if tier:
        for agent_id in agents_used(layer, adw):
            tiers = agent_tiers(layer.option("agents", agent_id))
            if tiers is not None and tier not in tiers:
                raise LayerError(f"{over.get('from', {}).get('tier', '--model-set')} {tier}: agent `{agent_id}` "
                                 f"(used by ADW `{adw.get('name')}`) has no tier `{tier}`; it declares: "
                                 f"{', '.join(tiers) or '(none)'}")
    known = declared_tiers(layer)
    for name in (over.get("models") or {}):
        if name not in known:
            raise LayerError(f"{over.get('from', {}).get('models', '--model')}: no agent of this layer has a tier "
                             f"`{name}`; declared: {', '.join(known)}")
    for name, chain in (over.get("chains") or {}).items():
        source = (over.get("models_from") or {}).get(name) or "--model"
        given = f"{source} {name}={','.join(chain)}"
        for model in chain:
            if not is_pi_model(model):
                raise LayerError(f"{given}: `{model}` is not a pi provider/model id; a model chain is for the pi agent")
        for agent_id in agents_used(layer, adw):
            agent = layer.option("agents", agent_id)
            kind = str(agent.get("kind") or "")
            if kind == "mock" or not has_tier(agent, name):
                continue
            effective = PI_AGENT if kind == "claude-code" and over.get("agent") == PI_AGENT else kind
            if effective != "pi":
                raise LayerError(f"{given}: a model chain falls back only on the pi agent, and agent `{agent_id}` "
                                 f"(used by ADW `{adw.get('name')}`) runs on {effective}; give tier `{name}` a "
                                 "single model id, or run on pi (--agent pi, AL_AGENT=pi or the dashboard's Models "
                                 "panel)")
    if over.get("agent") == GROK_AGENT:
        from . import budget   # here, not at the top: budget → usage → models
        if budget.any_limit(budget.limits(layer, over)):
            source = (over.get("from") or {}).get("agent") or "--agent"
            raise LayerError(f"{source} grok: the grok CLI reports no cost, so a run with a cost limit "
                             "(#:run-usd / #:step-usd / #:day-usd / --max-cost) cannot run on grok: remove the "
                             "limit for this run or choose --agent claude-code")
    chosen = str(over.get("agent") or "")
    source = (over.get("from") or {}).get("agent")
    if chosen in (GROK_AGENT, PI_AGENT) and source in ("--agent", ENV_AGENT):
        from . import sandbox   # here, not at the top: envs → models
        binary = sandbox.missing_switch_cli(layer, dict(adw), chosen)
        if binary:
            option_id = (sandbox._stack_podman(layer, dict(adw)) or {}).get("id")
            if chosen == GROK_AGENT:
                how = ("declare a grok agent in agentic.rkt ((agent … #:id grok …)) or set the layer's agent switch "
                       "to grok (agents/settings/agent.json, the dashboard's Models panel), then run `al gen`; "
                       "or install it with a #:setup line")
            else:
                how = "run `al gen` (a toolchain image gets no switch CLIs: install it with a #:setup line)"
            raise LayerError(f"{source} {chosen}: this workflow's agent runs inside its podman environment "
                             f"`{option_id}` (#:agent-inside #t) and the sandbox image (env/Containerfile) "
                             f"installs no {binary} CLI; " + how)


def agents_used(layer: Any, adw: Mapping[str, Any]) -> list[str]:
    """The ADW's agent, every run step's own agent and the review option's agent."""
    used = [str(adw.get("agent") or "")]
    for step in adw.get("steps") or []:
        if step.get("kind") == "run" and step.get("agent"):
            used.append(str(step["agent"]))
    review = layer.option("reviews", adw["review"]) if adw.get("review") else {}
    if review.get("kind") in ("agent", "auto") and review.get("agent"):
        used.append(str(review["agent"]))
    return [a for i, a in enumerate(used) if a and a not in used[:i]]


@dataclass
class Choice:
    """What an agent call runs on and why."""
    tier: str
    tier_from: str      # override | request | step | command
    model: str
    model_from: str     # agent | local | override | fallback
    effort: str         # default | low | medium | high | xhigh | max

    def as_record(self) -> dict[str, str]:
        return {"tier": self.tier, "tier_from": self.tier_from, "model": self.model,
                "model_from": self.model_from, "effort": self.effort}

    def why(self) -> str:
        text = f"tier {self.tier} ({self.tier_from})"
        if self.model_from == "override":
            return text + " with its model overridden for this run"
        if self.model_from == "local":
            return text + " with its model from the layer's local setting"
        if self.model_from == MODEL_FROM_FALLBACK:
            return text + " on the fallback model after a usage limit"
        return text


def choose(agent: Mapping[str, Any], tier: str, tier_from: str, over: Mapping[str, Any] | None) -> Choice:
    """Apply the run's overrides to the tier a call asks for and find its model on `agent`."""
    over = over or {}
    if over.get("tier"):
        tier, tier_from = str(over["tier"]), "override"
    tiers = agent_tiers(agent)
    if tiers is not None and tier not in tiers:
        raise LayerError(f"agent `{agent.get('id')}` has no model tier `{tier}` (asked for by {tier_from}); "
                         f"it declares: {', '.join(tiers) or '(none)'}")
    spec = (tiers or {}).get(tier, {"model": "", "effort": "default"})
    model, model_from = spec["model"], "agent"
    remap = over.get("models") or {}
    if tier in remap:
        local = (over.get("models_from") or {}).get(tier) == "local setting"   # a state from before has none
        model, model_from = str(remap[tier]), "local" if local else "override"
    return Choice(tier, tier_from, model, model_from, spec.get("effort") or "default")


def resolve_tiers(layer: Any, agent_id: str, over: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """{tier: {"model", "source"}} for every tier of `agent_id` ({} for the mock or an agent without
    model information). The IR does not say whether a model was written or defaulted: a model equal
    to the built-in default of the agent's kind is reported as `built-in default`."""
    try:
        agent = layer.option("agents", agent_id)
    except LayerError:
        return {}
    remap, sources = over.get("models") or {}, over.get("models_from") or {}
    out: dict[str, dict[str, Any]] = {}
    switched = over.get("agent") if str(agent.get("kind") or "") == "claude-code" else None
    if switched in (GROK_AGENT, PI_AGENT):
        # the run's agent switch sends this agent's calls to grok or pi: record the models they use
        source = f"agent switch ({switched}, {(over.get('from') or {}).get('agent') or 'local setting'})"
        target = grok_agent(layer, agent) if switched == GROK_AGENT else pi_agent(layer, agent)
        for tier in (agent_tiers(agent) or {}):
            pick = (grok_choice(target, tier, "request", over) if switched == GROK_AGENT
                    else pi_choice(target, tier, "request", over))
            out[tier] = _with_chain({"model": pick.model, "source": source}, over, tier)
        return out
    for tier, spec in (agent_tiers(agent) or {}).items():
        if tier in remap:
            out[tier] = _with_chain({"model": str(remap[tier]), "source": str(sources.get(tier) or "--model")},
                                    over, tier)
        else:
            default = BUILTIN_TIERS.get(str(agent.get("kind") or ""), {}).get(tier)
            out[tier] = {"model": spec["model"], "source": "built-in default" if spec["model"] == default else "layer"}
    return out


def _with_chain(row: dict[str, Any], over: Mapping[str, Any], tier: str) -> dict[str, Any]:
    """A resolve_tiers row, with `chain` when the row's model is the head of the tier's model chain."""
    chain = chain_of(over, tier)
    if chain and row["model"] == chain[0]:
        row["chain"] = list(chain)
    return row


def chain_of(over: Mapping[str, Any] | None, tier: str) -> list[str]:
    """The model chain of `tier` in the overrides, or []; [] too when AL_PI_MODEL overrides every tier."""
    if os.environ.get(PI_ENV_MODEL):
        return []
    return list(((over or {}).get("chains") or {}).get(tier) or [])


def render_models(over: Mapping[str, Any]) -> str:
    """The remap as TIER=ID text, a chain as TIER=ID,ID,…; parse_models reads it back."""
    chains = over.get("chains") or {}
    return ",".join(f"{tier}={','.join(chains[tier]) if tier in chains else model}"
                    for tier, model in (over.get("models") or {}).items())


def has_tier(agent: Mapping[str, Any], tier: str) -> bool:
    tiers = agent_tiers(agent)
    return tiers is None or tier in tiers


def environment(over: Mapping[str, Any]) -> dict[str, str]:
    """The overrides as environment variables, for runs this run starts (fan-out candidates). The
    whole remap, local setting included, goes into AL_MODELS: a candidate keeps its parent's models
    even when the local setting changes meanwhile (its recorded source is then AL_MODELS)."""
    env: dict[str, str] = {}
    if over.get("tier"):
        env[ENV_TIER] = str(over["tier"])
    if over.get("models"):
        env[ENV_MODELS] = render_models(over)
    if over.get("max_cost"):
        env[ENV_MAX_COST] = str(over["max_cost"])
    if over.get("agent"):
        env[ENV_AGENT] = str(over["agent"])
    return env


# ---------------------------------------------------------------- the one resolver: agent and model of a call

def declared_grok_agent(layer: Any) -> dict[str, Any] | None:
    """The layer's declared agent with the id `grok` (the limit fallback's target), or None: there is
    none, it is a claude-code or mock agent, or it has no non-empty model to run on."""
    try:
        agent = layer.option("agents", GROK_AGENT)
    except LayerError:
        return None
    if str(agent.get("kind") or "") in ("claude-code", "mock") or not strongest_tier(agent):
        return None
    return agent


def grok_agent(layer: Any, like: Mapping[str, Any]) -> dict[str, Any]:
    """The grok agent: the layer's declared one, else a built-in agent of kind `grok` that runs the
    `grok` CLI on GROK_TIERS, with the limits of `like` (the claude-code agent it stands in for)."""
    declared = declared_grok_agent(layer)
    if declared is not None:
        return declared
    return {"id": GROK_AGENT, "kind": "grok", "status": like.get("status", "stable"),
            "models": [{"tier": t, "model": m, "effort": "default"} for t, m in GROK_TIERS.items()],
            "timeout": like["timeout"], "permissionMode": like.get("permissionMode") or "acceptEdits",
            "maxTurns": like.get("maxTurns") or 600, "safeMode": bool(like.get("safeMode"))}


def grok_choice(agent: Mapping[str, Any], tier: str, tier_from: str, over: Mapping[str, Any] | None,
                strongest: bool = False) -> Choice:
    """The grok model of a call that asks for `tier`: a grok id (`grok-…`) from --model, AL_MODELS or
    the local setting for that tier, else the grok agent's own tier (its strongest when it has not
    that one, or when `strongest`). A non-grok override is ignored for a grok call."""
    over = over or {}
    if over.get("tier") and not strongest:
        tier, tier_from = str(over["tier"]), "override"
    asked = tier
    tiers = agent_tiers(agent) or {}
    if strongest or not (tiers.get(tier) or {}).get("model"):
        tier = strongest_tier(agent) or tier
    spec = tiers.get(tier) or {"model": "", "effort": "default"}
    model, model_from = spec["model"], "agent"
    remap = over.get("models") or {}
    if is_grok_model(remap.get(asked)):
        local = (over.get("models_from") or {}).get(asked) == "local setting"
        model, model_from = str(remap[asked]), "local" if local else "override"
    return Choice(tier, tier_from, model, model_from, spec.get("effort") or "default")


def pi_agent(layer: Any, like: Mapping[str, Any]) -> dict[str, Any]:
    """The pi agent: the layer's declared agent with the id `pi` (kind "pi"), else a built-in agent of
    kind `pi` that runs the `pi` CLI on PI_TIERS, with the limits of `like` (the agent it stands in for)."""
    try:
        declared = layer.option("agents", PI_AGENT)
        if str(declared.get("kind") or "") == "pi":
            return declared
    except LayerError:
        pass
    return {"id": PI_AGENT, "kind": "pi", "status": like.get("status", "stable"),
            "models": [{"tier": t, "model": m, "effort": "default"} for t, m in PI_TIERS.items()],
            "timeout": like["timeout"], "permissionMode": like.get("permissionMode") or "acceptEdits",
            "maxTurns": like.get("maxTurns") or 600, "safeMode": bool(like.get("safeMode"))}


def is_pi_model(model: Any) -> bool:
    """A pi model id names pi's provider: `provider/model` (e.g. qwen4-local/qwen4-35b-a3b)."""
    return isinstance(model, str) and "/" in model and not model.startswith("/")


def pi_choice(agent: Mapping[str, Any], tier: str, tier_from: str, over: Mapping[str, Any] | None) -> Choice:
    """The pi model of a call that asks for `tier`: AL_PI_MODEL, else a `provider/model` id from
    --model, AL_MODELS or the local setting for that tier, else the pi agent's own tier (its strongest
    when it has not that one). A Claude or grok override is ignored for a pi call."""
    over = over or {}
    if over.get("tier"):
        tier, tier_from = str(over["tier"]), "override"
    asked = tier
    tiers = agent_tiers(agent) or {}
    if not (tiers.get(tier) or {}).get("model"):
        tier = strongest_tier(agent) or tier
    spec = tiers.get(tier) or {"model": "", "effort": "default"}
    model, model_from = spec["model"], "agent"
    remap = over.get("models") or {}
    if is_pi_model(remap.get(asked)):
        local = (over.get("models_from") or {}).get(asked) == "local setting"
        model, model_from = str(remap[asked]), "local" if local else "override"
    if os.environ.get(PI_ENV_MODEL):
        model, model_from = os.environ[PI_ENV_MODEL], "override"
    return Choice(tier, tier_from, model, model_from, spec.get("effort") or "default")


@dataclass
class Route:
    """Which agent an agent call runs on, of which kind, on which tier and model, and why."""
    agent: dict[str, Any]
    kind: str
    choice: Choice
    agent_from: str                 # "" declared | --agent | AL_AGENT | local setting | fallback
    fallback: dict[str, Any] | None

    @property
    def on_grok(self) -> bool:
        return self.agent_from != ""

    @property
    def chosen(self) -> bool:
        return self.agent_from in AGENT_SOURCES


def route(layer: Any, declared: dict[str, Any], tier: str, tier_from: str, over: Mapping[str, Any] | None, *,
          dry_run: bool = False, fallback: dict[str, Any] | None = None,
          remembered: Any = None) -> Route:
    """The one selection of an agent call: the declared agent (or the mock of a dry run), the grok
    agent when the layer's agent switch chose it for a claude-code agent, or the target of a limit
    fallback (`fallback`, from after_limit). `remembered(model)` is the usage file's remembered limit
    of a model (usage.remembered), so a call goes straight to the fallback until its reset."""
    if dry_run:
        return Route(declared, "mock", choose(declared, tier, tier_from, over), "", None)
    if fallback and fallback.get("agent"):
        target = grok_agent(layer, declared)
        choice = dataclasses.replace(grok_choice(target, tier, tier_from, over, strongest=True),
                                     model=str(fallback["to"]), model_from=MODEL_FROM_FALLBACK)
        return Route(target, str(target["kind"]), choice, "fallback", fallback)
    if declared.get("kind") == "claude-code" and (over or {}).get("agent") == GROK_AGENT:
        target = grok_agent(layer, declared)
        return Route(target, str(target["kind"]), grok_choice(target, tier, tier_from, over),
                     str(((over or {}).get("from") or {}).get("agent") or "local setting"), None)
    if declared.get("kind") == "claude-code" and (over or {}).get("agent") == PI_AGENT:
        target = pi_agent(layer, declared)
        choice, hop = _on_chain(pi_choice(target, tier, tier_from, over), over, tier, fallback, remembered)
        return Route(target, str(target["kind"]), choice,
                     str(((over or {}).get("from") or {}).get("agent") or "local setting"), hop)
    choice = choose(declared, tier, tier_from, over)
    kind = str(declared["kind"])
    if kind == "pi":
        choice, hop = _on_chain(choice, over, tier, fallback, remembered)
        return Route(declared, kind, choice, "", hop)
    if fallback is None and kind == "claude-code" and choice.model in FALLBACK_MODELS and remembered is not None:
        held = remembered(choice.model)
        if held is not None:
            fallback = {"from": choice.model, "to": FALLBACK_MODELS[choice.model],
                        "reason": str(held.get("reason") or ""), "until": str(held.get("until") or "")}
    if fallback:
        choice = dataclasses.replace(choice, model=fallback["to"], model_from=MODEL_FROM_FALLBACK)
    return Route(declared, kind, choice, "", fallback)


def _on_chain(choice: Choice, over: Mapping[str, Any] | None, tier: str, fallback: dict[str, Any] | None,
              remembered: Any) -> tuple[Choice, dict[str, Any] | None]:
    """The chain step of a pi call: a retry (`fallback`, from next_in_chain) runs on its `to`; else a
    head with a remembered limit is skipped to the first model of the chain without one (the last when
    every one is held). A call whose model is not the head of its tier's chain is left as it is."""
    asked = str((over or {}).get("tier") or tier)
    chain = chain_of(over, asked)
    if fallback:
        if chain and fallback.get("to") in chain:
            return dataclasses.replace(choice, model=str(fallback["to"]), model_from=MODEL_FROM_FALLBACK), fallback
        return choice, None
    if not chain or choice.model != chain[0] or remembered is None:
        return choice, None
    first = remembered(chain[0])
    if first is None:
        return choice, None
    to = chain[-1]
    for model in chain[1:-1]:
        if remembered(model) is None:
            to = model
            break
    hop = {"from": chain[0], "to": to, "reason": str(first.get("reason") or ""), "until": str(first.get("until") or "")}
    return dataclasses.replace(choice, model=to, model_from=MODEL_FROM_FALLBACK), hop


def next_in_chain(routed: Route, tier: str, reason: str, over: Mapping[str, Any] | None,
                  remembered: Any = None) -> dict[str, Any] | None:
    """The pi counterpart of after_limit: the next model of the tier's chain after the one a refused
    pi call ran on, or None (not pi, no chain, or the last model). A model whose remembered limit
    (usage.remembered) has not passed is skipped, as `_on_chain` does on a fresh call; None when every
    remaining model is held. The index only grows and a chain has no duplicates, so a call walks its
    chain at most once."""
    if routed.kind != "pi":
        return None
    chain = chain_of(over, str((over or {}).get("tier") or tier))
    model = routed.choice.model
    if model not in chain:
        return None
    i = chain.index(model)
    for candidate in chain[i + 1:]:
        if remembered is None or remembered(candidate) is None:
            return {"from": model, "to": candidate, "reason": reason}
    return None


def after_limit(layer: Any, routed: Route, reason: str, over: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """What a call refused at a usage or rate limit is retried on, once: Fable → Opus 5.5
    (FALLBACK_MODELS), Opus 5.5 → the layer's declared grok agent on its strongest tier
    (LIMIT_FALLBACK_AGENTS), else None. A call that is not claude-code (grok, chosen or reached by
    the fallback) has no further hop: grok is the end of the chain. The grok hop is refused under a
    cost limit (refused_fallback), because grok reports no cost to count against it."""
    if routed.kind != "claude-code":
        return None
    model = routed.choice.model
    if routed.fallback is None and model in FALLBACK_MODELS:
        return {"from": model, "to": FALLBACK_MODELS[model], "reason": reason}
    if model in LIMIT_FALLBACK_AGENTS:
        target = declared_grok_agent(layer)
        if target is not None and not refused_fallback(layer, routed, over):
            hop = grok_choice(target, routed.choice.tier, routed.choice.tier_from, over, strongest=True)
            return {"from": model, "to": hop.model, "reason": reason, "agent": str(target["id"])}
    return None


def refused_fallback(layer: Any, routed: Route, over: Mapping[str, Any] | None = None) -> str:
    """Why the grok hop of after_limit is refused for this call (UNPRICED_FALLBACK_REFUSED), or "": a
    claude-code call on a LIMIT_FALLBACK_AGENTS model of a layer with a declared grok agent, in a run
    with any cost limit, since grok reports no cost to count against it (as check_overrides)."""
    if routed.kind != "claude-code" or routed.choice.model not in LIMIT_FALLBACK_AGENTS:
        return ""
    if declared_grok_agent(layer) is None:
        return ""
    from . import budget   # here, not at the top: budget → usage → models
    return UNPRICED_FALLBACK_REFUSED if budget.any_limit(budget.limits(layer, over or {})) else ""

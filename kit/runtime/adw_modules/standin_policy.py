"""Stand-in policy v3: server-side dry run. No transport or action executor.

Each instance models one exact operator-owned scope. Only an authenticated,
isolated host can supply identities, the clock and a fresh complete evidence
snapshot. Never deserialize those from a worker request. This module has no
production issuer, durable store or live configuration. The in-memory CAS,
request journal and hash chain demonstrate transaction semantics only.
A would_allow receipt is neither permission nor a reusable capability.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from typing import Any

ACTIONS = ("decide", "resume", "publish-pr", "merge", "approve")
_GATES = ("ask-human", "publication")
_ROUTES = {
    "decide": ("routine-confirmation", "record-only"),
    "resume": ("validated-continuation", "nonshipping-only"),
    "publish-pr": ("release-candidate", "open-pr-only"),
    "merge": ("reviewed-pr", "merge-pr-only"),
}
# Explicit human-reserved gates only. These remain attributed stand-in decisions,
# never human/person approvals; proof, checks, reviews, CI and protections still apply.
_APPROVAL_ROUTES = frozenset({
    ("ask-human", "attributed-standin-resolution-only"),
    ("publication", "attributed-standin-resolution-only"),
})
_SCOPE = "dashboard layer workflow"
_TARGET = _SCOPE + " runId revision itemId attemptId base head tree action policyRevision"
_TRUE = ("policyAllows isolatedAttempt evidenceBound namedProof current clean "
         "protectedRulesSatisfied terminalOnly auditReady noLiveOrProtectedWork")
_FALSE = "personOnly busy scopeExpansion newScopeRequired bypass force autoMerge revoked reviewRejected"
_FACTS = ("target observedAt expiresAt repo branch kind route itemDigest planDigest proofDigest "
          "scopeDigest author holds requiredChecks checks release admissionId runEventDigest "
          "standingPolicyDigest attributedPrincipal " + _TRUE + " " + _FALSE + " reserved")
_GATE_RESOLUTION_KEYS = "gate principal receipt receiptDigest observedAt expiresAt appliedBy attribution"
_APPROVAL_RECEIPT_KEYS = (_TARGET + " requestId evidenceDigest gate status reason auditId executed").split()
_APPROVAL_COMMON = ("dashboard layer workflow runId revision itemId attemptId base head tree policyRevision").split()
_MAX = 2**53 - 1


@dataclass(frozen=True)
class HostIdentity:
    """Trusted port metadata, never a request field. Default is no authority."""
    principal: str = ""
    authenticated: bool = False
    isolated: bool = False  # independent singleton attestation, not just session identity
    # Authorization bound by the issuer, never copied from a worker's payload.
    dashboard: str = ""
    layer: str = ""
    workflow: str = ""


@dataclass(frozen=True)
class RuntimeLimits:
    """Independent host ceiling. In particular a UI toggle cannot opt a layer in."""
    allowed: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()
    requiredCI: tuple[str, ...] = ()
    minimumReviewers: int = 0
    singletonChannel: bool = False
    remoteHeadBaseCAS: bool = False
    mergeRuleDigest: str = ""


@dataclass(frozen=True)
class TrustedRule:
    """Independent host read. Neither field is accepted on the wire."""
    raw: bytes
    approvedSha256: str


@dataclass(frozen=True)
class RunBirth:
    """Authoritative creation event under the signed standing grant."""
    runId: str
    eventDigest: str
    createdAt: int
    policyRevision: int
    dashboard: str
    layer: str
    workflow: str
    repository: str
    targetBranch: str
    principal: str
    mergeRuleDigest: str
    standingPolicyDigest: str
    newRun: bool = False
    unheld: bool = False
    unrevoked: bool = False


@dataclass(frozen=True)
class MergeReadback:
    """Authenticated broker's independent, current PR-origin and remote CAS readback."""
    rule: TrustedRule
    admissionId: str
    runEventDigest: str
    repository: str
    branch: str
    pr: int
    createdAt: int
    observedAt: int
    head: str
    base: str
    tree: str
    attemptId: str
    newPrFromRun: bool = False
    standingValid: bool = False
    unheld: bool = False
    unrevoked: bool = False
    remoteAtomicHeadBase: bool = False
    guardedHelper: bool = False
    noLiveOrProtectedWork: bool = False


@dataclass(frozen=True)
class StandingGrant:
    """Issued out of band. Verify the detached signature using a separate pinned issuer key."""
    payload: bytes
    signature: bytes


@dataclass(frozen=True)
class StandingStatus:
    """Current issuer and custody readback, not a worker argument."""
    digest: str
    observedAt: int
    unrevoked: bool


class _ScopeSlot:
    """One linearization point for replacing an instance, CAS, and action checks."""
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.owner = None
        self.consumed = False
        self.revision = 0
        self.disabled_mode = "off"
        self.high_water = 0
        self.withdrawn: set[str] = set()


class EnrollmentLedger:
    """Host simulation. Never synthesize an empty ledger on restart or upgrade.

    A real first-enrollment transaction requires an authoritative, durable
    never-before-enrolled marker and a durable settings/revocation store.
    A process with unknown history cannot claim a first enrollment.
    """
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slots: dict[tuple, _ScopeSlot] = {}

    def _slot(self, scope: dict) -> _ScopeSlot:
        key = tuple(scope[k] for k in _SCOPE.split())
        with self._lock:
            return self._slots.setdefault(key, _ScopeSlot())


def _validate_standing(grant: StandingGrant | None, key: bytes, bindings: dict) -> dict | None:
    if (type(grant) is not StandingGrant or type(key) is not bytes or len(key) != 32
            or type(grant.payload) is not bytes or not 0 < len(grant.payload) <= 8192
            or type(grant.signature) is not bytes or len(grant.signature) != 64):
        return None
    try:
        # Optional established verifier, never a fallback to an unsigned grant.
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return None
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(grant.signature, grant.payload)
        actual = json.loads(grant.payload.decode(), object_pairs_hook=_unique_pairs)
        if (type(actual) is not dict or set(actual) != set(bindings) | {"issuedAt", "expiresAt", "grantId"}
                or _wire(actual).encode() != grant.payload
                or _wire({k: actual[k] for k in bindings}) != _wire(bindings)
                or not _positive(actual["issuedAt"]) or not _positive(actual["expiresAt"])
                or not _hex(actual["grantId"])):
            return None
        return actual
    except (ValueError, RecursionError, InvalidSignature):
        return None


def standingBindings(scope: dict, operator: str, watcher: str, repo: str,
                     branch: str, limits: RuntimeLimits, rule_digest: str) -> dict:
    return dict(scope, schema="al.standing-permission.v3", operator=operator, principal=watcher,
                repository=repo, targetBranch=branch, mergeRuleDigest=rule_digest,
                allowed=list(limits.allowed), checks=list(limits.checks), requiredCI=list(limits.requiredCI),
                minimumReviewers=limits.minimumReviewers, initialPolicyRevision=1,
                mode="automatic", requireIsolatedWatcher=True)


def _repository(value: Any) -> bool:
    return type(value) is str and value.count("/") <= 1 and all(map(_id, value.split("/")))


def _unique_pairs(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate-key")
    return result


def _merge_rule(rule: TrustedRule | None, scope: dict, repo: str, branch: str) -> str:
    """Closed v3 profile. A matching digest alone cannot weaken the schema."""
    if (type(rule) is not TrustedRule or type(rule.raw) is not bytes
            or not 0 < len(rule.raw) <= 8192 or not _hex(rule.approvedSha256)
            or hashlib.sha256(rule.raw).hexdigest() != rule.approvedSha256
            or not _repository(repo) or repo.count("/") != 1
            or scope["workflow"] not in ("zte", "blood-zte") or branch != "main"):
        return ""
    expected = {
        "schema": scope["layer"] + ".standin-merge.v3",
        "default": "automatic-for-enrolled", "unenrolled": "deny", "action": "merge", "layer": scope["layer"],
        "repository": repo, "targetBranch": "main", "workflows": ["zte", "blood-zte"],
        "principalSource": "operator-pinned-isolated-watcher",
        "admission": {
            "newRunOnly": True, "newPullRequestFromThisRunOnly": True,
            "mode": "automatic-at-creation", "immutableRecord": True,
            "pin": ["dashboard", "layer", "workflow", "runId", "principal",
                    "policyRevision", "mergeRuleDigest", "standingPolicyDigest", "runEventDigest"],
        },
        "mergeRuleDigest": "sha256-raw-policy-file-bytes",
        "requireAtAdmissionAndMerge": [
            "authenticated-singleton-watcher", "signed-standing-merge-permission-for-exact-scope",
            "approved-policy-pins-match", "no-revocation-or-holds",
        ],
        "minimumIndependentReviewers": 2,
        "independentAgentReviews": "accepted-unless-person-only",
        "humanReserved": {
            "action": "approve",
            "gates": ["ask-human", "publication"],
            "route": "attributed-standin-resolution-only",
            "attribution": "authenticated-isolated-watcher",
            "neverImpersonatePerson": True,
            "requiresCurrentProofChecksReviewsCI": True,
        },
        "requireAtMerge": [
            "unchanged-admission-pins", "current-open-nondraft-pr-from-admitted-run",
            "exact-pr-head-tree-base-attempt-and-evidence", "all-required-independent-approvals",
            "current-passing-review-and-named-proof", "all-mandatory-checks-and-forge-ci-passed",
            "branch-protections-satisfied", "no-protected-or-live-scope",
            "no-person-only-or-unresolved-decisions", "audited-single-use-authorization",
            "guarded-bt-pr-merge-auto", "remote-atomic-expected-head-and-base",
            "attributed-gate-resolutions-current",
        ],
        "forbid": ["retroactive-admission", "impersonation", "force", "bypass", "implicit-merge",
                   "proof-check-review-ci-waiver"],
        "onMissingUnknownOrDrift": "deny",
    }
    try:
        actual = json.loads(rule.raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if _wire(actual) == _wire(expected):
            return rule.approvedSha256
    except (ValueError, RecursionError):
        pass
    return ""


def _wire(value: Any) -> str:
    """Constrain work, including on cyclic or aliased input, and reject type coercion."""
    remaining = 65536

    def visit(x: Any, level: int) -> None:
        nonlocal remaining
        remaining -= 16
        if level > 10 or remaining < 0:
            raise ValueError("invalid-json")
        if type(x) is str:
            if len(x) > 1024:
                raise ValueError("invalid-string")
            remaining -= len(x.encode())
        elif type(x) is dict:
            for k, v in x.items():
                if type(k) is not str:
                    raise ValueError("invalid-key")
                visit(k, level + 1)
                visit(v, level + 1)
        elif type(x) is list:
            for elem in x:
                visit(elem, level + 1)
        elif type(x) is int:
            if abs(x) > _MAX:
                raise ValueError("invalid-number")
        elif type(x) is not bool and x is not None:
            raise ValueError("invalid-value")

    visit(value, 0)
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _fields(x: Any, keys: str) -> bool:
    return type(x) is dict and set(x) == set(keys.split())


def _positive(x: Any) -> bool:
    return type(x) is int and 0 < x <= _MAX


def _id(x: Any) -> bool:
    return type(x) is str and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", x))


def _principal(x: Any, kind: str) -> bool:
    return type(x) is str and x.startswith(kind + ":") and _id(x[len(kind) + 1:])


def _hex(x: Any, size: int = 64) -> bool:
    return type(x) is str and len(x) == size and x != "0"*size and bool(re.fullmatch("[a-f0-9]+", x))


def _unique(values: Any) -> bool:
    return type(values) is list and all(map(_id, values)) and len(set(values)) == len(values)


def _request(r: Any) -> bool:
    if type(r) is not dict or r.get("action") not in ACTIONS:
        return False
    action = r["action"]
    extra = " pr" if action == "merge" else " gate" if action == "approve" else ""
    return (_fields(r, _TARGET + " requestId evidenceDigest" + extra)
            and all(_id(r[k]) for k in ("dashboard", "layer", "workflow", "itemId", "attemptId", "requestId"))
            and all(_positive(r[k]) for k in ("revision", "policyRevision"))
            and (action != "merge" or _positive(r["pr"]))
            and (action != "approve" or r["gate"] in _GATES)
            and _hex(r["runId"], 8) and _hex(r["evidenceDigest"])
            and all(_hex(r[k], 40) for k in ("base", "head", "tree")))


def _exact(row: dict, request: dict) -> bool:
    return all(row[k] == request[k] for k in ("head", "base", "tree", "attemptId"))


def _green(required: Any, rows: Any, request: dict, *, ci: bool = False) -> bool:
    if not (_unique(required) and required and type(rows) is list and len(rows) == len(required)):
        return False
    keys = "name status head tree base attemptId digest"
    if ci:
        keys += " pr"
    seen = set()
    for row in rows:
        if (not _fields(row, keys) or (ci and row["pr"] != request.get("pr"))
                or (ci and row["pr"] is not None and not _positive(row["pr"]))
                or not _id(row["name"]) or row["name"] in seen or not _exact(row, request)
                or row["status"] != "passed" or not _hex(row["digest"])):
            return False
        seen.add(row["name"])
    return seen == set(required)


def _release(r: dict, facts: dict, watcher: str, limits: RuntimeLimits) -> str:
    if not limits.requiredCI or not _positive(limits.minimumReviewers):
        return "unavailable"
    release = facts["release"]
    merge = r["action"] == "merge"
    fields = ("repoOptIn atomicHeadBase authorIndependent requiredReviewers reviews "
              "requiredCI ci duplicate mergeable draft pullRequest prState")
    if merge:
        fields += " mergeRuleDigest admissionId"
    if (not _fields(release, fields)
            or any(release[k] is not True for k in ("repoOptIn", "atomicHeadBase", "authorIndependent"))
            or release["draft"] is not False or release["duplicate"] is not False):
        return "release-protected"
    if r["head"] == r["base"]:
        return "no-change"
    if not merge:
        if (release["mergeable"] is not False or release["prState"] != "absent"
                or release["pullRequest"] is not None):
            return "not-pr-only"
    elif (release["mergeRuleDigest"] != limits.mergeRuleDigest
          or release["prState"] != "open" or release["mergeable"] is not True
          or not _positive(release["pullRequest"]) or release["pullRequest"] != r["pr"]):
        return "wrong-pr"
    if (release["requiredCI"] != list(limits.requiredCI)
            or not _green(release["requiredCI"], release["ci"], r, ci=True)):
        return "ci-not-current"
    reviews = release["reviews"]
    minimum = max(2, limits.minimumReviewers)
    if (not _positive(release["requiredReviewers"]) or type(reviews) is not list
            or release["requiredReviewers"] < minimum
            or len(reviews) < release["requiredReviewers"]):
        return "review-required"
    seen = {watcher, facts["author"]}
    for row in reviews:
        if (not _fields(row, "reviewer decision base head tree attemptId proofDigest pr")
                or row["pr"] != r.get("pr") or (row["pr"] is not None and not _positive(row["pr"]))
                or not (_principal(row["reviewer"], "person") or _principal(row["reviewer"], "worker"))
                or row["reviewer"] in seen or row["decision"] != "approved"
                or row["proofDigest"] != facts["proofDigest"] or not _exact(row, r)):
            return "review-not-independent-or-current"
        seen.add(row["reviewer"])
    return ""


def _gate_resolutions(r: dict, facts: dict, watcher: str, now: int) -> str:
    """Require exact current real-AL-writer attributed gate resolution lineage.

    Each row carries the complete approve receipt and its hash. The AL writer
    must build rows only from its recorded approve journal/audit result after
    applying that gate; the guard rejects missing, malformed, stale, unresolved
    or replayed rows and checks every current target/policy binding here.
    """
    rows = facts["gateResolutions"]
    if type(rows) is not list or len(rows) > 64:
        return "unsupported-disposition"
    seen_requests: set[str] = set()
    seen_audits: set[str] = set()
    seen_digests: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    for row in rows:
        if not _fields(row, _GATE_RESOLUTION_KEYS):
            return "missing-evidence"
        gate, principal, receipt = row["gate"], row["principal"], row["receipt"]
        if (type(gate) is not str or gate not in _GATES
                or type(principal) is not str or principal != watcher
                or not _principal(principal, "worker")
                or type(receipt) is not dict or set(receipt) != set(_APPROVAL_RECEIPT_KEYS)
                or not _request({k: v for k, v in receipt.items()
                                 if k not in ("status", "reason", "auditId", "executed")})
                or receipt["action"] != "approve" or receipt["gate"] != gate
                or any(receipt[k] != r[k] for k in _APPROVAL_COMMON)
                or receipt["status"] != "would_allow" or receipt["reason"] != "eligible"
                or receipt["executed"] is not False or not _hex(receipt["auditId"])
                or not _hex(receipt["evidenceDigest"])
                or row["receiptDigest"] != _hash(_wire(receipt))
                or row["appliedBy"] != "al-attributed-resolution-writer"
                or row["attribution"] != "automated-standin"):
            return "unsupported-disposition"
        if (not _positive(row["observedAt"]) or not _positive(row["expiresAt"])
                or not now - 60 <= row["observedAt"] <= now < row["expiresAt"]):
            return "stale-evidence"
        pair = (gate, receipt["itemId"])
        if (receipt["requestId"] in seen_requests or receipt["auditId"] in seen_audits
                or row["receiptDigest"] in seen_digests or pair in seen_pairs):
            return "already-considered"
        seen_requests.add(receipt["requestId"])
        seen_audits.add(receipt["auditId"])
        seen_digests.add(row["receiptDigest"])
        seen_pairs.add(pair)
    return ""


def _lineage_recorded(r: dict, facts: dict, watcher: str, audit: list[str],
                      journal: dict[str, tuple[str, str]], conflicted: set[str],
                      now: int) -> str:
    """Independently require exact applicable approve rows from recorded audit/journal.

    Applicable approvals are all recorded would_allow approve events matching
    this exact merge target (including policy revision). Rows must equal that
    complete set: empty is allowed only when no applicable approval exists;
    partial, omitted, extra, stale-refreshed or conflicted approvals reject.
    """
    events: dict[str, dict] = {}
    applicable: dict[str, tuple[str, dict]] = {}
    for line in audit:
        try:
            event = json.loads(line)
            event_hash = _hash(line)
        except (ValueError, TypeError):
            return "unsupported-disposition"
        events[event_hash] = event
        details = event.get("details")
        if (event.get("operation") != "request" or event.get("actor") != watcher
                or event.get("attribution") != "automated-standin"
                or event.get("reason") != "eligible"
                or event.get("scope") != {k: r[k] for k in ("dashboard", "layer", "workflow")}
                or type(details) is not dict or details.get("status") != "would_allow"):
            continue
        request = details.get("request")
        if (not _request(request) or request.get("action") != "approve"
                or request.get("gate") not in _GATES):
            continue
        if any(request[k] != r[k] for k in _APPROVAL_COMMON):
            continue
        expiry = details.get("expiresAt")
        if not _positive(expiry) or not _positive(details.get("observedAt")):
            return "unsupported-disposition"
        gate = request["gate"]
        if gate in applicable:
            return "unsupported-disposition"
        expected = dict(request, status="would_allow", reason="eligible",
                        auditId=event_hash, executed=False)
        applicable[gate] = (event_hash, expected)

    seen_gates: set[str] = set()
    for row in facts["gateResolutions"]:
        receipt = row["receipt"]
        event_hash = receipt["auditId"]
        event = events.get(event_hash)
        if (not event or event.get("operation") != "request"
                or event.get("actor") != watcher or event.get("attribution") != "automated-standin"
                or event.get("reason") != "eligible"
                or event.get("scope") != {k: r[k] for k in ("dashboard", "layer", "workflow")}):
            return "unsupported-disposition"
        details = event.get("details")
        if type(details) is not dict or details.get("status") != "would_allow":
            return "unsupported-disposition"
        request = details.get("request")
        if (not _request(request) or request.get("action") != "approve"
                or request.get("gate") != row["gate"]
                or _wire(request) != _wire({k: v for k, v in receipt.items()
                                            if k not in ("status", "reason", "auditId", "executed")})
                or _wire(dict(request, status="would_allow", reason="eligible",
                              auditId=receipt["auditId"], executed=False)) != _wire(receipt)):
            return "unsupported-disposition"
        if request["requestId"] in conflicted:
            return "request-conflict"
        entry = journal.get(request["requestId"])
        if (not entry or entry[0] != _hash(_wire(request)) or entry[1] != _wire(receipt)):
            return "unsupported-disposition"
        approval_expiry = details.get("expiresAt")
        approval_observed = details.get("observedAt")
        if (not _positive(approval_expiry) or not _positive(approval_observed)
                or not _positive(now)
                or approval_observed > row["observedAt"]
                or row["expiresAt"] > approval_expiry
                or not now - 60 <= approval_observed <= now < approval_expiry):
            return "stale-evidence"
        if row["gate"] in seen_gates:
            return "already-considered"
        seen_gates.add(row["gate"])
        if row["gate"] not in applicable:
            return "unsupported-disposition"
    if seen_gates != set(applicable):
        return "missing-evidence"
    return ""

def _evidence(r: dict, facts: Any, now: int, repo: str, branch: str, watcher: str,
              limits: RuntimeLimits) -> str:
    facts_fields = _FACTS + (" gateResolutions" if r["action"] == "merge" else "")
    if not _fields(facts, facts_fields):
        return "missing-evidence"
    if r["evidenceDigest"] != _hash(_wire(facts)):
        return "evidence-drift"
    # JSON comparison, not Python equality (True must not stand for revision 1).
    expected = {k: v for k, v in r.items() if k not in ("requestId", "evidenceDigest")}
    if (_wire(expected) != _wire(facts["target"]) or facts["repo"] != repo or facts["branch"] != branch):
        return "target-drift"
    if (not _positive(facts["observedAt"]) or not _positive(facts["expiresAt"])
            or not now - 60 <= facts["observedAt"] <= now < facts["expiresAt"]):
        return "stale-evidence"
    principal = facts["attributedPrincipal"]
    if principal != watcher or not _principal(principal, "worker"):
        return "person-only" if _principal(principal, "person") else "not-allowed"
    if facts["personOnly"] is not False or (r["action"] != "approve" and facts["reserved"] is not False):
        return "person-only"
    if facts["holds"] != []:
        return "held"
    if (any(facts[k] is not True for k in _TRUE.split())
            or any(facts[k] is not False for k in _FALSE.split())):
        return "unsafe-or-revoked"
    if r["action"] == "approve":
        kind, route = facts["kind"], facts["route"]
        if (facts["reserved"] is not True or type(kind) is not str or type(route) is not str
                or kind != r["gate"] or (kind, route) not in _APPROVAL_ROUTES):
            return "unsupported-disposition"
    elif (facts["reserved"] is not False
          or (facts["kind"], facts["route"]) != _ROUTES[r["action"]]):
        return "unsupported-disposition"
    if not all(_hex(facts[k]) for k in ("itemDigest", "planDigest", "proofDigest", "scopeDigest")):
        return "unbound-input"
    if not (_principal(facts["author"], "worker") or _principal(facts["author"], "person")):
        return "unknown-author"
    if facts["author"] == watcher:
        return "own-work"
    if (facts["requiredChecks"] != list(limits.checks)
            or not _green(facts["requiredChecks"], facts["checks"], r)):
        return "checks-not-current"
    if r["action"] == "merge":
        lineage = _gate_resolutions(r, facts, watcher, now)
        if lineage:
            return lineage
    if r["action"] in ("publish-pr", "merge"):
        return _release(r, facts, watcher, limits)
    if r["action"] == "approve":
        # Both attributed gates retain current independent reviews, CI and
        # release protections; an ask-human question is not a review/CI bypass.
        return _release(r, facts, watcher, limits) if facts["release"] is not None else "missing-evidence"
    if facts["release"] is not None:
        return "unexpected-release"
    return ""


class DryRunGuard:
    """In-process model only. Bind keyword-only parameters on the trusted side."""

    def __init__(self, scope: dict, *, operator: str, watcher: str, repo: str, branch: str,
                 limits: RuntimeLimits = RuntimeLimits(), rule: TrustedRule | None = None,
                 grant: StandingGrant | None = None, issuer_key: bytes = b"", clock=None, read_status=None,
                 ledger: EnrollmentLedger | None = None, verified_first: bool = False):
        if (not _fields(scope, _SCOPE) or not all(map(_id, scope.values()))
                or not _principal(operator, "person") or not _principal(watcher, "worker")
                or not _repository(repo) or not _id(branch)):
            raise ValueError("invalid-host-pins")
        if (type(limits) is not RuntimeLimits
                or any(type(seq) is not tuple or not _unique(list(seq))
                       for seq in (limits.allowed, limits.checks, limits.requiredCI))
                or not set(limits.allowed).issubset(ACTIONS)):
            raise ValueError("invalid-ceiling")
        self._rule_digest = _merge_rule(rule, scope, repo, branch)
        self._admissions: dict[str, tuple[str, dict, str, int]] = {}
        self._births: set[str] = set()
        self._admitted_events: dict[str, str] = {}
        self._revoked: set[str] = set()
        self._used_merge_requests: dict[str, str] = {}
        self._limits = limits
        self._scope = dict(scope)
        self._operator, self._watcher = operator, watcher
        self._repo, self._branch = repo, branch
        self._has_ledger = type(ledger) is EnrollmentLedger
        self._slot = ledger._slot(self._scope) if self._has_ledger else _ScopeSlot()
        self._owner = object()
        self._lock = self._slot.lock
        self._revision = 0
        self._enabled = False
        self._actions: tuple[str, ...] = ()
        self._audit: list[str] = []
        self._journal: dict[str, tuple[str, str]] = {}
        self._used: set[str] = set()
        self._conflicted: set[str] = set()
        self._last_now = 0
        self._mode = "off"
        self._clock = clock
        self._read_status = read_status
        self._enrolled = False
        self._standing_digest = ""
        bindings = standingBindings(scope, operator, watcher, repo, branch, limits, self._rule_digest)
        self._grant = _validate_standing(grant, issuer_key, bindings)
        if self._grant is not None:
            self._standing_digest = hashlib.sha256(grant.payload).hexdigest()
        with self._lock:
            slot = self._slot
            slot.owner = self._owner  # fence every earlier instance of this scope
            self._revision = slot.revision
            self._mode = slot.disabled_mode
            self._last_now = slot.high_water
            self._begin_epoch(verified_first=verified_first)

    def _begin_epoch(self, *, verified_first: bool) -> None:
        """Observe grant state after attaching a new or restored host ledger."""
        slot = self._slot
        fresh = self._fresh()
        if (self._has_ledger and verified_first is True and not slot.consumed
                and self._rule_digest and self._rule_digest == self._limits.mergeRuleDigest
                and self._limits.singletonChannel is True and fresh):
            slot.consumed = self._enrolled = True
            # A pre-enrollment Manual/Off is explicit intent, not an empty
            # slot. Enroll without enabling; only a fresh operator CAS may
            # subsequently turn it on. Fence stale pre-enrollment writes.
            if slot.revision == 0:
                self._mode, self._enabled, self._actions = "automatic", True, ACTIONS
            slot.revision = self._revision = min(_MAX, slot.revision + 1)
            self._record(self._operator, "standing", "enrolled", digest=self._standing_digest)

    def _fresh(self, expected: int | None = None) -> bool:
        # Callbacks are trusted, local, nonblocking host reads under this lock.
        slot = self._slot
        if slot.owner is not self._owner:
            return False
        try:
            now = self._clock()
        except Exception:
            now = None
        # The clock is independent of issuer status. Even an outage or a wrong
        # digest cannot erase an observed expiry or lower the scope high-water.
        if _positive(now):
            slot.high_water = self._last_now = max(slot.high_water, now)
        if self._grant is None or self._standing_digest in slot.withdrawn:
            return False
        if slot.high_water >= self._grant["expiresAt"]:
            self._withdraw()
            return False
        try:
            status = self._read_status()
        except Exception:
            return False
        if type(status) is not StandingStatus or status.digest != self._standing_digest:
            return False
        if status.unrevoked is False:
            self._withdraw()
            return False
        return (_positive(now) and now == slot.high_water and (expected is None or now == expected)
                and _positive(status.observedAt) and status.observedAt == now
                and status.unrevoked is True and self._grant["issuedAt"] <= now)

    def _withdraw(self) -> None:
        self._slot.withdrawn.add(self._standing_digest)
        self._record(self._operator, "standing", "spent-or-revoked", digest=self._standing_digest)

    def _active(self, expected: int | None = None) -> bool:
        return self._fresh(expected) and self._enrolled

    def _identity(self, actor: Any) -> str:
        if (type(actor) is HostIdentity and actor.authenticated is True and type(actor.principal) is str
                and all(getattr(actor, k) == v for k, v in self._scope.items())):
            if _principal(actor.principal, "person") or _principal(actor.principal, "worker"):
                return actor.principal
        return ""

    def _record(self, actor: str, op: str, reason: str, **details: Any) -> str:
        previous = _hash(self._audit[-1]) if self._audit else "0"*64
        record = dict(previous=previous, index=len(self._audit), scope=self._scope,
                      actor=actor, operation=op, revision=self._revision, reason=reason,
                      executed=False, details=details)
        if op == "request":
            record["attribution"] = "automated-standin"
        line = _wire(record)
        self._audit.append(line)
        return _hash(line)

    def audit(self, *, actor: HostIdentity) -> tuple[str, ...]:
        with self._lock:
            if self._identity(actor) != self._operator:
                raise PermissionError("operator-only")
            return tuple(self._audit)

    def _effective(self, active: bool) -> list[str]:
        caps = self._limits
        if not active or not self._enabled or caps.singletonChannel is not True or not caps.checks:
            return []
        allowed = set(caps.allowed)
        if not caps.requiredCI or not _positive(caps.minimumReviewers):
            allowed.difference_update(("publish-pr", "merge", "approve"))
        if (caps.remoteHeadBaseCAS is not True or not self._rule_digest
                or caps.mergeRuleDigest != self._rule_digest):
            allowed.discard("merge")
        return [action for action in self._actions if action in allowed]

    def _read(self) -> dict:
        if self._slot.owner is not self._owner:
            raise PermissionError("not-authorized")
        active = self._active()
        effective = self._effective(active)
        inactive = {a: (self._mode if not self._enabled else "unenrolled" if not active else
                        "not-selected" if a not in self._actions else "unavailable")
                    for a in ACTIONS if a not in effective}
        return dict(self._scope, principal=self._watcher, enabled=self._enabled, policyRevision=self._revision,
                    actions=list(self._actions), effectiveActions=effective, mode=self._mode,
                    enrolled=active, inactiveReasons=inactive)

    def readPolicy(self, scope: dict, *, actor: HostIdentity) -> dict:
        with self._lock:
            principal = self._identity(actor)
            if (scope != self._scope or not (principal == self._operator
                    or (principal == self._watcher and actor.isolated is True))):
                raise PermissionError("not-authorized")
            return self._read()

    def setPolicy(self, scope: dict, change: dict, *, actor: HostIdentity) -> dict:
        """A lost response is unknown. Re-read this exact scope and review before any new CAS."""
        with self._lock:
            principal = self._identity(actor)
            if (principal != self._operator or scope != self._scope or not self._has_ledger
                    or self._slot.owner is not self._owner):
                self._record(principal, "policy", "operator-only")
                raise PermissionError("operator-only")
            try:
                c = json.loads(_wire(change))
                if (not _fields(c, "principal enabled actions policyRevision mode") or c["principal"] != self._watcher
                        or c["mode"] not in ("automatic", "custom", "manual", "off")
                        or c["enabled"] is not (c["mode"] in ("automatic", "custom"))
                        or (c["mode"] == "automatic" and c["actions"] != list(ACTIONS))
                        or (not c["enabled"] and c["actions"] != [])
                        or (c["enabled"] and not self._active())
                        or type(c["enabled"]) is not bool or not _unique(c["actions"])
                        or c["actions"] != [a for a in ACTIONS if a in c["actions"]] or (c["enabled"] and not c["actions"])
                        or type(c["policyRevision"]) is not int or c["policyRevision"] != self._revision
                        or self._revision >= _MAX - int(c["enabled"])):
                    raise ValueError("invalid-or-stale-policy")
            except ValueError:
                self._record(principal, "policy", "invalid-or-stale-policy")
                raise ValueError("invalid-or-stale-policy") from None
            self._record(principal, "policy", "changed", change=c, nextRevision=self._revision + 1)
            self._revision += 1
            self._slot.revision = self._revision
            self._slot.disabled_mode = "off" if c["enabled"] else c["mode"]
            self._mode = c["mode"]
            self._enabled, self._actions = c["enabled"], tuple(c["actions"])
            return self._read()

    def _pins(self, run_id: str) -> dict:
        return dict(self._scope, runId=run_id, principal=self._watcher,
                    policyRevision=self._revision, mergeRuleDigest=self._rule_digest,
                    standingPolicyDigest=self._standing_digest,
                    repository=self._repo, targetBranch=self._branch)

    def admitNewRun(self, *, watcher: HostIdentity, scope: dict,
                    rule: TrustedRule, event: RunBirth, now: int) -> str:
        """Trusted run creation hook only, no operator click and no import/backfill."""
        with self._lock:
            principal = self._identity(watcher)
            if principal != self._watcher or watcher.isolated is not True or scope != self._scope:
                self._record(principal, "admit", "not-authorized")
                raise PermissionError("not-authorized")
            if (not self._effective(self._active(now))
                    or _merge_rule(rule, self._scope, self._repo, self._branch) != self._rule_digest
                    or type(event) is not RunBirth or not _positive(now) or now < self._last_now
                    or not _positive(event.createdAt) or event.createdAt != now
                    or not _hex(event.runId, 8) or not _hex(event.eventDigest)
                    or not _positive(event.policyRevision) or event.policyRevision != self._revision
                    or any(getattr(event, k) != v for k, v in self._pins(event.runId).items())
                    or event.newRun is not True or event.unheld is not True or event.unrevoked is not True
                    or event.runId in self._admissions or event.eventDigest in self._births):
                self._record(principal, "admit", "invalid-admission")
                raise ValueError("invalid-admission")
            pins = self._pins(event.runId)
            key = self._record(principal, "admit", "dry-run-only", pins=pins,
                               eventDigest=event.eventDigest, createdAt=now)
            self._births.add(event.eventDigest)
            self._admitted_events[key] = event.eventDigest
            self._admissions[event.runId] = (key, pins, event.eventDigest, now)
            return key

    def _revoke(self, admission: Any, event: Any) -> None:
        if (_hex(admission) and _hex(event) and self._admitted_events.get(admission) == event
                and admission not in self._revoked):
            self._revoked.add(admission)
            self._record(self._watcher, "admission", "spent-or-revoked",
                         admissionId=admission, eventDigest=event)

    def _observe_revocation(self, current: MergeReadback | None, facts: Any) -> None:
        # Independent authoritative negatives survive stale time, missing helper,
        # missing current PR readback, other failures and future request IDs.
        if type(current) is MergeReadback and (
                current.unrevoked is False or current.standingValid is False):
            self._revoke(current.admissionId, current.runEventDigest)
        if type(facts) is dict and facts.get("revoked") is True:
            self._revoke(facts.get("admissionId"), facts.get("runEventDigest"))

    def _admission_check(self, r: dict, facts: dict) -> str:
        record = self._admissions.get(r["runId"])
        if not record:
            return "missing-admission-or-readback"
        key, pins, event, born = record
        if key in self._revoked:
            return "spent-or-revoked"
        if (pins != self._pins(r["runId"]) or key != facts["admissionId"]
                or event != facts["runEventDigest"] or self._standing_digest != facts["standingPolicyDigest"]
                or facts["observedAt"] < born):
            return "target-drift"
        return ""

    def _merge_readback(self, r: dict, facts: dict, current: MergeReadback | None, now: int) -> str:
        admission = self._admissions.get(r["runId"])
        if not admission or type(current) is not MergeReadback:
            return "missing-admission-or-readback"
        key, pins, event, born = admission
        if (pins != self._pins(r["runId"]) or key != current.admissionId
                or key != facts["release"]["admissionId"] or event != current.runEventDigest
                or current.repository != self._repo or current.branch != self._branch
                or _merge_rule(current.rule, self._scope, self._repo, self._branch) != self._rule_digest
                or not _positive(current.createdAt) or not born < current.createdAt <= facts["observedAt"]
                or not _positive(current.observedAt) or current.observedAt != now
                or not _positive(current.pr) or current.pr != r["pr"]
                or any(getattr(current, k) != r[k] for k in ("head", "tree", "base", "attemptId"))
                or current.newPrFromRun is not True or current.standingValid is not True
                or current.unheld is not True or current.unrevoked is not True
                or current.remoteAtomicHeadBase is not True or current.guardedHelper is not True
                or current.noLiveOrProtectedWork is not True):
            return "invalid-merge-readback"
        if key in self._revoked or self._used_merge_requests.get(key, r["requestId"]) != r["requestId"]:
            return "spent-or-revoked"
        return ""

    def requestAction(self, scope: dict, request: dict, *, actor: HostIdentity,
                      evidence: dict | None = None, now: int,
                      current: MergeReadback | None = None) -> dict:
        """Dry-run only. Revalidate under the same lock even on an exact replay."""
        with self._lock:
            # These negatives come from the trusted host only. Record them even
            # if this particular request is unauthorized, malformed or stale.
            self._observe_revocation(current, evidence)
            active = self._active(now)
            principal = self._identity(actor)
            if principal != self._watcher or actor.isolated is not True or scope != self._scope:
                self._record(principal, "request", "not-authorized")
                raise PermissionError("not-authorized")
            try:
                snapshot = json.loads(_wire(evidence))
            except ValueError:
                snapshot = None
            try:
                body = _wire(request)
                r = json.loads(body)
                if not _request(r) or any(r[k] != v for k, v in self._scope.items()):
                    raise ValueError("invalid-request")
            except ValueError:
                self._record(principal, "request", "invalid-request")
                raise ValueError("invalid-request") from None

            key = r["requestId"]
            prior = self._journal.get(key)
            fingerprint = _hash(body)
            # A different request id or stop revision cannot spend a second action
            # on the same item/attempt. Release uniqueness spans runs on this head.
            if r["action"] in ("publish-pr", "merge"):
                once = _hash(_wire([r["action"], r["head"]]))
            elif r["action"] == "approve":
                once = _hash(_wire([r[k] for k in ("runId", "itemId", "attemptId", "action", "gate")]))
            else:
                once = _hash(_wire([r[k] for k in ("runId", "itemId", "attemptId", "action")]))
            reason = ""
            if prior and prior[0] != fingerprint:
                self._conflicted.add(key)
                reason = "request-conflict"
            elif not self._enabled:
                reason = "disabled"
            elif r["policyRevision"] != self._revision:
                reason = "stale-policy"
            elif r["action"] not in self._actions:
                reason = "not-allowed"
            elif r["action"] not in self._effective(active):
                reason = "unavailable"
            elif not _positive(now) or now < self._last_now:
                reason = "invalid-clock"
            else:
                self._last_now = now
                try:
                    reason = _evidence(r, snapshot, now, self._repo, self._branch, principal, self._limits)
                    if not reason and r["action"] == "merge":
                        reason = _lineage_recorded(r, snapshot, principal, self._audit,
                                                   self._journal, self._conflicted, now)
                    if not reason:
                        reason = self._admission_check(r, snapshot)
                    if not reason and r["action"] == "merge":
                        reason = self._merge_readback(r, snapshot, current, now)
                except ValueError:
                    reason = "invalid-evidence"
            if not reason and key in self._conflicted:
                reason = "request-conflict"
            if prior and prior[0] == fingerprint:
                previous = json.loads(prior[1])
                # Never turn a denial into success or replay a prior positive
                # after revocation, clock rollback, expiry or readback drift.
                if not reason or reason == previous["reason"]:
                    return previous
            if not reason and once in self._used:
                reason = "already-considered"
            status = "blocked" if reason else "would_allow"
            reason = reason or "eligible"
            expiry = snapshot.get("expiresAt") if type(snapshot) is dict else None
            audit_id = self._record(
                principal, "request", reason, request=r, status=status,
                observedAt=now if _positive(now) else None,
                expiresAt=expiry if _positive(expiry) else None)
            receipt = dict(r, status=status, reason=reason, auditId=audit_id, executed=False)
            # Replace a positive slot with a terminal denial on drift. A different
            # body cannot overwrite the original binding or resurrect its result.
            if prior is None or prior[0] == fingerprint:
                self._journal[key] = (fingerprint, _wire(receipt))
                if status == "would_allow":
                    self._used.add(once)
                    if r["action"] == "merge":
                        self._used_merge_requests[self._admissions[r["runId"]][0]] = key
            return receipt

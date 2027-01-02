"""Strict consumer for broker-sealed same-pass proof receipts.

This module is a pure verification boundary: it never runs a test, reads an
agent log, issues a receipt, signs with a private key, mutates an AL run, or
stores spent ordinals/artifacts. A production broker owned outside the agent
runs one exact invocation, captures raw output/exit on its own channel, proves
drain and zero tree mutation, and seals the payload with its Ed25519 key. The
caller passes that independently pinned public key and trusted request
metadata; any missing, stale, mismatched, unsigned or extra field fails closed.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

REQUEST_SCHEMA = "al-proof-request.v1"
RECEIPT_SCHEMA = "al-proof-receipt.v1"
CHECK_RECORD_SCHEMA = "al-proof-check-record.v1"
KINDS = ("blood-test", "pytest")
_MAX = 2**53 - 1
_LIMIT = 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_HEX40 = re.compile(r"^[a-f0-9]{40}$")
_HEX64 = re.compile(r"^[a-f0-9]{64}$")
_HEX128 = re.compile(r"^[a-f0-9]{128}$")
_ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_PRINT = re.compile(r"^[\x20-\x7e]{1,1024}$")
_PATH = re.compile(r"^[\x20-\x7e]{1,512}$")

_REQUEST_FIELDS = (
    "schema kind run_id attempt base head tree command_definition_digest argv env "
    "required_results artifacts authority_scope ordinal"
).split()
_PAYLOAD_FIELDS = (
    "schema kind run_id attempt base head tree origin ordinal authority_scope "
    "command_definition_digest argv env required_results results artifacts started_at "
    "ended_at verified_executor blood_version blood_binary_digest raw_output_digest "
    "raw_output_bytes raw_exit drain_verified zero_mutation"
).split()
_RESULT_FIELDS = (
    "name path cases ran picked executed passed cached failed skipped refused omitted"
).split()
_REQUEST_ARTIFACT_FIELDS = "name sha256".split()
_RECEIPT_ARTIFACT_FIELDS = "name sha256 bytes".split()
_COUNTS = "cases ran picked executed passed cached failed skipped refused omitted".split()


class ProofRejected(ValueError):
    """The receipt is not an admissible same-pass proof."""


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ProofRejected("duplicate-key")
    return out


def _constant(_: str) -> None:
    raise ProofRejected("non-finite-number")


def canonical(value: Any) -> str:
    """Canonical JSON used for signatures and receipt identity."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProofRejected("non-canonical-value") from exc


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _int(value: Any, *, positive: bool = False) -> bool:
    return type(value) is int and 0 <= value <= _MAX and (not positive or value > 0)


def _git_sha(value: Any) -> bool:
    return type(value) is str and bool(_HEX40.fullmatch(value)) and value != "0" * 40


def _hash(value: Any) -> bool:
    return type(value) is str and bool(_HEX64.fullmatch(value)) and value != "0" * 64


def _id(value: Any) -> bool:
    return type(value) is str and bool(_ID.fullmatch(value))


def _print(value: Any) -> bool:
    return type(value) is str and bool(_PRINT.fullmatch(value))


def _exact(value: Any, fields: list[str]) -> None:
    if type(value) is not dict or set(value) != set(fields):
        raise ProofRejected("fields")


def _argv(value: Any) -> bool:
    return (type(value) is list and 1 <= len(value) <= 128
            and all(_print(item) for item in value))


def _env(value: Any) -> bool:
    return (type(value) is dict and 1 <= len(value) <= 64
            and all(type(k) is str and bool(_ENV_KEY.fullmatch(k)) and _print(v)
                    for k, v in value.items()))


def _results(value: Any) -> bool:
    return (type(value) is list and 1 <= len(value) <= 128
            and all(_print(item) for item in value) and len(set(value)) == len(value))


def _request_artifacts(value: Any) -> bool:
    if type(value) is not list or len(value) > 64:
        return False
    names: set[str] = set()
    for row in value:
        if type(row) is not dict or set(row) != set(_REQUEST_ARTIFACT_FIELDS):
            return False
        if not _print(row["name"]) or not _hash(row["sha256"]) or row["name"] in names:
            return False
        names.add(row["name"])
    return True


def validate_request(request: Any) -> dict[str, Any]:
    """Validate trusted request metadata supplied by the host/AL writer."""
    _exact(request, _REQUEST_FIELDS)
    if request["schema"] != REQUEST_SCHEMA or request["kind"] not in KINDS:
        raise ProofRejected("request-schema")
    if (not _id(request["run_id"]) or request["attempt"] != 1
            or not all(_git_sha(request[k]) for k in ("base", "head", "tree"))
            or not _hash(request["command_definition_digest"])
            or not _argv(request["argv"]) or not _env(request["env"])
            or not _results(request["required_results"])
            or not _request_artifacts(request["artifacts"])
            or not _id(request["authority_scope"]) or not _int(request["ordinal"], positive=True)):
        raise ProofRejected("request-value")
    if request["kind"] == "blood-test" and request["env"].get("BLOOD_NO_VERDICT_CACHE") != "1":
        raise ProofRejected("blood-cache-bypass-required")
    return dict(request)


def _receipt_artifacts(value: Any, expected: list[dict[str, str]]) -> bool:
    if type(value) is not list or len(value) != len(expected):
        return False
    seen: set[str] = set()
    for row, wanted in zip(value, expected):
        if type(row) is not dict or set(row) != set(_RECEIPT_ARTIFACT_FIELDS):
            return False
        if (not _print(row["name"]) or not _hash(row["sha256"])
                or not _int(row["bytes"], positive=True)
                or row["name"] != wanted["name"] or row["sha256"] != wanted["sha256"]
                or row["name"] in seen):
            return False
        seen.add(row["name"])
    return True


def _verified_results(value: Any, required: list[str]) -> bool:
    if type(value) is not list or len(value) != len(required):
        return False
    names = set(required)
    seen: set[str] = set()
    for row in value:
        _exact(row, _RESULT_FIELDS)
        name = row["name"]
        if (type(name) is not str or name not in names or name in seen
                or type(row["path"]) is not str or not _PATH.fullmatch(row["path"])):
            return False
        if any(not _int(row[k]) for k in _COUNTS):
            return False
        # Exact per-name defaults, no cache/skip/refusal/omission/failure, and
        # every selected case must actually execute and pass in this invocation.
        if (row["cases"] <= 0 or row["ran"] != row["cases"]
                or row["executed"] != row["picked"] or row["picked"] != row["passed"]
                or row["passed"] <= 0 or row["picked"] > row["cases"]
                or any(row[k] != 0 for k in ("cached", "failed", "skipped", "refused", "omitted"))):
            return False
        seen.add(name)
    return seen == names


def verify_receipt(request: Any, raw: bytes, public_key: bytes) -> dict[str, Any]:
    """Verify one canonical broker-signed receipt against exact trusted request."""
    req = validate_request(request)
    if type(raw) is not bytes or not 0 < len(raw) <= _LIMIT:
        raise ProofRejected("receipt-size")
    if type(public_key) is not bytes or len(public_key) != 32:
        raise ProofRejected("public-key")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise ProofRejected("cryptography-unavailable") from exc
    try:
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProofRejected("receipt-json") from exc
    _exact(envelope, ["payload", "signature"])
    payload, signature = envelope["payload"], envelope["signature"]
    if type(signature) is not str or not _HEX128.fullmatch(signature):
        raise ProofRejected("signature-format")
    if raw != canonical(envelope).encode("utf-8"):
        raise ProofRejected("receipt-not-canonical")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(bytes.fromhex(signature), canonical(payload).encode("utf-8"))
    except (InvalidSignature, ValueError) as exc:
        raise ProofRejected("signature-invalid") from exc
    _exact(payload, _PAYLOAD_FIELDS)
    if payload["schema"] != RECEIPT_SCHEMA:
        raise ProofRejected("receipt-schema")
    for key in ("kind", "run_id", "attempt", "base", "head", "tree", "ordinal",
                "authority_scope", "command_definition_digest", "argv", "env", "required_results"):
        if payload[key] != req[key]:
            raise ProofRejected("request-binding:" + key)
    if payload["origin"] != "broker" or not _id(payload["verified_executor"]):
        raise ProofRejected("origin")
    if not _hash(payload["raw_output_digest"]) or not _int(payload["raw_output_bytes"], positive=True):
        raise ProofRejected("raw-capture")
    if type(payload["raw_exit"]) is not int or payload["raw_exit"] != 0:
        raise ProofRejected("raw-exit")
    if (not _int(payload["started_at"], positive=True) or not _int(payload["ended_at"], positive=True)
            or payload["started_at"] > payload["ended_at"]):
        raise ProofRejected("timestamps")
    if payload["drain_verified"] is not True or payload["zero_mutation"] is not True:
        raise ProofRejected("drain-or-mutation")
    if not _verified_results(payload["results"], req["required_results"]):
        raise ProofRejected("results")
    if not _receipt_artifacts(payload["artifacts"], req["artifacts"]):
        raise ProofRejected("artifacts")
    if req["kind"] == "blood-test":
        if (not _print(payload["blood_version"]) or not _hash(payload["blood_binary_digest"])):
            raise ProofRejected("blood-binary")
    elif payload["blood_version"] != "" or payload["blood_binary_digest"] != "":
        raise ProofRejected("unexpected-blood-fields")
    return json.loads(canonical(payload))


def check_record(request: Any, raw: bytes, public_key: bytes) -> dict[str, Any]:
    """Return an immutable-consumer record bound to the exact receipt bytes."""
    req = validate_request(request)
    payload = verify_receipt(req, raw, public_key)
    return {
        "schema": CHECK_RECORD_SCHEMA,
        "kind": payload["kind"],
        "run_id": payload["run_id"],
        "attempt": payload["attempt"],
        "base": payload["base"],
        "head": payload["head"],
        "tree": payload["tree"],
        "ordinal": payload["ordinal"],
        "authority_scope": payload["authority_scope"],
        "command_definition_digest": payload["command_definition_digest"],
        "argv": payload["argv"],
        "env": payload["env"],
        "required_results": payload["required_results"],
        "results": payload["results"],
        "artifacts": payload["artifacts"],
        "raw_output_digest": payload["raw_output_digest"],
        "raw_output_bytes": payload["raw_output_bytes"],
        "raw_exit": 0,
        "blood_version": payload["blood_version"],
        "blood_binary_digest": payload["blood_binary_digest"],
        "receipt_sha256": _sha256(raw),
    }

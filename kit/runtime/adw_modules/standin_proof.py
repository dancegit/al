"""Fail-closed consumer for the broker-sealed Blood proof receipt (v1).

Verifies the actual receipt emitted by BLOOD's broker-side provider
(`blood-proof-receipt/v1`, signed over canonical payload excluding `signature`)
against trusted request metadata, pinned Ed25519 public key and pinned binary
version/hash. It maps the receipt's AL-compatible terminal report
`{runner, exit, complete, cases}` for the AL evidence/checkreceipt consumer.

This module never runs Blood/pytest, never reads agent logs, never signs, and
never mutates AL state. Broker dispatch, claim policy, raw-file custody and
operator authority remain outside this pure verification boundary. C1/C3/C4
pytest broker capture is a separate provider and is not claimed here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

REQUEST_SCHEMA = "blood-proof-request/v1"
RECEIPT_SCHEMA = "blood-proof-receipt/v1"
CHECK_RECORD_SCHEMA = "al-blood-check-record/v1"
_MAX_RECEIPT = 8 * 1024 * 1024
_HEX40_64 = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_HEX64 = re.compile(r"^[a-f0-9]{64}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_HEX128 = re.compile(r"^[a-f0-9]{128}$")
_PRINT = re.compile(r"^[\x20-\x7e]{1,1024}$")

_REQUEST_KEYS = {
    "schema", "runId", "attempt", "head", "tree", "scopeDigest",
    "declaredCommand", "requiredTests",
}
_RECEIPT_KEYS = {
    "schema", "origin", "verified", "broker", "runId", "attempt", "ordinal",
    "requestDigest", "scopeDigest", "definitionDigest", "declaredCommand",
    "command", "toolchain", "repository", "invocation", "rawExit", "raw",
    "requiredTests", "cases", "results", "counts", "validation", "terminal",
    "drain", "signature",
}
_VALIDATION_TRUE = {
    "exitZero", "ok", "requiredPresent", "unique", "zeroCache", "zeroFailed",
    "zeroSkipped", "zeroRefused", "zeroOmitted", "zeroExclusions",
    "binaryUnchanged", "treeUnchanged", "cleanBefore", "cleanAfter",
    "groupDrained", "notTimedOut", "noSurvivors",
}
_DRAIN_KEYS = {"method", "timedOut", "survivorsFound", "termSent", "killSent", "groupGone"}
_COUNT_KEYS = {"picked", "executed", "passed", "cached", "failed", "skipped",
               "refused", "omitted", "listed", "choices"}
_RESULT_KEYS = {"id", "status", "path", "cases", "ran", "stop", "engine", "seed", "cached", "refused"}
_COMMAND_KEYS = {"declared", "runner", "executable", "args", "cwd", "packageSubdir",
                 "env", "bloodVersion", "timeoutSeconds"}


class ProofRejected(ValueError):
    """The receipt is not an admissible broker-sealed proof."""


def _reject(message: str) -> None:
    raise ProofRejected(message)


def _duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            _reject("duplicate-key")
        out[key] = value
    return out


def _nonfinite(token: str) -> None:
    _reject("non-finite-number")


def canonical_bytes(value: Any) -> bytes:
    """Provider-compatible canonical JSON bytes."""
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProofRejected("non-canonical-value") from exc


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _int(value: Any, *, positive: bool = False, limit: int = 2**53 - 1) -> bool:
    return type(value) is int and 0 <= value <= limit and (not positive or value > 0)


def _hex64(value: Any) -> bool:
    return type(value) is str and bool(_HEX64.fullmatch(value))


def _print(value: Any, limit: int = 1024) -> bool:
    return type(value) is str and len(value) <= limit and bool(_PRINT.fullmatch(value))


def _abs_path(value: Any) -> bool:
    return _print(value, 4096) and os.path.isabs(value)


def _exact(value: Any, keys: set[str], label: str) -> None:
    if type(value) is not dict or set(value) != keys:
        _reject(label + "-fields")


def validate_request(request: Any) -> dict[str, Any]:
    """Validate the closed Blood request supplied by the trusted broker/AL writer."""
    _exact(request, _REQUEST_KEYS, "request")
    if request["schema"] != REQUEST_SCHEMA:
        _reject("request-schema")
    if (type(request["runId"]) is not str or not _RUN_ID.fullmatch(request["runId"])
            or type(request["attempt"]) is not int or request["attempt"] != 1
            or type(request["head"]) is not str or not _HEX40_64.fullmatch(request["head"])
            or type(request["tree"]) is not str or not _HEX40_64.fullmatch(request["tree"])
            or not _hex64(request["scopeDigest"])
            or request["declaredCommand"] != "blood-test"):
        _reject("request-value")
    tests = request["requiredTests"]
    if (type(tests) is not list or not tests or len(tests) > 4096
            or not all(_print(name, 1024) and name.strip() == name for name in tests)
            or len(set(tests)) != len(tests)):
        _reject("request-required-tests")
    return dict(request)


def request_digest(request: dict[str, Any]) -> str:
    return _sha(canonical_bytes(request))


def _load_key(public_key: bytes) -> tuple[Any, str]:
    if type(public_key) is not bytes or not public_key or len(public_key) > 4096:
        _reject("public-key")
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        if len(public_key) == 32:
            key = Ed25519PublicKey.from_public_bytes(public_key)
        elif public_key.startswith(b"-----BEGIN PUBLIC KEY-----"):
            key = serialization.load_pem_public_key(public_key)
        else:
            key = serialization.load_der_public_key(public_key)
        if not isinstance(key, Ed25519PublicKey):
            _reject("public-key-type")
        spki = key.public_bytes(serialization.Encoding.DER,
                                serialization.PublicFormat.SubjectPublicKeyInfo)
    except ProofRejected:
        raise
    except Exception as exc:
        raise ProofRejected("public-key-invalid") from exc
    return key, "sha256:" + _sha(spki)


def public_key_id(public_key: bytes) -> str:
    """Pinned key id matching the provider's `signature.keyId`."""
    return _load_key(public_key)[1]


def _verify_signature(receipt: dict[str, Any], public_key: bytes) -> None:
    _exact(receipt["signature"], {"alg", "keyId", "payloadSha256", "value"}, "signature")
    signature = receipt["signature"]
    key, key_id = _load_key(public_key)
    if signature["alg"] != "ed25519" or signature["keyId"] != key_id:
        _reject("signature-key")
    value = signature["value"]
    if type(value) is not str or not _HEX128.fullmatch(value):
        _reject("signature-format")
    if not _hex64(signature["payloadSha256"]):
        _reject("signature-payload-digest")
    payload = {k: v for k, v in receipt.items() if k != "signature"}
    payload_bytes = canonical_bytes(payload)
    if _sha(payload_bytes) != signature["payloadSha256"]:
        _reject("payload-digest")
    try:
        from cryptography.exceptions import InvalidSignature
        key.verify(bytes.fromhex(value), payload_bytes)
    except (InvalidSignature, ValueError) as exc:
        raise ProofRejected("signature-invalid") from exc


def _validate_command(receipt: dict[str, Any], *, expected_version: str,
                      expected_binary: str) -> None:
    command = receipt["command"]
    _exact(command, _COMMAND_KEYS, "command")
    if (command["declared"] != "blood-test" or command["runner"] != "blood"
            or not _abs_path(command["executable"])
            or command["args"] != ["--json", "test", "--offline"]
            or not _abs_path(command["cwd"])
            or not _print(command["packageSubdir"], 256)
            or command["packageSubdir"].startswith("/")
            or ".." in command["packageSubdir"].split("/")
            or command["env"] != {"BLOOD_NO_VERDICT_CACHE": "1", "BLOOD_OFFLINE": "1",
                                  "BLOOD_PKG_CACHE": "preprovisioned-private-copy"}
            or command["bloodVersion"] != expected_version
            or not _int(command["timeoutSeconds"], positive=True, limit=86400)
            or receipt["definitionDigest"] != _sha(canonical_bytes(command))):
        _reject("command-binding")
    tool = receipt["toolchain"]
    _exact(tool, {"version", "binaryPath", "binaryBytes", "binarySha256",
                  "binarySha256After", "archiveSha256"}, "toolchain")
    if (tool["version"] != expected_version
            or tool["binaryPath"] != command["executable"]
            or not _int(tool["binaryBytes"], positive=True)
            or tool["binarySha256"] != expected_binary
            or tool["binarySha256After"] != expected_binary
            or not (tool["archiveSha256"] is None or _hex64(tool["archiveSha256"]))):
        _reject("toolchain-binding")


def _validate_repository(receipt: dict[str, Any], request: dict[str, Any]) -> None:
    repo = receipt["repository"]
    _exact(repo, {"worktree", "packageSubdir", "headBefore", "treeBefore",
                  "headAfter", "treeAfter", "statusBefore", "statusAfter",
                  "unchanged"}, "repository")
    subdir = repo["packageSubdir"]
    if (not _abs_path(repo["worktree"])
            or os.path.normpath(repo["worktree"]) != repo["worktree"]
            or not _print(subdir, 256) or subdir.startswith("/")
            or os.path.normpath(subdir) != subdir or subdir in ("", ".")
            or ".." in subdir.split("/")
            or subdir != receipt["command"]["packageSubdir"]
            or os.path.normpath(os.path.join(repo["worktree"], subdir))
               != os.path.normpath(receipt["command"]["cwd"])):
        _reject("repository-binding")
    if (repo["headBefore"] != request["head"] or repo["headAfter"] != request["head"]
            or repo["treeBefore"] != request["tree"] or repo["treeAfter"] != request["tree"]
            or repo["statusBefore"] != "" or repo["statusAfter"] != ""
            or repo["unchanged"] is not True):
        _reject("repository-binding")


def _validate_invocation(receipt: dict[str, Any]) -> None:
    inv = receipt["invocation"]
    _exact(inv, {"argv", "cwd", "environment", "startedAt", "endedAt", "durationMs",
                 "exit", "pid", "processGroup"}, "invocation")
    argv = inv["argv"]
    if (type(argv) is not list or len(argv) != 6
            or argv[0] != receipt["command"]["executable"]
            or argv[1] != "--db" or not _abs_path(argv[2])
            or argv[3:] != ["--json", "test", "--offline"]
            or inv["cwd"] != receipt["command"]["cwd"]
            or type(inv["environment"]) is not dict
            or inv["environment"].get("BLOOD_NO_VERDICT_CACHE") != "1"
            or inv["environment"].get("BLOOD_OFFLINE") != "1"
            or not _abs_path(inv["environment"].get("BLOOD_PKG_CACHE"))
            or not _abs_path(inv["environment"].get("TMPDIR"))
            or not all(type(k) is str and type(v) is str and _print(v, 4096)
                       for k, v in inv["environment"].items())
            or not _print(inv["startedAt"], 128) or not _print(inv["endedAt"], 128)
            or not _int(inv["durationMs"], limit=86400000)
            or type(inv["exit"]) is not int or inv["exit"] != 0
            or not _int(inv["pid"], positive=True, limit=2**32)
            or not _int(inv["processGroup"], positive=True, limit=2**32)
            or inv["processGroup"] != inv["pid"]):
        _reject("invocation-binding")


def _validate_results(receipt: dict[str, Any], request: dict[str, Any]) -> None:
    cases, results, counts = receipt["cases"], receipt["results"], receipt["counts"]
    if (type(cases) is not list or not cases or len(cases) > 4096
            or type(results) is not list or len(results) != len(cases)):
        _reject("cases-shape")
    _exact(counts, _COUNT_KEYS, "counts")
    if not all(_int(counts[k]) for k in _COUNT_KEYS):
        _reject("counts-value")
    if (counts["picked"] <= 0 or counts["picked"] != len(cases)
            or counts["passed"] != counts["picked"]
            or counts["executed"] != counts["picked"]
            or counts["choices"] != len(cases)
            or any(counts[k] != 0 for k in ("cached", "failed", "skipped", "refused", "omitted"))):
        _reject("counts-validation")
    ids: list[str] = []
    for case in cases:
        _exact(case, {"id", "status"}, "case")
        if type(case["id"]) is not str or not _print(case["id"]) or case["status"] != "passed":
            _reject("case-value")
        ids.append(case["id"])
    if len(ids) != len(set(ids)):
        _reject("duplicate-case")
    required = request["requiredTests"]
    if any(name not in ids for name in required):
        _reject("required-test-missing")
    for row, case in zip(results, cases):
        _exact(row, _RESULT_KEYS, "result")
        if (row["id"] != case["id"] or row["status"] != "passed"
                or not _print(row["path"], 1024) or not _int(row["cases"], positive=True)
                or not _int(row["ran"], positive=True) or row["ran"] != row["cases"]
                or row["stop"] != "Complete"
                or not _print(row["engine"], 128)
                or not (row["seed"] is None or _int(row["seed"]))
                or row["cached"] is not False or row["refused"] is not False):
            _reject("result-binding")
    terminal = receipt["terminal"]
    _exact(terminal, {"runner", "exit", "complete", "cases"}, "terminal")
    if (terminal["runner"] != "blood-" + receipt["toolchain"]["version"]
            or type(terminal["exit"]) is not int or terminal["exit"] != 0
            or terminal["complete"] is not True or terminal["cases"] != cases):
        _reject("terminal-report")


def _validate_raw(receipt: dict[str, Any], raw_stdout: bytes | None,
                  raw_stderr: bytes | None) -> None:
    raw = receipt["raw"]
    _exact(raw, {"stdoutPath", "stdoutBytes", "stdoutSha256",
                 "stderrPath", "stderrBytes", "stderrSha256"}, "raw")
    if (not _abs_path(raw["stdoutPath"]) or not _abs_path(raw["stderrPath"])
            or not _int(raw["stdoutBytes"], positive=True)
            or not _int(raw["stderrBytes"]) or not _hex64(raw["stdoutSha256"])
            or not _hex64(raw["stderrSha256"])):
        _reject("raw-binding")
    for data, size, digest, label in ((raw_stdout, raw["stdoutBytes"], raw["stdoutSha256"], "stdout"),
                                      (raw_stderr, raw["stderrBytes"], raw["stderrSha256"], "stderr")):
        if data is not None:
            if type(data) is not bytes or len(data) != size or _sha(data) != digest:
                _reject("raw-" + label)


def verify_blood_receipt(request: Any, raw: bytes, public_key: bytes, *,
                         expected_blood_version: str,
                         expected_blood_binary_sha256: str,
                         raw_stdout: bytes | None = None,
                         raw_stderr: bytes | None = None) -> dict[str, Any]:
    """Verify one canonical broker Blood receipt and all trusted bindings."""
    req = validate_request(request)
    if (not _print(expected_blood_version, 128) or not _hex64(expected_blood_binary_sha256)):
        _reject("trusted-toolchain-pin")
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_RECEIPT:
        _reject("receipt-size")
    try:
        receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=_duplicates,
                             parse_constant=_nonfinite)
    except ProofRejected:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProofRejected("receipt-json") from exc
    if type(receipt) is not dict:
        _reject("receipt-object")
    if raw not in (canonical_bytes(receipt), canonical_bytes(receipt) + b"\n"):
        _reject("receipt-not-canonical")
    _exact(receipt, _RECEIPT_KEYS, "receipt")
    _verify_signature(receipt, public_key)
    if (receipt["schema"] != RECEIPT_SCHEMA or receipt["origin"] != "broker"
            or receipt["verified"] is not True
            or receipt["declaredCommand"] != "blood-test"):
        _reject("receipt-schema")
    _exact(receipt["broker"], {"id", "provider"}, "broker")
    if (not _print(receipt["broker"]["id"], 256)
            or receipt["broker"]["provider"] != "blood-proof-provider/1"):
        _reject("broker-identity")
    if (type(receipt["runId"]) is not str or receipt["runId"] != req["runId"]
            or type(receipt["attempt"]) is not int or receipt["attempt"] != req["attempt"]
            or not _int(receipt["ordinal"], positive=True)
            or receipt["scopeDigest"] != req["scopeDigest"]
            or receipt["requiredTests"] != req["requiredTests"]
            or receipt["requestDigest"] != request_digest(req)):
        _reject("request-binding")
    _exact(receipt["validation"], _VALIDATION_TRUE, "validation")
    if any(receipt["validation"][key] is not True for key in _VALIDATION_TRUE):
        _reject("validation-failed")
    _exact(receipt["drain"], _DRAIN_KEYS, "drain")
    drain = receipt["drain"]
    if (drain["method"] != "process-group" or drain["timedOut"] is not False
            or drain["survivorsFound"] is not False or drain["groupGone"] is not True
            or type(drain["termSent"]) is not bool or type(drain["killSent"]) is not bool):
        _reject("drain-failed")
    if type(receipt["rawExit"]) is not int or receipt["rawExit"] != 0:
        _reject("raw-exit")
    _validate_command(receipt, expected_version=expected_blood_version,
                      expected_binary=expected_blood_binary_sha256)
    _validate_repository(receipt, req)
    _validate_invocation(receipt)
    _validate_results(receipt, req)
    _validate_raw(receipt, raw_stdout, raw_stderr)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_duplicates)


def check_record(request: Any, raw: bytes, public_key: bytes, *,
                 expected_blood_version: str, expected_blood_binary_sha256: str,
                 raw_stdout: bytes | None = None,
                 raw_stderr: bytes | None = None) -> dict[str, Any]:
    """Map verified Blood receipt to AL checkreceipt/terminal evidence record."""
    receipt = verify_blood_receipt(
        request, raw, public_key, expected_blood_version=expected_blood_version,
        expected_blood_binary_sha256=expected_blood_binary_sha256,
        raw_stdout=raw_stdout, raw_stderr=raw_stderr)
    return {
        "schema": CHECK_RECORD_SCHEMA,
        "runner": receipt["terminal"]["runner"],
        "exit": receipt["terminal"]["exit"],
        "complete": receipt["terminal"]["complete"],
        "cases": receipt["cases"],
        "terminal": receipt["terminal"],
        "runId": receipt["runId"],
        "attempt": receipt["attempt"],
        "ordinal": receipt["ordinal"],
        "head": receipt["repository"]["headBefore"],
        "tree": receipt["repository"]["treeBefore"],
        "scopeDigest": receipt["scopeDigest"],
        "requestDigest": receipt["requestDigest"],
        "definitionDigest": receipt["definitionDigest"],
        "requiredTests": receipt["requiredTests"],
        "results": receipt["results"],
        "counts": receipt["counts"],
        "raw": receipt["raw"],
        "toolchain": receipt["toolchain"],
        "drain": receipt["drain"],
        "receiptSha256": _sha(raw),
    }

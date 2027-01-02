"""Private synthetic dry-run ledger, POSIX only. No transport or effect capability.

This adapter wraps standin_policy v3. Each host-defined scope has one privately
owned state directory and a separate trusted witness directory. The host must
independently retain the exact reference, witness, and secret; never recover
them from a caller. The witness is a model of independent monotonic custody,
NOT protection against simultaneous rollback of both stores. Unexpected loss,
drift or interruption quarantines the scope: no automatic repair or re-creation.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import secrets
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import standin_policy as p

_LIMIT = 1024 * 1024
_FORMAT = "al-dry-ledger-1"
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


class Unavailable(RuntimeError):
    """No authoritative outcome. Never retry a write based on this error."""


class UncertainCommit(Unavailable):
    """A fully written pair may exist; require independent reconciliation."""


# Last-resort process fence only. It cannot replace independent host custody
# if BOTH filesystems fail to persist a quarantine marker.
_unfenced = set()


def _check(condition):
    if not condition:
        raise Unavailable("state-unavailable")


@dataclass(frozen=True)
class Reference:
    data: Path
    witness: Path
    data_id: tuple[int, int]
    witness_id: tuple[int, int]
    store_id: str


def _identity(fd):
    info = os.fstat(fd)
    _check(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)
    return (info.st_dev, info.st_ino)


@contextmanager
def _directory(path):
    _check(path.is_absolute() and path.resolve(strict=True) == path)
    fd = os.open(path, _DIRECTORY)
    try:
        _identity(fd)
        yield fd
    finally:
        os.close(fd)


def _encode(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                     separators=(",", ":")).encode()
    _check(0 < len(raw) <= _LIMIT)
    return raw


def _read(fd, name, maximum):
    source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(source, "rb") as stream:
        _identity(source)
        st = os.fstat(source)
        _check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= maximum)
        value = stream.read(maximum+1)
        _check(len(value) == st.st_size)
        return value


def _write(fd, name, data):
    dest = os.open(name, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    with os.fdopen(dest, "wb") as stream:
        _check(stream.write(data) == len(data))
        stream.flush()
        os.fsync(dest)
    os.fsync(fd)


def _replace(fd, name, data):
    _write(fd, name + ".new", data)
    os.replace(name + ".new", name, src_dir_fd=fd, dst_dir_fd=fd)
    os.fsync(fd)


def _pinned(path, fd, identity):
    _check(_identity(fd) == identity and path.resolve(strict=True) == path
           and os.path.samestat(path.stat(follow_symlinks=False), os.fstat(fd)))


def _check_paths(ref, data, witness):
    _pinned(ref.data, data, ref.data_id)
    _pinned(ref.witness, witness, ref.witness_id)


def _finish(ref, data, witness, raw, head):
    # Both files and directories were synced under the marker. Only clear it
    # after checking the *current* names as well as reading through open FDs.
    _check(_read(data, "state", _LIMIT) == raw and _read(witness, "head", 32) == head)
    _check_paths(ref, data, witness)
    try:
        os.unlink("pending", dir_fd=witness)
        os.fsync(witness)
        _check_paths(ref, data, witness)
    except (OSError, RuntimeError) as exc:
        # Keep the transaction lock through re-fencing. Unlink may have taken
        # effect even on error. Do not retry the operation or undo a denial.
        for fd, name in ((witness, "pending"), (data, "quarantine")):
            try:
                _write(fd, name, b"uncertain-commit")
                break
            except FileExistsError:
                # The original synced pending marker still blocks access.
                if fd == witness:
                    break
            except OSError:
                continue
        else:
            _unfenced.add(ref.store_id)
        raise UncertainCommit("commit-uncertain-reconcile") from exc


def _seal(secret, raw):
    return hmac.digest(secret, _FORMAT.encode() + b"\0" + raw, "sha256")


def _new(path):
    with _directory(path.parent) as parent:
        os.mkdir(path.name, mode=0o700, dir_fd=parent)
        os.fsync(parent)
    with _directory(path) as fd:
        return _identity(fd)


def provision(data: Path, witness: Path, *, key: bytes, bindings: dict,
              trusted_new_scope: bool = False) -> Reference:
    """Host-only synthetic genesis. Both destinations must be new, never open-or-create."""
    _check(trusted_new_scope is True and type(key) is bytes and len(key) == 32)
    _check(data != witness and data.parent != witness.parent)
    _check(data.parent not in witness.parents and witness.parent not in data.parents)
    store_id = secrets.token_hex(32)
    raw = _encode(dict(schema=_FORMAT, store=store_id, bindings=bindings,
                       generation=0, sequence=0, snapshot=None))
    data_id = _new(data)
    witness_id = _new(witness)
    with _directory(data) as d, _directory(witness) as w:
        _check(_identity(d) == data_id and _identity(w) == witness_id)
        _write(d, "state", raw)
        _write(w, "head", _seal(key, raw))
    return Reference(data, witness, data_id, witness_id, store_id)


def bindings(scope, *, operator, watcher, repo, branch, limits, rule, issuer_key):
    """Independent host pins, not inferred from an on-disk database."""
    rule_digest = p._merge_rule(rule, scope, repo, branch)
    _check(type(issuer_key) is bytes and len(issuer_key) == 32 and rule_digest
           and limits.mergeRuleDigest == rule_digest)
    fields = p.standingBindings(scope, operator, watcher, repo, branch, limits, rule_digest)
    return dict(fields, issuer=hashlib.sha256(issuer_key).hexdigest(),
                isolated=limits.singletonChannel, remoteCAS=limits.remoteHeadBaseCAS)


def _snapshot(g):
    slot = g._slot
    _check(slot.revision == g._revision and slot.consumed == g._enrolled
           and g._last_now == slot.high_water)
    return dict(mode=g._mode, revision=g._revision, disabled=slot.disabled_mode,
                enabled=g._enabled, actions=g._actions, enrolled=g._enrolled,
                standing=g._standing_digest if g._enrolled else "",
                watermark=slot.high_water, withdrawn=sorted(slot.withdrawn),
                admissions=g._admissions, revoked=sorted(g._revoked), journal=g._journal,
                spent=sorted(g._used), conflicts=sorted(g._conflicted),
                merges=g._used_merge_requests, audit=g._audit)


def _restore(g, state):
    slot = g._slot
    _check(type(state["enrolled"]) is bool and type(state["enabled"]) is bool)
    _check(type(state["revision"]) is int and 0 <= state["revision"] <= p._MAX
           and type(state["watermark"]) is int and 0 <= state["watermark"] <= p._MAX)
    _check(state["mode"] in ("off", "manual", "custom", "automatic")
           and state["disabled"] in ("off", "manual")
           and state["enabled"] == (state["mode"] in ("custom", "automatic"))
           and p._unique(state["actions"])
           and state["actions"] == [a for a in p.ACTIONS if a in state["actions"]]
           and (state["mode"] != "automatic" or state["actions"] == list(p.ACTIONS))
           and bool(state["actions"]) == state["enabled"]
           and (not state["enabled"] or state["enrolled"])
           and (not state["enrolled"] or state["revision"] > 0))
    _check(state["standing"] == (g._standing_digest if state["enrolled"] else ""))
    _check(not state["enrolled"] or (g._grant is not None and p._hex(state["standing"])))
    slot.revision = g._revision = state["revision"]
    slot.consumed = g._enrolled = state["enrolled"]
    slot.disabled_mode, g._mode, g._enabled = state["disabled"], state["mode"], state["enabled"]
    g._actions = tuple(state["actions"])
    slot.high_water = g._last_now = state["watermark"]
    slot.withdrawn = set(state["withdrawn"])
    g._admissions = state["admissions"]
    for admission, _, event, _ in g._admissions.values():
        _check(admission not in g._admitted_events and event not in g._births)
        g._admitted_events[admission] = event
        g._births.add(event)
    g._revoked, g._journal = set(state["revoked"]), state["journal"]
    g._used, g._conflicted = set(state["spent"]), set(state["conflicts"])
    g._used_merge_requests, g._audit = state["merges"], state["audit"]
    _check(_encode(_snapshot(g)) == _encode(state))
    previous, seen = "0"*64, {}
    for i, line in enumerate(g._audit):
        event = json.loads(line)
        _check(event["index"] == i and event["previous"] == previous and event["executed"] is False
               and event["scope"] == g._scope and p._wire(event) == line)
        previous = p._hash(line)
        seen[previous] = event
    _check(g._revoked <= set(g._admitted_events))
    for run, (key, pins, event, born) in g._admissions.items():
        record = seen[key]
        _check(record["operation"] == "admit" and record["reason"] == "dry-run-only"
               and record["details"] == dict(pins=pins, eventDigest=event, createdAt=born)
               and pins["runId"] == run)
    for request_id, (fingerprint, receipt) in g._journal.items():
        outcome = json.loads(receipt)
        record = seen[outcome["auditId"]]
        request = record["details"]["request"]
        _check(record["operation"] == "request" and request["requestId"] == request_id
               and p._hash(p._wire(request)) == fingerprint
               and outcome == dict(request, auditId=outcome["auditId"], executed=False,
                                   status=record["details"]["status"], reason=record["reason"]))


class DurableDryGuard:
    """Only for an isolated trusted host. Serialize even reads: they can observe expiry."""
    def __init__(self, ref: Reference, *, key: bytes, scope: dict, grant, clock, read_status, **pins):
        _check(type(key) is bytes and len(key) == 32 and type(ref) is Reference)
        self._ref, self._key = ref, key
        self._scope, self._pins = dict(scope), dict(pins)
        self._bindings = bindings(self._scope, **self._pins)
        self._grant, self._clock, self._status = grant, clock, read_status
        self._generation = None
        self._pid = os.getpid()
        self._transaction("open")

    def _guard(self, state):
        # No clock/status callbacks before we have restored the sealed ledger.
        g = p.DryRunGuard(self._scope, ledger=p.EnrollmentLedger(), grant=self._grant, **self._pins)
        if state is not None:
            _restore(g, state)
        g._clock, g._read_status = self._clock, self._status
        return g

    def _open(self, g):
        # Use the same first-claim logic as the dry guard. Provisioning is
        # independently verified; a missing file is never a first enrollment.
        g._begin_epoch(verified_first=True)

    def _transaction(self, operation, *args, **kwargs):
        _check(self._pid == os.getpid() and operation in (
            "open", "readPolicy", "setPolicy", "admitNewRun", "requestAction", "audit"))
        ref = self._ref
        denied = None
        try:
            with _directory(ref.data) as data, _directory(ref.witness) as witness:
                fcntl.flock(witness, fcntl.LOCK_EX)
                _check(ref.store_id not in _unfenced)
                _check_paths(ref, data, witness)
                _check(set(os.listdir(witness)) == {"head"} and set(os.listdir(data)) == {"state"})
                raw = _read(data, "state", _LIMIT)
                _check(hmac.compare_digest(_read(witness, "head", 32), _seal(self._key, raw)))
                row = json.loads(raw.decode("utf-8"), object_pairs_hook=p._unique_pairs)
                _check(_encode(row) == raw and row["schema"] == _FORMAT and row["store"] == ref.store_id)
                _check(_encode(row["bindings"]) == _encode(self._bindings))
                _check(type(row["generation"]) is int and 0 <= row["generation"] <= row["sequence"] < p._MAX)
                _check((row["generation"] == 0) == (row["snapshot"] is None))
                if operation == "open":
                    _check(self._generation is None)
                    row["generation"] += 1
                else:
                    _check(self._generation == row["generation"])
                # Persist the uncertainty fence BEFORE observing any external
                # negative or computing a new decision. Leave it on interruption.
                _write(witness, "pending", b"unresolved")
                g = self._guard(row["snapshot"])
                if operation == "open":
                    self._open(g)
                    result = None
                else:
                    try:
                        result = getattr(g, operation)(*args, **kwargs)
                    except (PermissionError, ValueError) as exc:
                        # Even a denied/invalid request can observe revocation.
                        denied = exc
                row["sequence"] += 1
                row["snapshot"] = _snapshot(g)
                new = _encode(row)
                _check_paths(ref, data, witness)
                _replace(data, "state", new)
                _check_paths(ref, data, witness)
                head = _seal(self._key, new)
                _replace(witness, "head", head)
                _finish(ref, data, witness, new, head)
                self._generation = row["generation"]
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
            raise Unavailable("state-unavailable") from exc
        if denied is not None:
            raise denied
        return result

    def readPolicy(self, scope, *, actor):
        return self._transaction("readPolicy", scope, actor=actor)

    def setPolicy(self, scope, change, *, actor):
        return self._transaction("setPolicy", scope, change, actor=actor)

    def admitNewRun(self, **host):
        return self._transaction("admitNewRun", **host)

    def requestAction(self, scope, request, **host):
        return self._transaction("requestAction", scope, request, **host)

    def audit(self, *, actor):
        return self._transaction("audit", actor=actor)

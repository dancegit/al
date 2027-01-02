"""Private POSIX synthetic restart tests; no real store, credentials or effect port."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from dataclasses import replace
from unittest.mock import patch

from adw_modules import standin_state as state
from test_standin_policy import (ACTIONS, AGENT, LIMITS, NOW, OP, OPERATOR, REPO,
                                 RULE, SCOPE, WORKER, Host, change, policy, sha)


class RestartSafety(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.host = Host()
        self.key = os.urandom(32)
        self.pins = dict(operator=OPERATOR, watcher=WORKER, repo=REPO, branch="main",
                         limits=LIMITS, rule=RULE, issuer_key=self.host.public)
        self.paths = [self.root / name / "scope" for name in ("data", "custody")]
        for path in self.paths:
            path.parent.mkdir(mode=0o700)
        self.ref = state.provision(*self.paths, key=self.key, trusted_new_scope=True,
                                   bindings=state.bindings(SCOPE, **self.pins))

    def open(self, **edits):
        h = self.host
        args = dict(self.pins, key=self.key, scope=SCOPE, grant=h.grant,
                    clock=lambda: h.now, read_status=lambda: h.status)
        args.update(edits)
        return state.DurableDryGuard(self.ref, **args)

    def restart(self, **edits):
        self.host.g = self.open(**edits)
        return self.host

    def audit(self):
        return list(map(json.loads, self.host.g.audit(actor=OP)))

    def test_only_one_automatic_enrollment_and_admission_across_reopens(self):
        h = self.restart().admit()
        r, f, c = h.packet()
        original = h.send(r, f, c)
        self.assertEqual(original["status"], "would_allow")
        self.assertEqual(original["auditId"],
                         "61a115971decf01415d86eb73fcfba83462d0c26b9875f43420ba106a7090a9b")
        log = self.audit()
        for _ in range(3):
            self.restart()
            self.assertEqual(h.read()["policyRevision"], 1)
            self.assertEqual(h.read()["effectiveActions"], ACTIONS)
            self.assertEqual(h.send(r, f, c), original)
            self.assertEqual(self.audit(), log)
        self.assertEqual([x["operation"] for x in log], ["standing", "admit", "request"])
        with self.assertRaises(ValueError):
            h.admit(event=replace(h.birth, createdAt=h.now))
        self.assertEqual(self.restart().send(dict(r, requestId="new"), f, c)["status"], "blocked")

    def test_attributed_human_reserved_approve_persists_and_revokes_across_restart(self):
        h = self.restart().admit()
        r, f, c = h.packet("approve", "publication")
        f["kind"] = {"malformed": True}
        r.update(evidenceDigest=sha(f), requestId="malformed-gate")
        self.assertEqual(h.send(r, f, c)["reason"], "unsupported-disposition")
        self.assertTrue(self.restart().read()["enrolled"])
        sent = []
        for gate in ("ask-human", "publication"):
            r, f, c = h.packet("approve", gate)
            r.update(requestId="approve-" + gate)
            receipt = h.send(r, f, c)
            self.assertEqual(receipt["status"], "would_allow", receipt)
            self.assertIs(receipt["executed"], False)
            sent.append((r, f, c, receipt))
        log = self.audit()
        self.assertEqual(log[-1]["actor"], WORKER)
        self.assertEqual(log[-1]["attribution"], "automated-standin")
        self.assertEqual(log[-1]["details"]["request"]["action"], "approve")
        self.assertEqual(log[-1]["details"]["request"]["gate"], self.audit()[-1]["details"]["request"]["gate"])
        for r, f, c, receipt in sent:
            self.restart()
            self.assertEqual(h.send(r, f, c), receipt)
        self.assertEqual(self.audit(), log)
        h.g.setPolicy(SCOPE, change("off"), actor=OP)
        r, f, c, _ = sent[0]
        self.assertEqual(self.restart().send(dict(r, requestId="after-off"), f, c)["reason"], "disabled")
        self.assertEqual(self.restart().read()["effectiveActions"], [])

    def test_disabled_before_grant_preserved_then_off_survives_restart(self):
        h = self.restart(grant=None)
        self.assertFalse(h.read()["enrolled"])
        h.g.setPolicy(SCOPE, change("manual", 0), actor=OP)
        self.restart()
        self.assertTrue(h.read()["enrolled"])
        self.assertEqual(h.read()["mode"], "manual")
        self.assertEqual(h.read()["policyRevision"], 2)
        h.g.setPolicy(SCOPE, change("off", 2), actor=OP)
        self.assertEqual(self.restart().read()["mode"], "off")
        self.assertEqual(h.read()["effectiveActions"], [])
        self.assertEqual(len([e for e in self.audit() if e["operation"] == "standing"]), 1)

    def test_off_beats_stale_instances_and_prior_eligible_receipts(self):
        h = self.restart().admit()
        r, f, c = h.packet()
        self.assertEqual(h.send(r, f, c)["status"], "would_allow")
        old = h.g
        self.restart()
        h.g.setPolicy(SCOPE, change("off"), actor=OP)
        for invoke in (lambda: old.readPolicy(SCOPE, actor=OP),
                       lambda: old.requestAction(SCOPE, r, actor=AGENT, evidence=f, now=NOW, current=c),
                       lambda: old.setPolicy(SCOPE, change("automatic"), actor=OP)):
            with self.assertRaises(state.Unavailable):
                invoke()
        self.assertEqual(self.restart().send(r, f, c)["reason"], "disabled")
        h.g.setPolicy(SCOPE, change("automatic", 2), actor=OP)
        self.assertEqual(self.restart().send(r, f, c)["reason"], "stale-policy")

    def test_no_positive_revival_after_facts_drift(self):
        h = self.restart().admit()
        for action in ACTIONS:
            r, f, c = h.packet(action)
            r.update(requestId=action)
            self.assertEqual(h.send(r, f, c)["status"], "would_allow")
            drift = self.restart().send(r, dict(f, busy=True), c)
            self.assertEqual(drift["reason"], "evidence-drift")
            self.assertEqual(self.restart().send(r, f, c), drift)

    def test_denial_spent_and_conflict_persist(self):
        h = self.restart().admit()
        r, f, c = h.packet("decide")
        self.assertEqual(h.send(r, None, None)["status"], "blocked")
        self.assertEqual(self.restart().send(r, f, c)["status"], "blocked")
        r = dict(r, requestId="another")
        self.assertEqual(h.send(r, f, c)["status"], "would_allow")
        self.assertEqual(h.send(dict(r, revision=99), f, c)["reason"], "request-conflict")
        self.assertEqual(self.restart().send(r, f, c)["reason"], "request-conflict")
        self.assertEqual(h.send(dict(r, requestId="third"), f, c)["reason"], "already-considered")

    def test_negative_even_on_malformed_request_is_durable(self):
        h = self.restart().admit()
        r, f, c = h.packet()
        with self.assertRaises(ValueError):
            h.send(dict(r, actor=WORKER), dict(f, revoked=True), None)
        self.assertEqual(self.restart().send(r, f, c)["reason"], "spent-or-revoked")
        self.assertTrue(any(e["operation"] == "admission" for e in self.audit()))

    def test_two_independent_negative_sources_are_sticky(self):
        h = self.restart().admit()
        r, f, c = h.packet()
        self.assertEqual(h.send(r, None, replace(c, unrevoked=False, observedAt=NOW-50))["status"], "blocked")
        self.assertEqual(self.restart().send(dict(r, requestId="new"), f, c)["reason"], "spent-or-revoked")
        saved = h.status
        h.status = replace(saved, unrevoked=False)
        self.assertFalse(h.read()["enrolled"])
        h.status = saved
        self.assertFalse(self.restart().read()["enrolled"])

    def test_watermark_and_expiry_precede_outage_even_after_restart(self):
        h = self.restart().admit()
        saved = h.status
        h.status = None
        h.now = NOW + 10
        self.assertFalse(h.read()["enrolled"])
        h.now = NOW + 5
        h.status = replace(saved, observedAt=h.now)
        self.assertFalse(self.restart().read()["enrolled"])
        h.now = NOW + 11
        h.status = replace(saved, observedAt=h.now)
        self.assertTrue(self.restart().read()["enrolled"])
        h.now, h.status = NOW + 100, None
        self.assertFalse(h.read()["enrolled"])
        h.now, h.status = NOW + 12, replace(saved, observedAt=NOW+12)
        self.assertFalse(self.restart().read()["enrolled"])

    def test_reject_stale_snapshot_torn_or_forged_refs(self):
        h = self.restart().admit()
        file = self.ref.data / "state"
        before = file.read_bytes()
        h.g.setPolicy(SCOPE, change("off"), actor=OP)
        after = file.read_bytes()
        for bad in (before, after[:-3], after.replace(b'"mode":"off"', b'"mode":"automatic"')):
            file.write_bytes(bad)
            with self.assertRaises(state.Unavailable):
                self.open()
            with self.assertRaises(state.Unavailable):
                h.read()
        file.write_bytes(after)
        self.assertEqual(self.restart().read()["mode"], "off")
        original = self.ref
        for changes in (dict(store_id="0"*64), dict(witness_id=(1, 1)), dict(data_id=(1, 1))):
            self.ref = replace(original, **changes)
            with self.assertRaises(state.Unavailable):
                self.open()
        self.ref = original

    def test_absence_unsafe_permissions_symlinks_and_wrong_pins_fail_closed(self):
        h = self.restart()
        for patch_args in (dict(scope=dict(SCOPE, dashboard="other")), dict(key=os.urandom(32)),
                           dict(issuer_key=os.urandom(32)), dict(watcher="worker:other"),
                           dict(limits=replace(LIMITS, remoteHeadBaseCAS=False))):
            with self.assertRaises(state.Unavailable):
                self.open(**patch_args)
        for path in (self.ref.data / "state", self.ref.witness / "head"):
            path.chmod(0o644)
            with self.assertRaises(state.Unavailable):
                self.open()
            path.chmod(0o600)
            saved = self.root / "saved"
            path.rename(saved)
            with self.assertRaises(state.Unavailable):
                h.read()
            with self.assertRaises(state.Unavailable):
                self.open()
            self.assertFalse(path.exists())
            path.symlink_to(saved)
            with self.assertRaises(state.Unavailable):
                self.open()
            path.unlink()
            saved.rename(path)
        with self.assertRaises(FileExistsError):
            state.provision(*self.paths, key=self.key, trusted_new_scope=True, bindings={})
        with self.assertRaises(state.Unavailable):
            state.provision(*self.paths, key=self.key, bindings={})
        self.assertTrue(h.read()["enrolled"])

    def test_failed_grant_restore_fences_prior_guard_and_blocks_restart(self):
        h = self.restart()
        with self.assertRaises(state.Unavailable):
            self.open(grant=None)
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            h.read()
        with self.assertRaises(state.Unavailable):
            self.open()

    def test_lost_reply_after_durable_commit_requires_new_cas(self):
        h = self.restart()
        h.g.setPolicy(SCOPE, change("off"), actor=OP)  # discard reply
        self.restart()
        self.assertEqual(h.read()["policyRevision"], 2)
        with self.assertRaises(ValueError):
            h.g.setPolicy(SCOPE, change("automatic", 1), actor=OP)
        self.assertEqual(self.restart().read()["mode"], "off")

    def test_two_writers_same_revision_only_one_commits(self):
        h = self.restart()
        barrier = threading.Barrier(2)
        results = []
        def writer(mode):
            barrier.wait(timeout=2)
            try:
                results.append(h.g.setPolicy(SCOPE, change(mode), actor=OP)["policyRevision"])
            except ValueError:
                results.append("stale")
        workers = [threading.Thread(target=writer, args=(m,)) for m in ("manual", "off")]
        for t in workers:
            t.start()
        for t in workers:
            t.join(timeout=3)
        self.assertCountEqual(results, [2, "stale"])
        self.assertFalse(self.restart().read()["enabled"])

    def test_second_process_reopens_and_fences_old_instance(self):
        h = self.restart().admit()
        old = h.g
        pid = os.fork()
        if pid == 0:
            try:
                with self.assertRaises(state.Unavailable):
                    old.readPolicy(SCOPE, actor=OP)
                new = self.open()
                new.setPolicy(SCOPE, change("off"), actor=OP)
                os._exit(0)
            except BaseException:
                os._exit(72)
        self.assertEqual(os.waitpid(pid, 0)[1], 0)
        with self.assertRaises(state.Unavailable):
            old.setPolicy(SCOPE, change("automatic"), actor=OP)
        self.assertEqual(self.restart().read()["mode"], "off")

    def test_interrupted_after_data_before_head_is_quarantined(self):
        h = self.restart()
        pid = os.fork()
        if pid == 0:
            try:
                guard = self.open()
                replace_file = state._replace
                def interrupt(fd, name, data):
                    replace_file(fd, name, data)
                    if name == "state":
                        os._exit(42)
                with patch.object(state, "_replace", interrupt):
                    guard.setPolicy(SCOPE, change("off"), actor=OP)
            except BaseException:
                pass
            os._exit(73)
        self.assertEqual(os.waitpid(pid, 0)[1], 42 << 8)
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            self.open()
        with self.assertRaises(state.Unavailable):
            h.read()

    def test_interrupted_after_head_before_committed_clear_is_quarantined(self):
        h = self.restart()
        with patch.object(state.os, "unlink", side_effect=OSError("interrupted")):
            with self.assertRaises(state.Unavailable):
                h.g.setPolicy(SCOPE, change("off"), actor=OP)
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            self.restart()

    def test_data_directory_swap_mid_read_never_yields_authority(self):
        h = self.restart().admit()
        def moved():
            self.ref.data.rename(self.root / "moved")
            self.ref.data.mkdir(mode=0o700)
            return h.status
        h.g._status = moved
        with self.assertRaises(state.Unavailable):
            h.send(*h.packet())
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            self.restart()

    def test_stale_witness_and_missing_genesis_cannot_initialize_history(self):
        head = self.ref.witness / "head"
        genesis = head.read_bytes()
        h = self.restart().admit()
        h.g.setPolicy(SCOPE, change("off"), actor=OP)
        head.write_bytes(genesis)
        with self.assertRaises(state.Unavailable):
            self.restart()
        with self.assertRaises(state.Unavailable):
            h.read()
        head.unlink()
        with self.assertRaises(state.Unavailable):
            self.restart()
        self.assertFalse(head.exists())

    def _final_failure(self, *, witness_out=False, both_out=False):
        h = self.restart().admit()
        sync, write = os.fsync, state._write
        hit = []
        def fail_final(fd):
            if (not hit and os.fstat(fd).st_ino == self.ref.witness_id[1]
                    and not (self.ref.witness / "pending").exists()):
                hit.append(True)
                raise OSError("last witness sync failed")
            sync(fd)
        def fail_marker(fd, name, data):
            if hit and (both_out or (witness_out and name == "pending")):
                raise OSError("marker I/O")
            write(fd, name, data)
        with patch.object(state.os, "fsync", fail_final), patch.object(state, "_write", fail_marker):
            with self.assertRaises(state.UncertainCommit):
                h.send(*h.packet())
        self.assertEqual(hit, [True])
        with self.assertRaises(state.Unavailable):
            h.read()
        with self.assertRaises(state.Unavailable):
            self.open()

    def test_final_witness_fsync_failure_restores_pending_before_unlock(self):
        self._final_failure()
        self.assertTrue((self.ref.witness / "pending").exists())

    def test_final_sync_and_witness_outage_use_separate_data_quarantine(self):
        self._final_failure(witness_out=True)
        self.assertTrue((self.ref.data / "quarantine").exists())

    def test_total_marker_outage_stops_this_process_only(self):
        self._final_failure(both_out=True)
        self.assertIn(self.ref.store_id, state._unfenced)

    def _swap_after_replace(self, which, after):
        h = self.restart().admit()
        folder = getattr(self.ref, which)
        saved = self.root / "displaced"
        replace_file = state._replace
        def move(fd, name, value):
            replace_file(fd, name, value)
            if name == after:
                folder.rename(saved)
                folder.mkdir(mode=0o700)
        with patch.object(state, "_replace", move):
            with self.assertRaises(state.Unavailable):
                h.send(*h.packet())
        folder.rmdir()
        saved.rename(folder)
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            self.open()

    def test_swap_data_after_state_before_head(self):
        self._swap_after_replace("data", "state")

    def test_swap_witness_after_state_before_head(self):
        self._swap_after_replace("witness", "state")

    def test_swap_data_after_head_before_clear(self):
        self._swap_after_replace("data", "head")

    def test_swap_after_clear_before_final_sync_does_not_return_positive(self):
        h = self.restart().admit()
        unlink = os.unlink
        saved = self.root / "displaced"
        def move(name, **kwargs):
            unlink(name, **kwargs)
            self.ref.data.rename(saved)
            self.ref.data.mkdir(mode=0o700)
        with patch.object(state.os, "unlink", move):
            with self.assertRaises(state.UncertainCommit):
                h.send(*h.packet())
        self.ref.data.rmdir()
        saved.rename(self.ref.data)
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            self.open()

    def test_one_mib_bound_and_overflow_after_dry_decision_deny(self):
        self.assertEqual(state._LIMIT, 1024 * 1024)
        self.assertEqual(len(state._encode("x" * (state._LIMIT-2))), state._LIMIT)
        with self.assertRaises(state.Unavailable):
            state._encode("x" * (state._LIMIT-1))
        h = self.restart().admit()
        before = (self.ref.data / "state").read_bytes()
        original = state._snapshot
        def filled(g):
            # Grow the actual hash chain with synthetic host records, without
            # lowering the cap or looping through unbounded file transactions.
            if g._journal:
                for _ in range(900):
                    g._record(OPERATOR, "synthetic", "size-check", pad="x"*1000)
            return original(g)
        with patch.object(state, "_snapshot", filled):
            with self.assertRaises(state.Unavailable):
                h.send(*h.packet())
        self.assertEqual((self.ref.data / "state").read_bytes(), before)
        self.assertTrue((self.ref.witness / "pending").exists())
        with self.assertRaises(state.Unavailable):
            self.open()

    def test_io_failure_after_observing_revocation_never_returns_or_restores_grant(self):
        h = self.restart().admit()
        r, f, c = h.packet()
        bad = dict(f, revoked=True)
        with patch.object(state, "_replace", side_effect=OSError("interrupted")):
            with self.assertRaises(state.Unavailable):
                h.send(dict(r, evidenceDigest=sha(bad)), bad, None)
        with self.assertRaises(state.Unavailable):
            h.send(r, f, c)
        with self.assertRaises(state.Unavailable):
            self.restart()


if __name__ == "__main__":
    unittest.main()

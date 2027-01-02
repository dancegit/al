"""Cross-port dry-run fixtures. Not an authenticated context or provider."""
import copy
import hashlib
import json
import unittest
from dataclasses import replace
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from adw_modules import standin_policy as policy

NOW = 1700000000
SCOPE = {"dashboard": "desk", "layer": "demo", "workflow": "zte"}
WORKER = "worker:watcher-a"
OPERATOR = "person:operator-a"
ACTIONS = ["decide", "resume", "publish-pr", "merge", "approve"]


def sha(value):
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def make(action="decide", gate="ask-human"):
    target = dict(SCOPE, runId="a1b2c3d4", revision=7, itemId="item-alpha",
                  attemptId="attempt-alpha", base="a"*40, head="b"*40, tree="c"*40,
                  action=action, policyRevision=1)
    if action == "merge":
        target["pr"] = 42
    if action == "approve":
        target["gate"] = gate
    kinds = {"decide": ("routine-confirmation", "record-only"),
             "resume": ("validated-continuation", "nonshipping-only"),
             "publish-pr": ("release-candidate", "open-pr-only"),
             "merge": ("reviewed-pr", "merge-pr-only"),
             "approve": (gate, "attributed-standin-resolution-only")}
    kind, route = kinds[action]
    facts = dict(target=target, observedAt=NOW-1, expiresAt=NOW+20,
                 repo="demo-repo", branch="main", kind=kind, route=route,
                 itemDigest="1"*64, planDigest="2"*64, proofDigest="3"*64,
                 scopeDigest="4"*64, author="worker:author", attributedPrincipal=WORKER, holds=[],
                 policyAllows=True, personOnly=False, isolatedAttempt=True,
                 evidenceBound=True, namedProof=True, current=True,
                 clean=True, busy=False, reserved=action == "approve", scopeExpansion=False,
                 noLiveOrProtectedWork=True,
                 newScopeRequired=False, bypass=False, force=False,
                 autoMerge=False, protectedRulesSatisfied=True,
                 terminalOnly=True, auditReady=True, revoked=False, reviewRejected=False,
                 requiredChecks=["gate"], checks=[dict(name="gate", status="passed",
                     head=target["head"], tree=target["tree"], base=target["base"],
                     attemptId=target["attemptId"], digest="5"*64)],
                 release=None)
    if action == "merge":
        facts["gateResolutions"] = []
    if action in ("publish-pr", "merge", "approve"):
        facts["release"] = dict(
            repoOptIn=True, atomicHeadBase=True, authorIndependent=True,
            requiredReviewers=1, reviews=[dict(reviewer="person:reviewer", decision="approved",
                base=target["base"], head=target["head"], tree=target["tree"],
                attemptId=target["attemptId"], proofDigest=facts["proofDigest"], pr=target.get("pr"))],
            requiredCI=["ci"], ci=[dict(name="ci", status="passed", head=target["head"],
                tree=target["tree"], base=target["base"], attemptId=target["attemptId"], digest="6"*64, pr=target.get("pr"))],
            duplicate=False, mergeable=action == "merge", draft=False,
            pullRequest=42 if action == "merge" else None,
            prState="open" if action == "merge" else "absent")
    request = dict(target, requestId="request-00000001", evidenceDigest=sha(facts))
    return request, facts

RAW = b'''{
  "schema": "demo.standin-merge.v3",
  "default": "automatic-for-enrolled",
  "unenrolled": "deny",
  "action": "merge",
  "layer": "demo",
  "repository": "demo/example",
  "targetBranch": "main",
  "workflows": ["zte", "blood-zte"],
  "principalSource": "operator-pinned-isolated-watcher",
  "admission": {
    "newRunOnly": true,
    "newPullRequestFromThisRunOnly": true,
    "mode": "automatic-at-creation",
    "immutableRecord": true,
    "pin": ["dashboard", "layer", "workflow", "runId", "principal", "policyRevision", "mergeRuleDigest", "standingPolicyDigest", "runEventDigest"]
  },
  "mergeRuleDigest": "sha256-raw-policy-file-bytes",
  "requireAtAdmissionAndMerge": [
    "authenticated-singleton-watcher", "signed-standing-merge-permission-for-exact-scope",
    "approved-policy-pins-match", "no-revocation-or-holds"
  ],
  "minimumIndependentReviewers": 2,
  "independentAgentReviews": "accepted-unless-person-only",
  "humanReserved": {
    "action": "approve",
    "gates": ["ask-human", "publication"],
    "route": "attributed-standin-resolution-only",
    "attribution": "authenticated-isolated-watcher",
    "neverImpersonatePerson": true,
    "requiresCurrentProofChecksReviewsCI": true
  },
  "requireAtMerge": [
    "unchanged-admission-pins", "current-open-nondraft-pr-from-admitted-run",
    "exact-pr-head-tree-base-attempt-and-evidence", "all-required-independent-approvals",
    "current-passing-review-and-named-proof", "all-mandatory-checks-and-forge-ci-passed",
    "branch-protections-satisfied", "no-protected-or-live-scope",
    "no-person-only-or-unresolved-decisions", "audited-single-use-authorization",
    "guarded-bt-pr-merge-auto", "remote-atomic-expected-head-and-base", "attributed-gate-resolutions-current"
  ],
  "forbid": ["retroactive-admission", "impersonation", "force", "bypass", "implicit-merge", "proof-check-review-ci-waiver"],
  "onMissingUnknownOrDrift": "deny"
}
'''
DIGEST = hashlib.sha256(RAW).hexdigest()
RULE = policy.TrustedRule(RAW, DIGEST)
REPO = "demo/example"
LIMITS = policy.RuntimeLimits(tuple(ACTIONS), ("gate",), ("ci",), 2, True, True, DIGEST)
OP = policy.HostIdentity(OPERATOR, True, **SCOPE)
AGENT = policy.HostIdentity(WORKER, True, True, **SCOPE)


def change(mode, revision=1, actions=()):
    return dict(principal=WORKER, mode=mode, enabled=mode in ("automatic", "custom"),
                actions=ACTIONS[:] if mode == "automatic" else list(actions), policyRevision=revision)


class Host:
    """Synthetic independent issuer, clock, ledger, source and status provider."""
    def __init__(self, scope=SCOPE, limits=LIMITS):
        self.scope = scope
        self.op, self.worker = replace(OP, **scope), replace(AGENT, **scope)
        self.now = NOW-10
        self.limits = limits
        self.ledger = policy.EnrollmentLedger()
        signed = policy.standingBindings(scope, OPERATOR, WORKER, REPO, "main", limits, DIGEST)
        signed.update(issuedAt=NOW-100, expiresAt=NOW+100, grantId="f"*64)
        payload = policy._wire(signed).encode()
        key = Ed25519PrivateKey.generate()
        self.public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.grant = policy.StandingGrant(payload, key.sign(payload))
        self.digest = hashlib.sha256(payload).hexdigest()
        self.status = policy.StandingStatus(self.digest, self.now, True)
        self.birth = policy.RunBirth("a1b2c3d4", "e"*64, self.now, 1, **scope,
                                     repository=REPO, targetBranch="main", principal=WORKER,
                                     mergeRuleDigest=DIGEST, standingPolicyDigest=self.digest,
                                     newRun=True, unheld=True, unrevoked=True)

    def start(self, **edits):
        opts = dict(operator=OPERATOR, watcher=WORKER, repo=REPO, branch="main",
                    limits=self.limits, rule=RULE, grant=self.grant, issuer_key=self.public,
                    ledger=self.ledger, verified_first=True, clock=lambda: self.now,
                    read_status=lambda: self.status)
        opts.update(edits)
        self.g = policy.DryRunGuard(self.scope, **opts)
        return self

    def read(self):
        return self.g.readPolicy(self.scope, actor=self.op)

    def admit(self, **edits):
        opts = dict(watcher=self.worker, scope=self.scope, rule=RULE, event=self.birth, now=self.now)
        opts.update(edits)
        self.key = self.g.admitNewRun(**opts)
        self.now = NOW
        self.status = replace(self.status, observedAt=NOW)
        return self

    def packet(self, action="merge", gate="ask-human"):
        r, f = make(action, gate)
        r.update(self.scope)
        f["target"].update(self.scope)
        f.update(repo=REPO, admissionId=self.key, runEventDigest=self.birth.eventDigest,
                 standingPolicyDigest=self.digest)
        cur = None
        if f["release"] is not None:
            release = f["release"]
            release.update(requiredReviewers=2)
            release["reviews"][0]["reviewer"] = "worker:reviewer-a"
            release["reviews"].append(dict(release["reviews"][0], reviewer="worker:reviewer-b"))
        if action == "merge":
            release.update(mergeRuleDigest=DIGEST, admissionId=self.key)
            cur = policy.MergeReadback(RULE, self.key, self.birth.eventDigest, REPO, "main", 42,
                                       NOW-5, NOW, r["head"], r["base"], r["tree"], r["attemptId"],
                                       newPrFromRun=True, standingValid=True, unheld=True,
                                       unrevoked=True, remoteAtomicHeadBase=True,
                                       guardedHelper=True, noLiveOrProtectedWork=True)
        return dict(r, evidenceDigest=sha(f)), f, cur

    def send(self, r, f, cur):
        return self.g.requestAction(self.scope, r, actor=self.worker, evidence=f, now=self.now, current=cur)


class AutomaticPolicy(unittest.TestCase):
    def assert_blocked(self, result, reason=None):
        self.assertEqual(result["status"], "blocked", result)
        self.assertIs(result["executed"], False)
        if reason:
            self.assertEqual(result["reason"], reason)

    def test_signed_enrollment_defaults_automatic_no_per_run_or_workflow_click(self):
        for workflow in ("zte", "blood-zte"):
            for action in ACTIONS:
                h = Host(dict(SCOPE, workflow=workflow)).start()
                wanted = dict(h.scope, **change("automatic"), effectiveActions=ACTIONS,
                              enrolled=True, inactiveReasons={})
                self.assertEqual(h.read(), wanted)
                r, f, c = h.admit().packet(action)
                self.assertEqual(h.read(), wanted)
                result = h.send(r, f, c)
                self.assertEqual(result["status"], "would_allow", result)
                self.assertIs(result["executed"], False)
                audit = list(map(json.loads, h.g.audit(actor=h.op)))
                self.assertEqual([x["operation"] for x in audit], ["standing", "admit", "request"])
                self.assertEqual(audit[1]["actor"], WORKER)
                self.assertEqual(audit[1]["details"]["pins"]["standingPolicyDigest"], h.digest)
                self.assertEqual(audit[2]["previous"], h.key)
                self.assertEqual(sha(audit[2]), result["auditId"])

    def test_approve_pi_fixture_receipts(self):
        expected = [
            ("ask-human", "f2e42e0741cce2b9006e24130c6999fd659d9e87194d82bcfd861b903f38d91a"),
            ("publication", "30e583ff2012dfb85a6734aafff026c1ab7e029db445c96fa82f2a6fbe96c52c"),
        ]
        for n, (gate, audit) in enumerate(expected, 5):
            h = Host().start().admit()
            r, f, c = h.packet("approve", gate)
            r.update(requestId=f"request-{n:08}")
            self.assertEqual(h.send(r, f, c), dict(r, reason="eligible", auditId=audit,
                                                    executed=False, status="would_allow"))

    def test_exact_pi_fixture_and_denials(self):
        expected = [
            ("eligible", "8faa4a38c95f0acb7a2fca44eab0ee7d2c911ec72325b005309f7c51a137fa71"),
            ("ci-not-current", "5b80628df8f19504a368069616fd0651702370598a79da8e4044825fa55888ee"),
            ("invalid-merge-readback", "7c3974bd92be47d546f34c1306c6dd5a32532cdfbf7c66ff3daedc5e195f6eb5"),
            ("unsafe-or-revoked", "650a1286e74cb065ce95c59f3f348f097c150853204a9be388c95423c50a2284"),
        ]
        for n, (reason, audit) in enumerate(expected, 1):
            h = Host().start().admit()
            r, f, c = h.packet()
            if n == 2:
                f["release"]["ci"][0]["status"] = "failed"
            if n == 3:
                c = replace(c, remoteAtomicHeadBase=False)
            if n == 4:
                f["revoked"], c = True, None
            r.update(evidenceDigest=sha(f), requestId=f"request-{n:08}")
            self.assertEqual(h.send(r, f, c), dict(r, reason=reason, auditId=audit, executed=False,
                                                    status="would_allow" if n == 1 else "blocked"))

    def test_missing_bad_or_cross_scope_grant_denies_and_toggle_cannot_enroll(self):
        other = Host()
        for opts in (dict(grant=None), dict(issuer_key=b""), dict(issuer_key=other.public),
                     dict(ledger=None), dict(verified_first=1), dict(read_status=lambda: None),
                     dict(watcher="worker:other"), dict(operator="person:other"), dict(branch="dev"),
                     dict(repo="other/example"), dict(rule=None), dict(limits=replace(LIMITS, checks=())),
                     dict(grant=replace(other.grant, payload=other.grant.payload+b" "), issuer_key=other.public),
                     dict(clock=lambda: NOW+500), dict(clock=lambda: False)):
            h = Host().start(**opts)
            read = h.g.readPolicy(SCOPE, actor=replace(OP, principal=opts.get("operator", OPERATOR)))
            self.assertFalse(read["enrolled"])
            self.assertEqual(read["effectiveActions"], [])
            with self.assertRaises((ValueError, PermissionError)):
                h.g.setPolicy(SCOPE, change("automatic", 0), actor=OP)
        for k in SCOPE:
            sibling = Host(dict(SCOPE, **{k: "sibling"}))
            sibling.start(grant=other.grant, issuer_key=other.public)
            self.assertFalse(sibling.read()["enrolled"])

    def test_expired_or_missing_status_never_becomes_a_cached_grant(self):
        for status in (None, policy.StandingStatus("d"*64, NOW, True),
                       policy.StandingStatus("d"*64, NOW-1, False)):
            h = Host().start().admit()
            r, f, c = h.packet()
            h.status = status
            self.assertEqual(h.read()["effectiveActions"], [])
            self.assert_blocked(h.send(r, f, c))
        h = Host().start().admit()
        h.now = NOW+100
        h.status = replace(h.status, observedAt=h.now)
        self.assertFalse(h.read()["enrolled"])

    def test_scope_and_sibling_route_bound_before_any_policy_access(self):
        h = Host().start()
        before = h.read()
        for field in SCOPE:
            sibling = dict(SCOPE, **{field: "other"})
            for bad in (replace(OP, **sibling), replace(AGENT, **sibling), policy.HostIdentity(OPERATOR, True)):
                with self.assertRaises(PermissionError):
                    h.g.readPolicy(SCOPE, actor=bad)
                with self.assertRaises(PermissionError):
                    h.g.setPolicy(SCOPE, change("off"), actor=bad)
            with self.assertRaises(PermissionError):
                h.g.setPolicy(sibling, change("manual"), actor=OP)
        self.assertEqual(h.read(), before)

    def test_modes_exact_cas_and_lost_response(self):
        h = Host().start()
        for patch in (dict(actor=WORKER), dict(principal="worker:other"), dict(policyRevision=True),
                      dict(policyRevision=2), dict(standingDigest=h.digest), dict(mode="auto"),
                      dict(actions=ACTIONS[:-1]), dict(mode="manual"), dict(enabled=1),
                      dict(actions=["merge", "merge"], mode="custom"), dict(mode="custom", actions=[]),
                      dict(actions=["merge", "resume"], mode="custom")):
            with self.assertRaises(ValueError):
                h.g.setPolicy(SCOPE, dict(change("automatic"), **patch), actor=OP)
        with self.assertRaises(PermissionError):
            h.g.setPolicy(SCOPE, change("manual"), actor=AGENT)
        result = h.g.setPolicy(SCOPE, change("custom", actions=["decide", "publish-pr"]), actor=OP)
        self.assertEqual(result["effectiveActions"], ["decide", "publish-pr"])
        self.assertEqual(result["inactiveReasons"], {"resume": "not-selected", "merge": "not-selected", "approve": "not-selected"})
        # Simulated lost reply. Unknown, never infer success from the send or repeat it.
        h.g.setPolicy(SCOPE, change("manual", 2), actor=OP)
        read = h.read()
        self.assertEqual(read, dict(SCOPE, **change("manual", 3), enrolled=True, effectiveActions=[],
                                    inactiveReasons={a: "manual" for a in ACTIONS}))
        events = [json.loads(e) for e in h.g.audit(actor=OP)]
        self.assertEqual([e["details"]["nextRevision"] for e in events if e["reason"] == "changed"], [2, 3])
        h.g.setPolicy(SCOPE, change("automatic", read["policyRevision"]), actor=OP)
        self.assertEqual(h.read()["effectiveActions"], ACTIONS)

    def test_repeated_enrollment_cannot_resurrect_off(self):
        h = Host().start().admit()
        r, f, c = h.packet()
        self.assertEqual(h.send(r, f, c)["status"], "would_allow")
        off = h.g.setPolicy(SCOPE, change("off"), actor=OP)
        self.assertFalse(off["enabled"])
        self.assert_blocked(h.send(r, f, c), "disabled")
        h.start()
        self.assertEqual(h.read()["mode"], "off")
        self.assertFalse(h.read()["enrolled"])
        self.assert_blocked(h.send(r, f, c))

    def test_reenable_does_not_inherit_the_old_admission(self):
        h = Host().start().admit()
        r, f, c = h.packet()
        h.g.setPolicy(SCOPE, change("off"), actor=OP)
        h.g.setPolicy(SCOPE, change("automatic", 2), actor=OP)
        self.assert_blocked(h.send(r, f, c), "stale-policy")
        r["policyRevision"] = f["target"]["policyRevision"] = 3
        self.assert_blocked(h.send(dict(r, requestId="new", evidenceDigest=sha(f)), f, c))

    def test_status_revoked_before_bad_evidence_is_sticky(self):
        h = Host().start().admit()
        r, f, c = h.packet()
        saved = h.status
        h.status = replace(saved, observedAt=NOW-30, unrevoked=False)
        self.assert_blocked(h.send(r, None, None))
        h.status = saved
        self.assertFalse(h.read()["enrolled"])
        self.assert_blocked(h.send(dict(r, requestId="fresh"), f, c))

    def test_no_v1_weaker_duplicate_or_drifted_rule(self):
        for raw in (b"", b"[]", b"{"*9000, b"["*3000 + b"]"*3000, b"\xff", RAW[:-4],
                    RAW.replace(b".v3", b".v2"), RAW.replace(b': 2,', b': 1,'),
                    RAW.replace(b'true', b'1'), RAW.replace(b'"zte"', b'"sdlc"'),
                    RAW.replace(b'"main"', b'"live-release"'), RAW.replace(b'"merge"', b'"ship"'),
                    RAW.replace(b'"default":', b'"default":"allow", "default":'),
                    RAW.replace(b'"default":', b'"unknown":true, "default":'),
                    RAW.replace(b'"neverImpersonatePerson": true', b'"neverImpersonatePerson": false'),
                    RAW.replace(b'"gates": ["ask-human", "publication"]', b'"gates": ["protected"]'),
                    RAW.replace(b'"proof-check-review-ci-waiver"', b'"other"')):
            digest = hashlib.sha256(raw).hexdigest()
            self.assertEqual(policy._merge_rule(policy.TrustedRule(raw, digest), SCOPE, REPO, "main"), "")
        for repo in ("a/b/c", "bad/", "../a", "demo/..", "demo//example", "/example"):
            with self.assertRaises(ValueError):
                Host().start(repo=repo)
        for bad in (replace(RULE, raw=RAW+b" "), replace(RULE, approvedSha256="9"*64)):
            self.assertFalse(Host().start(rule=bad).read()["enrolled"])

    def test_closed_wire_and_no_shared_identity(self):
        h = Host().start().admit()
        r, f, c = h.packet()
        for actor in (OP, policy.HostIdentity(), replace(AGENT, isolated=False), replace(AGENT, isolated=1),
                      replace(AGENT, principal="worker:other"), replace(AGENT, workflow="blood-zte")):
            with self.assertRaises(PermissionError):
                h.g.requestAction(SCOPE, r, actor=actor, evidence=f, now=NOW, current=c)
        for key in r:
            with self.assertRaises(ValueError):
                h.send({k: v for k, v in r.items() if k != key}, f, c)
        for bad in ({"principal": WORKER}, {"pr": True}, {"revision": 2**53}, {"requestId": "bad\ud800"},
                    {"actor": AGENT}, {"runId": "abcd"}, {"tree": "0"*40}, {"action": "go"},
                    {"workflow": "sdlc"}, {"attemptId": "*"}, {"policyRevision": False}):
            with self.assertRaises(ValueError):
                h.send(dict(r, **bad), f, c)
        approve, evidence, current = h.packet("approve")
        for bad in ({"gate": "wrong"}, {"gate": "ask-human-review"}, {"gate": True}, {"gate": None},
                    {"pr": 42}, {"gate": "publication", "pr": 42}):
            with self.assertRaises(ValueError):
                h.send(dict(approve, **bad), evidence, current)
        for action in ("decide", "resume", "publish-pr"):
            other, facts, readback = h.packet(action)
            with self.assertRaises(ValueError):
                h.send(dict(other, gate="ask-human"), facts, readback)

    def test_no_old_run_or_duplicate_birth(self):
        for patch in (dict(newRun=False), dict(unheld=False), dict(unrevoked=False), dict(policyRevision=True),
                      dict(createdAt=NOW-11), dict(eventDigest=""), dict(runId="bad"), dict(workflow="blood-zte"),
                      dict(principal="worker:other"), dict(repository="else/example"),
                      dict(targetBranch="live-release"), dict(dashboard="else"), dict(standingPolicyDigest="d"*64),
                      dict(layer="else"), dict(mergeRuleDigest="d"*64)):
            h = Host().start()
            with self.assertRaises(ValueError):
                h.admit(event=replace(h.birth, **patch))
        h = Host().start().admit()
        for patch in (dict(eventDigest="d"*64), dict(runId="a1b2c3d5")):
            with self.assertRaises(ValueError):
                h.admit(event=replace(h.birth, createdAt=NOW, **patch))
        for action in ACTIONS:
            r, f, c = h.packet(action)
            r["runId"] = f["target"]["runId"] = "eeaa3210"
            self.assert_blocked(h.send(dict(r, requestId=action, evidenceDigest=sha(f)), f, c),
                                "missing-admission-or-readback")

    def test_revocation_precedes_simultaneous_stale_time_helper_failure_or_hold(self):
        for flag in ("unrevoked", "standingValid"):
            for failure in ("revoked", "held", "missing", "stale-policy", "bad-request", "helper"):
                h = Host().start().admit()
                r, f, c = h.packet()
                bad = replace(c, observedAt=NOW-30, guardedHelper=False, **{flag: False})
                bad_r, bad_f = copy.deepcopy((r, f))
                if failure == "revoked":
                    bad_f["revoked"] = True
                    bad_r.update(evidenceDigest=sha(bad_f))
                if failure == "held":
                    bad_f["holds"] = ["stop"]
                    bad_r.update(evidenceDigest=sha(bad_f))
                if failure == "missing":
                    bad_f = None
                if failure == "stale-policy":
                    bad_r["policyRevision"] += 1
                if failure == "bad-request":
                    with self.assertRaises(ValueError):
                        h.send(dict(bad_r, actor=WORKER), bad_f, bad)
                else:
                    self.assert_blocked(h.send(bad_r, bad_f, bad))
                self.assert_blocked(h.send(dict(r, requestId="fresh"), f, c), "spent-or-revoked")

    def test_rehashed_bound_revocation_without_current_readback_is_admission_wide(self):
        for action in ACTIONS:
            h = Host().start().admit()
            r, f, c = h.packet(action)
            revoked = dict(f, revoked=True)
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(revoked)), revoked, None), "unsafe-or-revoked")
            self.assert_blocked(h.send(dict(r, requestId="fresh"), f, c), "spent-or-revoked")
            other, good, current = h.packet("merge")
            self.assert_blocked(h.send(dict(other, requestId="second"), good, current), "spent-or-revoked")

    def test_missing_readback_or_unrelated_negative_does_not_forge_revocation(self):
        for patch in (None, dict(admissionId="9"*64), dict(runEventDigest="a"*64)):
            h = Host().start().admit()
            r, f, c = h.packet()
            self.assert_blocked(h.send(r, f, None if patch is None else replace(c, unrevoked=False, **patch)))
            self.assert_blocked(h.send(r, f, c))
            self.assertEqual(h.send(dict(r, requestId="new"), f, c)["status"], "would_allow")

    def test_no_positive_revival_after_evidence_drift_or_request_conflict(self):
        for action in ACTIONS:
            for conflict in (False, True):
                h = Host().start().admit()
                r, f, c = h.packet(action)
                first = h.send(r, f, c)
                self.assertEqual(first["status"], "would_allow")
                self.assertEqual(first, h.send(r, f, c))
                self.assert_blocked(h.send(dict(r, revision=8), f, c) if conflict
                                    else h.send(r, dict(f, busy=True), c))
                self.assert_blocked(h.send(r, f, c))
                self.assert_blocked(h.send(dict(r, requestId="new"), f, c))

    def test_independent_current_merge_attestation_even_on_replay(self):
        for field, value in (("rule", policy.TrustedRule(RAW+b" ", DIGEST)), ("admissionId", "b"*64),
                             ("runEventDigest", "a"*64), ("repository", "other/example"), ("branch", "live-release"),
                             ("createdAt", NOW-10), ("observedAt", NOW-1), ("pr", 43), ("head", "c"*40),
                             ("tree", "b"*40), ("base", "a"*39), ("attemptId", "other"), ("newPrFromRun", False),
                             ("standingValid", False), ("unheld", False), ("unrevoked", False),
                             ("remoteAtomicHeadBase", 1), ("guardedHelper", False), ("noLiveOrProtectedWork", False)):
            h = Host().start().admit()
            r, f, c = h.packet()
            self.assertEqual(h.send(r, f, c)["status"], "would_allow")
            self.assert_blocked(h.send(r, f, replace(c, **{field: value})))
            self.assert_blocked(h.send(r, f, c))

    def test_proof_reviews_ci_person_and_holds_rehashed(self):
        for action in ACTIONS:
            for field, value in (("personOnly", True), ("reviewRejected", True), ("holds", ["pending"]),
                                 ("kind", "requires-human"), ("kind", "review-rejected"), ("kind", "ask-human-review"),
                                 ("observedAt", NOW-61), ("expiresAt", NOW), ("observedAt", NOW+1),
                                 ("auditReady", False), ("author", WORKER), ("newScopeRequired", True),
                                 ("route", "ship"), ("namedProof", False), ("scopeExpansion", True),
                                 ("force", True), ("bypass", True), ("autoMerge", True), ("clean", 1),
                                 ("protectedRulesSatisfied", False), ("repo", "else/example"), ("branch", "other"),
                                 ("policyAllows", False), ("terminalOnly", False), ("evidenceBound", False)):
                h = Host().start().admit()
                r, f, c = h.packet(action)
                f[field] = value
                self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
            h = Host().start().admit()
            r, f, c = h.packet(action)
            f["reserved"] = action != "approve"
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        for action in ("merge", "publish-pr"):
            for mutate in (lambda x: x["reviews"].pop(), lambda x: x.update(requiredReviewers=1),
                           lambda x: x["reviews"][0].update(reviewer="worker:reviewer-b"),
                           lambda x: x["reviews"][0].update(reviewer=WORKER),
                           lambda x: x["reviews"][0].update(pr=12),
                           lambda x: x["reviews"][0].update(decision="rejected"),
                           lambda x: x["ci"][0].update(status="failed"),
                           lambda x: x["ci"][0].update(base="b"*40), lambda x: x.update(duplicate=True),
                           lambda x: x.update(repoOptIn=False), lambda x: x.update(atomicHeadBase=False)):
                h = Host().start().admit()
                r, f, c = h.packet(action)
                mutate(f["release"])
                self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))

    def test_merge_requires_explicit_current_al_applied_gate_resolution_lineage(self):
        def row(r, gate="ask-human", receipt=None, **edits):
            if receipt is None:
                keys = ("dashboard layer workflow runId revision itemId attemptId base head tree policyRevision").split()
                receipt = {k: r[k] for k in keys}
                receipt.update(action="approve", gate=gate, requestId="approve-request-1",
                               evidenceDigest="f"*64, status="would_allow", reason="eligible",
                               auditId="a"*64, executed=False)
            value = dict(gate=gate, principal=WORKER, receipt=receipt,
                         receiptDigest=sha(receipt), observedAt=NOW, expiresAt=NOW+20,
                         appliedBy="al-attributed-resolution-writer",
                         attribution="automated-standin")
            value.update(edits)
            return value
        def prepare(gates=("ask-human",)):
            h = Host().start().admit()
            rows = {}
            for gate in gates:
                ar, af, ac = h.packet("approve", gate)
                ar["requestId"] = "approve-" + gate + "-01"
                receipt = h.send(ar, af, ac)
                self.assertEqual(receipt["status"], "would_allow", receipt)
                rows[gate] = row(dict(ar), gate, receipt=receipt)
            r, f, c = h.packet("merge")
            return h, r, f, c, rows
        for gate in ("ask-human", "publication"):
            h, r, f, c, rows = prepare((gate,))
            f["gateResolutions"] = [rows[gate]]
            self.assertEqual(h.send(dict(r, evidenceDigest=sha(f)), f, c)["status"], "would_allow")
        h, r, f, c, rows = prepare(("ask-human", "publication"))
        f["gateResolutions"] = [rows["ask-human"], rows["publication"]]
        self.assertEqual(h.send(dict(r, evidenceDigest=sha(f)), f, c)["status"], "would_allow")
        # A self-consistent synthetic receipt absent from this guard's audit/journal denies.
        h, r, f, c, rows = prepare(("ask-human",))
        fake = row(r, "ask-human")
        f["gateResolutions"] = [fake]
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "unsupported-disposition")
        h, r, f, c, rows = prepare(("ask-human",))
        missing = dict(f)
        missing.pop("gateResolutions")
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(missing)), missing, c), "missing-evidence")
        def changed(rec, **kw):
            x = dict(rec); x.update(kw); return x
        def with_hash(g, receipt):
            return dict(g, receipt=receipt, receiptDigest=sha(receipt))
        def variants(g, r):
            rec = g["receipt"]
            ch = lambda **kw: changed(rec, **kw)
            second_gate = with_hash(dict(g, gate="publication"),
                                    changed(rec, gate="publication"))
            return [
                None, {}, "none",
                [dict(g, gate="protected")], [dict(g, gate="unknown")],
                [dict(g, principal=OPERATOR)], [dict(g, principal="worker:other")],
                [with_hash(g, ch(requestId="bad id"))],
                [dict(g, receiptDigest="short")], [dict(g, receiptDigest="d"*64)],
                [dict(g, observedAt=NOW-61)], [dict(g, expiresAt=NOW)],
                [dict(g, appliedBy="dry-guard")], [dict(g, attribution="person")],
                [with_hash(g, ch(auditId="0"*64))],
                [with_hash(g, ch(status="blocked"))],
                [with_hash(g, ch(reason="stale-policy"))],
                [with_hash(g, ch(executed=True))],
                [with_hash(g, ch(head="d"*40))],
                [with_hash(g, ch(base="d"*40))],
                [with_hash(g, ch(tree="d"*40))],
                [with_hash(g, ch(attemptId="other"))],
                [with_hash(g, ch(runId="deadbeef"))],
                [with_hash(g, ch(revision=r["revision"]+1))],
                [with_hash(g, ch(policyRevision=2))],
                [with_hash(g, ch(itemId="other-item"))],
                [with_hash(g, ch(action="merge"))],
                [with_hash(g, ch(gate="publication"))],
                [g, g],
                [g, with_hash(dict(g, gate="publication"), changed(rec, gate="publication",
                                                                    requestId="approve-request-2"))],
                [g, with_hash(second_gate, changed(rec, gate="publication", auditId="c"*64))],
            ]
        for bad in variants(rows["ask-human"], r):
            h, r, f, c, rows = prepare(("ask-human",))
            f["gateResolutions"] = bad
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        for which in ((), ("ask-human",), ("publication",)):
            h, r, f, c, rows = prepare(("ask-human", "publication"))
            f["gateResolutions"] = [rows[g] for g in which]
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "missing-evidence")
        h, r, f, c, rows = prepare(("ask-human",))
        f["gateResolutions"] = [dict(rows["ask-human"], expiresAt=NOW+21)]
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "stale-evidence")
        h, r, f, c, rows = prepare(("ask-human",))
        f["gateResolutions"] = [dict(rows["ask-human"], observedAt=NOW-1)]
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "stale-evidence")
        for mutated in (dict(rows["ask-human"], observedAt=True),
                        dict(rows["ask-human"], expiresAt=float(NOW+20))):
            h, r, f, c, rows = prepare(("ask-human",))
            f["gateResolutions"] = [mutated]
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        h, r, f, c, rows = prepare(("ask-human",))
        for field, val in (("revision", True), ("policyRevision", 2.0)):
            bad = with_hash(rows["ask-human"], changed(rows["ask-human"]["receipt"], **{field: val}))
            f["gateResolutions"] = [bad]
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        # Conflicting reuse of the approval requestId poisons that lineage.
        h = Host().start().admit()
        ar, af, ac = h.packet("approve", "ask-human")
        ar["requestId"] = "approve-conflict-01"
        rec = h.send(ar, af, ac)
        self.assertEqual(rec["status"], "would_allow")
        conflict = dict(ar, evidenceDigest="1"*64)
        self.assert_blocked(h.send(conflict, af, ac), "request-conflict")
        r, f, c = h.packet("merge")
        f["gateResolutions"] = [row(dict(ar), "ask-human", receipt=rec)]
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "request-conflict")
        # Recorded approval age is enforced independently of refreshed wrapper times.
        h = Host().start().admit()
        ar, af, ac = h.packet("approve", "ask-human")
        ar["requestId"] = "approve-long-expiry-01"
        af["expiresAt"] = NOW + 500
        ar["evidenceDigest"] = sha(af)
        rec = h.send(ar, af, ac)
        self.assertEqual(rec["status"], "would_allow", rec)
        later = NOW + 61
        h.now = later
        h.status = replace(h.status, observedAt=later)
        r, f, c = h.packet("merge")
        f["observedAt"] = later + 1
        f["expiresAt"] = NOW + 500
        c = replace(c, observedAt=later + 1, createdAt=NOW - 5)
        f["gateResolutions"] = [row(dict(ar), "ask-human", receipt=rec,
                                    observedAt=later + 1, expiresAt=NOW + 500)]
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "stale-evidence")
        # Malformed nested expiry is never copied into audit details.
        h = Host().start().admit()
        r, f, c = h.packet("approve", "ask-human")
        nested = 123
        for _ in range(20):
            nested = {"x": nested}
        f["expiresAt"] = nested
        self.assert_blocked(h.send(dict(r, evidenceDigest="1" * 64), f, c))
        self.assertEqual(h.g.audit(actor=h.op)[-1].count('"expiresAt":null'), 1)
        h, r, f, c, rows = prepare(("ask-human",))
        f["gateResolutions"] = [dict(rows["ask-human"], who=OPERATOR)]
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "missing-evidence")

    def test_publication_approval_requires_valid_release_prerequisites(self):
        for edits in (dict(minimumReviewers=0), dict(minimumReviewers=-1), dict(requiredCI=())):
            h = Host(limits=replace(LIMITS, **edits)).start().admit()
            self.assertEqual(h.read()["inactiveReasons"]["approve"], "unavailable")
            for gate in ("ask-human", "publication"):
                r, f, c = h.packet("approve", gate)
                r.update(requestId="invalid-ceiling-" + gate)
                self.assert_blocked(h.send(r, f, c), "unavailable")

    def test_limits_and_independent_switches_never_let_publication_merge(self):
        for selected in ACTIONS:
            for requested in ACTIONS:
                h = Host().start()
                h.g.setPolicy(SCOPE, change("custom", actions=[selected]), actor=OP)
                h.birth = replace(h.birth, policyRevision=2)
                r, f, c = h.admit().packet(requested)
                r["policyRevision"] = f["target"]["policyRevision"] = 2
                result = h.send(dict(r, evidenceDigest=sha(f)), f, c)
                if selected == requested:
                    self.assertEqual(result["status"], "would_allow", result)
                else:
                    self.assert_blocked(result, "not-allowed")
        h = Host(limits=replace(LIMITS, remoteHeadBaseCAS=False)).start()
        self.assertEqual(h.read()["inactiveReasons"], {"merge": "unavailable"})
        self.assert_blocked(h.send(*h.admit().packet()), "unavailable")

    def test_revocation_precedes_auth_and_does_not_depend_on_valid_evidence_container(self):
        h = Host().start().admit()
        r, f, c = h.packet()
        bad = dict(f, revoked=True, invalid=object())
        with self.assertRaises(PermissionError):
            h.g.requestAction(SCOPE, r, actor=OP, evidence=bad, now=NOW)
        self.assert_blocked(h.send(dict(r, requestId="next"), f, c), "spent-or-revoked")

    def test_approval_is_not_a_blanket_rule_or_identity_grant(self):
        h = Host().start()
        for watcher in (replace(AGENT, isolated=False), replace(AGENT, principal="worker:lateral"),
                        replace(AGENT, layer="sibling")):
            with self.assertRaises(PermissionError):
                h.admit(watcher=watcher)
        with self.assertRaises(ValueError):
            h.admit(rule=replace(RULE, raw=RAW+b" "))
        r, f, c = h.admit().packet()
        first = h.send(r, f, c)
        self.assertEqual(first["status"], "would_allow")
        r.update(requestId="second", pr=43, head="9"*40)
        f["target"].update(pr=43, head="9"*40)
        f["release"]["pullRequest"] = 43
        for row in f["release"]["reviews"] + f["release"]["ci"]:
            row.update(pr=43, head="9"*40)
        f["checks"][0].update(head="9"*40)
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, replace(c, pr=43, head="9"*40)),
                            "spent-or-revoked")

    def test_pre_enrollment_disabled_intent_survives_first_valid_grant(self):
        for mode in ("off", "manual"):
            h = Host().start(grant=None)
            self.assertFalse(h.read()["enrolled"])
            initial = h.g.setPolicy(SCOPE, change(mode, 0), actor=OP)
            previous = h.g
            h.start()
            read = h.read()
            self.assertTrue(read["enrolled"])
            self.assertFalse(read["enabled"])
            self.assertEqual(read["mode"], mode)
            self.assertEqual(read["effectiveActions"], [])
            self.assertGreater(read["policyRevision"], initial["policyRevision"])
            with self.assertRaises(PermissionError):
                previous.setPolicy(SCOPE, change("automatic"), actor=OP)
            with self.assertRaises(ValueError):
                h.g.setPolicy(SCOPE, change("automatic", initial["policyRevision"]), actor=OP)
            with self.assertRaises(ValueError):
                h.admit(event=replace(h.birth, policyRevision=read["policyRevision"]))
            h.start()
            self.assertEqual(h.read()["mode"], mode)
            self.assertEqual(h.read()["effectiveActions"], [])

    def test_disablement_requires_explicit_fresh_activation(self):
        h = Host().start(grant=None)
        h.g.setPolicy(SCOPE, change("manual", 0), actor=OP)
        h.start()
        requested = change("automatic", h.read()["policyRevision"])
        active = h.g.setPolicy(SCOPE, requested, actor=OP)
        self.assertEqual(active["effectiveActions"], ACTIONS)
        h.birth = replace(h.birth, policyRevision=active["policyRevision"])
        r, f, c = h.admit().packet()
        r["policyRevision"] = f["target"]["policyRevision"] = active["policyRevision"]
        self.assertEqual(h.send(dict(r, evidenceDigest=sha(f)), f, c)["status"], "would_allow")

    def test_first_enrollment_without_disabled_intent_still_automatic(self):
        h = Host().start(grant=None)
        self.assertEqual(h.read()["policyRevision"], 0)
        with self.assertRaises(PermissionError):
            h.g.setPolicy(SCOPE, change("off", 0), actor=AGENT)
        h.start()
        self.assertEqual(h.read()["mode"], "automatic")
        self.assertEqual(h.read()["policyRevision"], 1)
        self.assertEqual(h.send(*h.admit().packet())["status"], "would_allow")

    def test_recreation_fences_old_guard_replay_and_new_requests(self):
        h = Host().start().admit()
        r, f, c = h.packet()
        self.assertEqual(h.send(r, f, c)["status"], "would_allow")
        previous = h.g
        h.start()
        self.assertFalse(h.read()["enrolled"])
        self.assertEqual(h.read()["effectiveActions"], [])
        with self.assertRaises(PermissionError):
            previous.readPolicy(SCOPE, actor=OP)
        with self.assertRaises(PermissionError):
            previous.setPolicy(SCOPE, change("automatic"), actor=OP)
        for key in (r["requestId"], "new"):
            self.assert_blocked(previous.requestAction(SCOPE, dict(r, requestId=key), actor=AGENT,
                                                       evidence=f, current=c, now=NOW))
        self.assert_blocked(h.send(r, f, c))

    def test_expiry_seen_without_matching_status_cannot_be_rolled_back(self):
        for problem in ("missing", "mismatched", "exception"):
            for replay in (False, True):
                h = Host().start().admit()
                r, f, c = h.packet()
                if replay:
                    self.assertEqual(h.send(r, f, c)["status"], "would_allow")
                h.now = NOW + 100
                if problem == "missing":
                    h.status = None
                elif problem == "mismatched":
                    h.status = policy.StandingStatus("d"*64, h.now, True)
                else:
                    del h.status
                self.assertFalse(h.read()["enrolled"])
                h.now = NOW + 1
                h.status = policy.StandingStatus(h.digest, h.now, True)
                self.assertFalse(h.read()["enrolled"])
                self.assert_blocked(h.send(r, f, replace(c, observedAt=h.now)))
                self.assert_blocked(h.send(dict(r, requestId="new"), f, replace(c, observedAt=h.now)))
                with self.assertRaises(ValueError):
                    h.g.setPolicy(SCOPE, change("automatic"), actor=OP)
                h.start()
                self.assertEqual(h.read()["effectiveActions"], [])

    def test_outage_observes_high_water_and_only_recovers_before_expiry(self):
        h = Host().start().admit()
        h.now, h.status = NOW + 10, None
        self.assertEqual(h.read()["effectiveActions"], [])
        h.now = NOW + 1
        h.status = policy.StandingStatus(h.digest, h.now, True)
        self.assertFalse(h.read()["enrolled"])
        h.now = NOW + 11
        h.status = replace(h.status, observedAt=h.now)
        self.assertEqual(h.read()["effectiveActions"], ACTIONS)
        r, f, c = h.packet()
        self.assertEqual(h.send(r, f, replace(c, observedAt=h.now))["status"], "would_allow")

    def test_expired_before_first_valid_grant_never_appears_fresh(self):
        h = Host()
        h.now, h.status = NOW+100, None
        h.start()
        self.assertFalse(h.read()["enrolled"])
        h.now = NOW
        h.status = policy.StandingStatus(h.digest, h.now, True)
        h.start()
        self.assertFalse(h.read()["enrolled"])

    def test_attributed_approve_routes_explicit_human_reserved_gates_only(self):
        for gate in ("ask-human", "publication"):
            h = Host().start().admit()
            r, f, c = h.packet("approve", gate)
            self.assertTrue(f["reserved"])
            self.assertFalse(f["personOnly"])
            result = h.send(r, f, c)
            self.assertEqual(result["status"], "would_allow", result)
            self.assertIs(result["executed"], False)
            self.assertEqual({k: result[k] for k in r}, r)
            event = json.loads(h.g.audit(actor=h.op)[-1])
            self.assertEqual(event["actor"], WORKER)
            self.assertEqual(event["details"]["request"]["action"], "approve")
            self.assertNotIn("who", result)
            self.assertNotIn("person", result)
        # Hard person-only identity remains blocked, including on approve.
        h = Host().start().admit()
        r, f, c = h.packet("approve")
        f["personOnly"] = True
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "person-only")
        # Evidence must attribute the dry request to the authenticated worker watcher,
        # never a person/Per or a different worker.
        for principal, reason in ((OPERATOR, "person-only"), ("worker:other", "not-allowed"), (None, "not-allowed")):
            h = Host().start().admit()
            r, f, c = h.packet("approve")
            f["attributedPrincipal"] = principal
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), reason)
        h = Host().start().admit()
        r, f, c = h.packet("approve")
        self.assertEqual(h.send(r, f, c)["status"], "would_allow")
        event = json.loads(h.g.audit(actor=h.op)[-1])
        self.assertEqual(event["actor"], WORKER)
        self.assertEqual(event["attribution"], "automated-standin")
        self.assertEqual(event["details"]["request"]["gate"], "ask-human")
        # Unknown, merged, rejected or person-labeled operations cannot be approved.
        for field, value in (("kind", "requires-human"), ("kind", "review-rejected"),
                             ("kind", "ask-human-review"), ("kind", "ship"), ("route", "ship"),
                             ("route", "attributed-human-approval"), ("reviewRejected", True),
                             ("bypass", True), ("force", True), ("holds", ["person"]) ):
            h = Host().start().admit()
            r, f, c = h.packet("approve")
            f[field] = value
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        # Rehashed unhashable JSON in gate fields must be a receipt, not an exception that
        # would leave a durable transaction pending and block later Off.
        for field, value in (("kind", ["ask-human"]), ("kind", {"x": 1}),
                             ("route", ["attributed-standin-resolution-only"]),
                             ("route", {"x": 1}), ("kind", None), ("route", 7)):
            h = Host().start().admit()
            r, f, c = h.packet("approve")
            f[field] = value
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "unsupported-disposition")
        # Approval is not publication or merge and never creates a release without evidence.
        for action in ACTIONS:
            h = Host().start().admit()
            r, f, c = h.packet(action)
            f["reserved"] = action != "approve"
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        # Both approve gates require current independent reviews, CI and release
        # protections; neither gate bypasses proof/checks/review/CI.
        for gate in ("ask-human", "publication"):
            h = Host().start().admit()
            r, f, c = h.packet("approve", gate)
            f["release"] = None
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "missing-evidence")
            h = Host().start().admit()
            r, f, c = h.packet("approve", gate)
            f["noLiveOrProtectedWork"] = False
            self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "unsafe-or-revoked")
        # Publication gate keeps exact review, proof, CI and branch protections.
        for action in ("publish-pr", "merge"):
            for mutate in (lambda x: x.pop("requiredReviewers"), lambda x: x["reviews"].pop(),
                           lambda x: x.update(requiredReviewers=1),
                           lambda x: x["reviews"][0].update(decision="rejected"),
                           lambda x: x["ci"][0].update(status="failed"),
                           lambda x: x.update(atomicHeadBase=False),
                           lambda x: x.update(duplicate=True)):
                for gate in ("ask-human", "publication"):
                    h = Host().start().admit()
                    r, f, c = h.packet("approve", gate)
                    mutate(f["release"])
                    self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c))
        # Approve obeys its independent switch, scope and revocation like other actions.
        h = Host().start()
        h.g.setPolicy(SCOPE, change("custom", actions=["decide"]), actor=OP)
        h.birth = replace(h.birth, policyRevision=2)
        r, f, c = h.admit().packet("approve")
        r["policyRevision"] = f["target"]["policyRevision"] = 2
        self.assert_blocked(h.send(dict(r, evidenceDigest=sha(f)), f, c), "not-allowed")
        h = Host().start().admit()
        r, f, c = h.packet("approve")
        self.assertEqual(h.send(r, f, c)["status"], "would_allow")
        h.g.setPolicy(SCOPE, change("off"), actor=OP)
        self.assert_blocked(h.send(r, f, c), "disabled")
        h.g.setPolicy(SCOPE, change("automatic", 2), actor=OP)
        self.assert_blocked(h.send(r, f, c), "stale-policy")

    def test_no_side_effects_or_generic_transport(self):
        from unittest.mock import patch
        h = Host().start().admit()
        with (patch("builtins.open", side_effect=AssertionError),
              patch("subprocess.Popen", side_effect=AssertionError),
              patch("socket.socket", side_effect=AssertionError)):
            for action in ACTIONS:
                r, f, c = h.packet(action)
                result = h.send(dict(r, requestId=action), f, c)
                self.assertEqual(result["status"], "would_allow")
                self.assertIs(result["executed"], False)


if __name__ == "__main__":
    unittest.main()

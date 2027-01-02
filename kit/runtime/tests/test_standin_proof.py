"""Synthetic tests for strict Blood broker receipt verification; no real proof."""
import copy
import json
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from adw_modules import standin_proof as proof

VERSION = "0.0.30"
BINARY = "40aa10632fa7fbcbbbd40fef9c830db6f9e4e7b67546ec5d76a7f82db5a077d4"


def request():
    return {
        "schema": proof.REQUEST_SCHEMA,
        "runId": "run-proof-01",
        "attempt": 1,
        "head": "a" * 40,
        "tree": "c" * 40,
        "scopeDigest": "d" * 64,
        "declaredCommand": "blood-test",
        "requiredTests": ["pkg.mod.test alpha", "pkg.mod.test beta"],
    }


def payload(req, raw_stdout=b'{"ok":true}\n', raw_stderr=b""):
    command = {
        "declared": "blood-test",
        "runner": "blood",
        "executable": "/opt/al-shadow/bin/blood-0.0.30",
        "args": ["--json", "test", "--offline"],
        "cwd": "/var/lib/al-shadow/proof-work/tree/blood",
        "packageSubdir": "blood",
        "env": {"BLOOD_NO_VERDICT_CACHE": "1", "BLOOD_OFFLINE": "1",
                "BLOOD_PKG_CACHE": "preprovisioned-private-copy"},
        "bloodVersion": VERSION,
        "timeoutSeconds": 120,
    }
    cases = [{"id": name, "status": "passed"} for name in req["requiredTests"]]
    results = [{"id": name, "status": "passed", "path": "src/main.blood", "cases": 2,
                "ran": 2, "stop": "Complete", "engine": "native", "seed": None,
                "cached": False, "refused": False} for name in req["requiredTests"]]
    return {
        "schema": proof.RECEIPT_SCHEMA,
        "origin": "broker",
        "verified": True,
        "broker": {"id": "al-proof", "provider": "blood-proof-provider/1"},
        "runId": req["runId"],
        "attempt": req["attempt"],
        "ordinal": 3,
        "requestDigest": proof.request_digest(req),
        "scopeDigest": req["scopeDigest"],
        "definitionDigest": proof._sha(proof.canonical_bytes(command)),
        "declaredCommand": "blood-test",
        "command": command,
        "toolchain": {"version": VERSION, "binaryPath": command["executable"],
                      "binaryBytes": 50794528, "binarySha256": BINARY,
                      "binarySha256After": BINARY, "archiveSha256": "6" * 64},
        "repository": {"worktree": "/var/lib/al-shadow/proof-work/tree", "packageSubdir": "blood",
                       "headBefore": req["head"], "treeBefore": req["tree"],
                       "headAfter": req["head"], "treeAfter": req["tree"],
                       "statusBefore": "", "statusAfter": "", "unchanged": True},
        "invocation": {"argv": [command["executable"], "--db", "/tmp/al-proof/db", "--json",
                                "test", "--offline"],
                       "cwd": command["cwd"],
                       "environment": {"BLOOD_NO_VERDICT_CACHE": "1", "BLOOD_OFFLINE": "1",
                                       "BLOOD_PKG_CACHE": "/tmp/al-proof/pkgcache",
                                       "TMPDIR": "/tmp/al-proof", "HOME": "/nonexistent",
                                       "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                                       "PATH": "/usr/bin:/bin"},
                       "startedAt": "2027-01-02T09:32:58Z",
                       "endedAt": "2027-01-02T09:32:59Z", "durationMs": 420,
                       "exit": 0, "pid": 1234, "processGroup": 1234},
        "rawExit": 0,
        "raw": {"stdoutPath": "/var/lib/al-shadow/proof-work/raw.json",
                "stdoutBytes": len(raw_stdout), "stdoutSha256": proof._sha(raw_stdout),
                "stderrPath": "/var/lib/al-shadow/proof-work/stderr.txt",
                "stderrBytes": len(raw_stderr), "stderrSha256": proof._sha(raw_stderr)},
        "requiredTests": req["requiredTests"],
        "cases": cases,
        "results": results,
        "counts": {"picked": 2, "executed": 2, "passed": 2, "cached": 0, "failed": 0,
                   "skipped": 0, "refused": 0, "omitted": 0, "listed": 0, "choices": 2},
        "validation": {key: True for key in proof._VALIDATION_TRUE},
        "terminal": {"runner": "blood-" + VERSION, "exit": 0, "complete": True, "cases": cases},
        "drain": {"method": "process-group", "timedOut": False, "survivorsFound": False,
                  "termSent": False, "killSent": False, "groupGone": True},
    }


def seal(body, key, *, newline=True):
    payload_bytes = proof.canonical_bytes(body)
    spki = key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    import hashlib
    receipt = dict(body)
    receipt["signature"] = {
        "alg": "ed25519", "keyId": "sha256:" + hashlib.sha256(spki).hexdigest(),
        "payloadSha256": proof._sha(payload_bytes),
        "value": key.sign(payload_bytes).hex(),
    }
    return proof.canonical_bytes(receipt) + (b"\n" if newline else b"")


class BloodReceiptTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes(serialization.Encoding.Raw,
                                                      serialization.PublicFormat.Raw)

    def verify(self, req=None, body=None, key=None, pub=None, **kw):
        req = req or request()
        raw = seal(body if body is not None else payload(req), key or self.key)
        kw.setdefault("expected_blood_version", VERSION)
        kw.setdefault("expected_blood_binary_sha256", BINARY)
        return proof.verify_blood_receipt(req, raw, pub or self.pub, **kw), raw

    def test_valid_blood_receipt_maps_terminal_record(self):
        req = request()
        raw = seal(payload(req), self.key, newline=False)
        got = proof.verify_blood_receipt(req, raw, self.pub, expected_blood_version=VERSION,
                                         expected_blood_binary_sha256=BINARY)
        self.assertEqual(got["terminal"]["runner"], "blood-0.0.30")
        self.assertEqual(got["counts"]["passed"], 2)
        rec = proof.check_record(req, raw, self.pub, expected_blood_version=VERSION,
                                 expected_blood_binary_sha256=BINARY)
        self.assertEqual(rec["schema"], proof.CHECK_RECORD_SCHEMA)
        self.assertEqual(rec["terminal"], got["terminal"])
        self.assertEqual(rec["cases"], got["cases"])
        self.assertEqual(rec["receiptSha256"], proof._sha(raw))

    def test_accepts_raw_and_der_and_pem_pinned_keys(self):
        req = request()
        raw = seal(payload(req), self.key)
        pub = self.key.public_key()
        der = pub.public_bytes(serialization.Encoding.DER,
                               serialization.PublicFormat.SubjectPublicKeyInfo)
        pem = pub.public_bytes(serialization.Encoding.PEM,
                               serialization.PublicFormat.SubjectPublicKeyInfo)
        for key in (self.pub, der, pem):
            proof.verify_blood_receipt(req, raw, key, expected_blood_version=VERSION,
                                       expected_blood_binary_sha256=BINARY)
        self.assertEqual(proof.public_key_id(self.pub), proof.public_key_id(pem))

    def test_signature_tamper_wrong_key_and_noncanonical_deny(self):
        req = request()
        body = payload(req)
        raw = seal(body, self.key)
        other = Ed25519PrivateKey.generate()
        other_pub = other.public_key().public_bytes(serialization.Encoding.Raw,
                                                    serialization.PublicFormat.Raw)
        with self.assertRaises(proof.ProofRejected):
            self.verify(req, body, pub=other_pub)
        for bad in (raw + b" ", raw.replace(b'"rawExit":0', b'"rawExit":1'),
                    raw[:-2] + b" \n", b"{"):
            with self.assertRaises(proof.ProofRejected):
                proof.verify_blood_receipt(req, bad, self.pub, expected_blood_version=VERSION,
                                           expected_blood_binary_sha256=BINARY)
        tampered = copy.deepcopy(body)
        tampered["rawExit"] = 0
        # Re-sealing a tampered field proves the trusted bindings themselves reject.
        for field, value in (("origin", "agent"), ("verified", False), ("rawExit", 1),
                             ("declaredCommand", "other"), ("schema", "wrong")):
            x = copy.deepcopy(body); x[field] = value
            with self.assertRaises(proof.ProofRejected):
                self.verify(req, x)

    def test_request_binding_exact_and_exact_int_types(self):
        req = request()
        for k, v in (("runId", "run-proof-02"), ("attempt", 2), ("head", "b" * 40),
                     ("tree", "e" * 40), ("scopeDigest", "e" * 64),
                     ("requiredTests", ["pkg.mod.test alpha"])):
            changed = copy.deepcopy(req); changed[k] = v
            with self.assertRaises(proof.ProofRejected, msg=k):
                proof.verify_blood_receipt(changed, seal(payload(req), self.key), self.pub,
                                           expected_blood_version=VERSION,
                                           expected_blood_binary_sha256=BINARY)
        body = payload(req); body["requestDigest"] = "0" * 64
        with self.assertRaises(proof.ProofRejected):
            self.verify(req, body)
        for bad_req in (dict(req, attempt=True), dict(req, attempt=1.0),
                        dict(req, extra=1), {k: v for k, v in req.items() if k != "tree"}):
            with self.assertRaises(proof.ProofRejected):
                proof.verify_blood_receipt(bad_req, seal(payload(req), self.key), self.pub,
                                           expected_blood_version=VERSION,
                                           expected_blood_binary_sha256=BINARY)
        for field, value in (("attempt", True), ("attempt", 1.0), ("ordinal", True),
                             ("ordinal", 3.0), ("rawExit", False)):
            body = payload(req); body[field] = value
            with self.assertRaises(proof.ProofRejected, msg=field):
                self.verify(req, body)

    def test_toolchain_command_and_repository_bindings(self):
        req = request()
        def reject(edit):
            body = payload(req); edit(body)
            with self.assertRaises(proof.ProofRejected):
                self.verify(req, body)
        reject(lambda b: b["toolchain"].update(version="0.0.31"))
        reject(lambda b: b["toolchain"].update(binarySha256="1" * 64))
        reject(lambda b: b["toolchain"].update(binarySha256After="1" * 64))
        reject(lambda b: b["toolchain"].update(binaryPath="/tmp/blood"))
        reject(lambda b: b["toolchain"].update(archiveSha256="bad"))
        reject(lambda b: b["command"]["env"].pop("BLOOD_NO_VERDICT_CACHE"))
        reject(lambda b: b["command"]["env"].update(BLOOD_NO_VERDICT_CACHE="0"))
        reject(lambda b: b["command"].update(args=["--json", "test"]))
        reject(lambda b: b["command"].update(timeoutSeconds=True))
        reject(lambda b: b["command"].update(declared="pytest"))
        reject(lambda b: b.update(definitionDigest="0" * 64))
        reject(lambda b: b["repository"].update(statusBefore=" M file"))
        reject(lambda b: b["repository"].update(worktree="/var/lib/al-shadow/other"))
        reject(lambda b: b["repository"].update(packageSubdir="other"))
        reject(lambda b: b["repository"].update(treeAfter="d" * 40))
        # Signed traversal attempt updating command+invocation cwd and definitionDigest.
        for bad_cwd in ("/var/lib/al-shadow/proof-work/tree/link/../blood",
                        "/var/lib/al-shadow/proof-work/other/blood"):
            body = payload(req)
            body["command"]["cwd"] = bad_cwd
            body["invocation"]["cwd"] = bad_cwd
            body["definitionDigest"] = proof._sha(proof.canonical_bytes(body["command"]))
            with self.assertRaises(proof.ProofRejected):
                self.verify(req, body)
        reject(lambda b: b["repository"].update(headBefore="d" * 40))
        reject(lambda b: b["repository"].update(unchanged=False))
        reject(lambda b: b["repository"].update(packageSubdir="../blood"))
        reject(lambda b: b["invocation"].update(argv=["/opt/al-shadow/bin/blood-0.0.30",
                                                       "--json", "test", "--offline"]))
        reject(lambda b: b["invocation"].update(processGroup=4321))
        reject(lambda b: b["invocation"].update(pid=1, processGroup=True))
        reject(lambda b: b["invocation"].update(pid=2, processGroup=2.0))
        reject(lambda b: b["invocation"].update(exit=1))
        reject(lambda b: b["invocation"]["environment"].update(BLOOD_NO_VERDICT_CACHE="0"))
        reject(lambda b: b["invocation"].update(startedAt=""))
        reject(lambda b: b["raw"].update(stdoutBytes=0))
        reject(lambda b: b["raw"].update(stdoutSha256="short"))

    def test_terminal_results_require_exact_selection_and_all_executed(self):
        req = request()
        def reject(edit):
            body = payload(req); edit(body)
            with self.assertRaises(proof.ProofRejected):
                self.verify(req, body)
        # Unfiltered suites may include extra passing tests; required must be included.
        body = payload(req)
        body["cases"].append({"id": "pkg.mod.test extra", "status": "passed"})
        body["results"].append(dict(body["results"][0], id="pkg.mod.test extra"))
        body["counts"].update(picked=3, executed=3, passed=3, choices=3)
        body["terminal"]["cases"] = body["cases"]
        self.verify(req, body)
        # Missing required id is isolated across cases/results/terminal with counts preserved.
        renamed = payload(req)
        old_id, new_id = req["requiredTests"][0], "pkg.mod.test renamed"
        for row in renamed["cases"]:
            if row["id"] == old_id:
                row["id"] = new_id
        renamed["results"][0]["id"] = new_id
        renamed["terminal"]["cases"] = renamed["cases"]
        with self.assertRaises(proof.ProofRejected):
            self.verify(req, renamed)
        reject(lambda b: b["cases"].pop())
        reject(lambda b: b["cases"][0].update(status="failed"))
        reject(lambda b: b["cases"][1].update(id=b["cases"][0]["id"]))
        # Partial execution inside a selected test is denied.
        reject(lambda b: b["results"][0].update(cases=3, ran=1))
        reject(lambda b: b["results"][0].update(cases=1, ran=True))
        reject(lambda b: b["results"][0].update(cases=2, ran=2.0))
        reject(lambda b: b["results"][0].update(cases=3, ran=3, status="failed"))
        reject(lambda b: b["results"][0].update(stop="Incomplete"))
        reject(lambda b: b["results"][0].update(cached=True))
        reject(lambda b: b["results"][0].update(refused=True))
        reject(lambda b: b["results"][0].update(seed=True))
        reject(lambda b: b["counts"].update(picked=1, executed=1, passed=1))
        reject(lambda b: b["counts"].update(picked=3, executed=3, passed=3))
        reject(lambda b: b["counts"].update(cached=1))
        reject(lambda b: b["counts"].update(failed=1))
        reject(lambda b: b["counts"].update(skipped=1))
        reject(lambda b: b["counts"].update(refused=1))
        reject(lambda b: b["counts"].update(omitted=1))
        reject(lambda b: b["counts"].update(picked=True))
        reject(lambda b: b["counts"].update(picked=2.0))
        reject(lambda b: b["terminal"].update(exit=1))
        reject(lambda b: b["terminal"].update(complete=False))
        reject(lambda b: b["terminal"].update(runner="blood-0.0.31"))
        reject(lambda b: b["terminal"].update(cases=[]))

    def test_validation_drain_and_raw_file_hashes(self):
        req = request()
        raw_stdout = b'{"ok":true}\n'
        raw_stderr = b""
        def reject(edit):
            body = payload(req, raw_stdout, raw_stderr); edit(body)
            with self.assertRaises(proof.ProofRejected):
                self.verify(req, body)
        reject(lambda b: b["validation"].update(ok=False))
        reject(lambda b: b["validation"].pop("noSurvivors"))
        reject(lambda b: b["validation"].update(extra=True))
        reject(lambda b: b["drain"].update(groupGone=False))
        reject(lambda b: b["drain"].update(timedOut=True))
        reject(lambda b: b["drain"].update(survivorsFound=True))
        reject(lambda b: b["drain"].update(method="none"))
        reject(lambda b: b["rawExit"] == 0 and b.update(rawExit=1))
        reject(lambda b: b["origin"] == "broker" and b.update(origin="agent"))
        reject(lambda b: b["broker"].update(provider="other"))
        reject(lambda b: b["broker"].update(id=""))
        with self.assertRaises(proof.ProofRejected):
            self.verify(req, payload(req), raw_stdout=b"different")
        with self.assertRaises(proof.ProofRejected):
            self.verify(req, payload(req), raw_stderr=b"x")
        self.verify(req, payload(req), raw_stdout=raw_stdout, raw_stderr=raw_stderr)
        with self.assertRaises(proof.ProofRejected):
            proof.verify_blood_receipt(req, seal(payload(req), self.key), self.pub,
                                       expected_blood_version=VERSION,
                                       expected_blood_binary_sha256="0" * 64)

    def test_duplicate_keys_and_bad_pins_reject(self):
        req = request()
        raw = seal(payload(req), self.key)
        dup = raw.replace(b'"origin":"broker"', b'"origin":"broker","origin":"broker"')
        with self.assertRaises(proof.ProofRejected):
            proof.verify_blood_receipt(req, dup, self.pub, expected_blood_version=VERSION,
                                       expected_blood_binary_sha256=BINARY)
        for version, binary in (("", BINARY), (VERSION, "bad"), (VERSION, "0" * 64)):
            with self.assertRaises(proof.ProofRejected):
                proof.verify_blood_receipt(req, raw, self.pub,
                                           expected_blood_version=version,
                                           expected_blood_binary_sha256=binary)


if __name__ == "__main__":
    unittest.main()

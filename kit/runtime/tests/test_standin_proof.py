"""Synthetic tests for strict broker proof receipt verification; no real proof."""
import copy
import json
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from adw_modules import standin_proof as proof

BLOOD_NAMES = [
    "backtesting.bluebelt_range_guard.guard conditions and errors",
    "backtesting.bluebelt_range_guard.guard kernel profile",
    "backtesting.bluebelt_range_guard.guard mirrored episodes",
    "backtesting.bluebelt_range_guard.guard continuity and missing bars",
    "backtesting.bluebelt_range_guard.guard payload and evaluation",
    "backtesting.bluebelt_range_guard.guard prefix invariance",
]


def request(kind="blood-test", artifacts=None):
    env = {"BLOOD_NO_VERDICT_CACHE": "1", "PATH": "/approved/bin"} if kind == "blood-test" else {
        "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/approved/bin"
    }
    return {
        "schema": proof.REQUEST_SCHEMA,
        "kind": kind,
        "run_id": "run-proof-01",
        "attempt": 1,
        "base": "a" * 40,
        "head": "b" * 40,
        "tree": "c" * 40,
        "command_definition_digest": "d" * 64,
        "argv": ["blood", "test"] if kind == "blood-test" else ["python3", "-m", "pytest", "-q", "-pno:cacheprovider", "-n", "2"],
        "env": env,
        "required_results": BLOOD_NAMES[:2] if kind == "blood-test" else ["test_read_boundary", "test_scheduler_parity"],
        "artifacts": artifacts if artifacts is not None else [],
        "authority_scope": "al-proof",
        "ordinal": 7,
    }


def payload(req):
    names = req["required_results"]
    results = [dict(name=n, path="tests/synthetic.py", cases=3 if req["kind"] == "blood-test" else 1,
                    ran=3 if req["kind"] == "blood-test" else 1, picked=3 if req["kind"] == "blood-test" else 1,
                    executed=3 if req["kind"] == "blood-test" else 1, passed=3 if req["kind"] == "blood-test" else 1,
                    cached=0, failed=0, skipped=0, refused=0, omitted=0) for n in names]
    arts = [dict(name=a["name"], sha256=a["sha256"], bytes=12) for a in req["artifacts"]]
    return {
        "schema": proof.RECEIPT_SCHEMA,
        "kind": req["kind"],
        "run_id": req["run_id"],
        "attempt": req["attempt"],
        "base": req["base"],
        "head": req["head"],
        "tree": req["tree"],
        "origin": "broker",
        "ordinal": req["ordinal"],
        "authority_scope": req["authority_scope"],
        "command_definition_digest": req["command_definition_digest"],
        "argv": req["argv"],
        "env": req["env"],
        "required_results": req["required_results"],
        "results": results,
        "artifacts": arts,
        "started_at": 1700000000,
        "ended_at": 1700000010,
        "verified_executor": "al-broker-proof",
        "blood_version": "0.0.30" if req["kind"] == "blood-test" else "",
        "blood_binary_digest": "e" * 64 if req["kind"] == "blood-test" else "",
        "raw_output_digest": "f" * 64,
        "raw_output_bytes": 1234,
        "raw_exit": 0,
        "drain_verified": True,
        "zero_mutation": True,
    }


def seal(body, key):
    message = proof.canonical(body).encode()
    signature = key.sign(message).hex()
    return proof.canonical({"payload": body, "signature": signature}).encode()


class ProofReceiptTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def send(self, req=None, body=None, key=None):
        req = req or request()
        return proof.verify_receipt(req, seal(body or payload(req), key or self.key), self.pub)

    def test_valid_blood_receipt_verifies_and_record_binds_bytes(self):
        req = request()
        raw = seal(payload(req), self.key)
        got = proof.verify_receipt(req, raw, self.pub)
        self.assertEqual(got["run_id"], req["run_id"])
        self.assertEqual(got["results"][0]["passed"], 3)
        record = proof.check_record(req, raw, self.pub)
        self.assertEqual(record["schema"], proof.CHECK_RECORD_SCHEMA)
        self.assertEqual(record["receipt_sha256"], proof._sha256(raw))
        self.assertEqual(record["raw_exit"], 0)

    def test_valid_pytest_receipt_with_report_artifacts(self):
        arts = [{"name": "finder-brief.json", "sha256": "1" * 64},
                {"name": "finder-brief.txt", "sha256": "2" * 64}]
        req = request("pytest", arts)
        got = self.send(req)
        self.assertEqual([a["name"] for a in got["artifacts"]], ["finder-brief.json", "finder-brief.txt"])

    def test_request_and_key_binding_fail_closed(self):
        req = request()
        body = payload(req)
        raw = seal(body, self.key)
        other = Ed25519PrivateKey.generate()
        other_pub = other.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        with self.assertRaises(proof.ProofRejected):
            proof.verify_receipt(req, raw, other_pub)
        with self.assertRaises(proof.ProofRejected):
            proof.verify_receipt(req, raw, b"short")
        for k, v in (("run_id", "run-proof-02"), ("attempt", 2), ("base", "d" * 40),
                     ("head", "d" * 40), ("tree", "d" * 40), ("ordinal", 8),
                     ("argv", ["blood", "test", "-k", "x"]), ("env", {"PATH": "/approved/bin"}),
                     ("required_results", BLOOD_NAMES[:1]),
                     ("command_definition_digest", "9" * 64), ("authority_scope", "other")):
            changed = copy.deepcopy(req)
            changed[k] = v
            with self.assertRaises(proof.ProofRejected, msg=k):
                proof.verify_receipt(changed, raw, self.pub)

    def test_blood_requires_cache_bypass_and_exact_identity(self):
        req = request()
        bad = copy.deepcopy(req)
        bad["env"].pop("BLOOD_NO_VERDICT_CACHE")
        with self.assertRaises(proof.ProofRejected):
            proof.verify_receipt(bad, seal(payload(req), self.key), self.pub)
        body = payload(req)
        body["blood_binary_digest"] = ""
        with self.assertRaises(proof.ProofRejected):
            self.send(req, body)
        body = payload(req)
        body["blood_version"] = ""
        with self.assertRaises(proof.ProofRejected):
            self.send(req, body)

    def test_results_require_exact_complete_defaults_no_cache_or_failures(self):
        req = request()
        mutations = [
            lambda r: r.pop("name"), lambda r: r.update(cached=1), lambda r: r.update(failed=1),
            lambda r: r.update(skipped=1), lambda r: r.update(refused=1), lambda r: r.update(omitted=1),
            lambda r: r.update(cases=0, ran=0, picked=0, executed=0, passed=0),
            lambda r: r.update(cases=4), lambda r: r.update(ran=2), lambda r: r.update(picked=2),
            lambda r: r.update(executed=2), lambda r: r.update(passed=2),
            lambda r: r.update(name="renamed"), lambda r: r.update(path=""),
            lambda r: r.update(extra=True),
        ]
        for mutate in mutations:
            body = payload(req)
            mutate(body["results"][0])
            with self.assertRaises(proof.ProofRejected):
                self.send(req, body)
        for bad_results in (payload(req)["results"] * 2, [payload(req)["results"][0]]):
            body = payload(req)
            body["results"] = bad_results
            with self.assertRaises(proof.ProofRejected):
                self.send(req, body)

    def test_raw_exit_drain_mutation_time_and_origin_deny(self):
        req = request()
        for field, value in (("raw_exit", 1), ("raw_exit", False), ("drain_verified", False),
                             ("zero_mutation", False), ("origin", "agent"), ("verified_executor", ""),
                             ("ended_at", 1699999999), ("raw_output_digest", "bad"),
                             ("raw_output_bytes", 0), ("schema", "wrong")):
            body = payload(req)
            body[field] = value
            with self.assertRaises(proof.ProofRejected, msg=field):
                self.send(req, body)

    def test_artifacts_must_exact_match_request_and_digest(self):
        arts = [{"name": "finder-brief.json", "sha256": "1" * 64},
                {"name": "finder-brief.txt", "sha256": "2" * 64}]
        req = request("pytest", arts)
        for changes in (lambda x: x.pop(), lambda x: x[0].update(sha256="3" * 64),
                        lambda x: x[0].update(bytes=0), lambda x: x.reverse(),
                        lambda x: x.append(dict(name="extra", sha256="4" * 64, bytes=1))):
            body = payload(req)
            changes(body["artifacts"])
            with self.assertRaises(proof.ProofRejected):
                self.send(req, body)

    def test_envelope_canonical_signature_and_duplicate_keys_deny(self):
        req = request()
        body = payload(req)
        raw = seal(body, self.key)
        for bad in (raw + b"\n", b'{"payload":' + proof.canonical(body).encode() + b',"payload":{},"signature":"' + b"0" * 128 + b'"}',
                    b"[]", b"{", raw.replace(b'"signature":"', b'"signature":"0'),
                    proof.canonical({"payload": body, "signature": "0" * 128}).encode()):
            with self.assertRaises(proof.ProofRejected):
                proof.verify_receipt(req, bad, self.pub)

    def test_pytest_rejects_blood_fields_and_empty_required(self):
        req = request("pytest")
        body = payload(req)
        body["blood_version"] = "0.0.30"
        with self.assertRaises(proof.ProofRejected):
            self.send(req, body)
        bad = copy.deepcopy(req)
        bad["required_results"] = []
        with self.assertRaises(proof.ProofRejected):
            proof.validate_request(bad)


if __name__ == "__main__":
    unittest.main()

import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { Duplex } from "node:stream";
import { test } from "node:test";
import { type BrokerHost, signedAuthority } from "../broker.ts";
import {
	type Authority,
	type Change,
	delegation,
	type Policy,
	type Port,
	type Request,
	type Verb,
} from "../delegation.ts";

// Hub516: shared positive and negative frozen requests. Mock broker does not validate AL proof.
const scope = { dashboard: "desk", layer: "demo", workflow: "check" };
const principal = "worker:watcher-a";
const operator = "person:operator-a";
const human = { principal: { kind: "person", person: "operator-a", signIn: "signed-in" } };
const worker = { principal: { kind: "worker", session: "watcher-a" } };
const first = {
	layer: scope.layer,
	workflow: scope.workflow,
	runId: "a1b2c3d4",
	revision: 7,
	itemId: "item-alpha",
	attemptId: "attempt-alpha",
	base: "a".repeat(40),
	head: "b".repeat(40),
	tree: "c".repeat(40),
	action: "decide",
	policyRevision: 1,
	requestId: "request-00000001",
	evidenceDigest: "a76a49a8134cb98300ae425b1a65235c5639dd7e2027feeb345fd7b71e277863",
};
const stale = { ...first, policyRevision: 2, requestId: "request-00000002" };
type Context = { principal?: { kind: string; session?: string; person?: string; signIn?: string } };
const verbs: Verb[] = ["decide", "resume", "publish-pr", "merge", "approve"];
const next = (actions: Verb[], policyRevision = 2): Change => ({
	principal,
	mode: actions.length ? "custom" : "off",
	enabled: !!actions.length,
	actions,
	policyRevision,
});
function visible(change: Change, enrolled = true, effectiveActions: Verb[] = enrolled ? [...change.actions] : []) {
	const inactiveReasons: Policy["inactiveReasons"] = {};
	for (const v of verbs)
		if (!effectiveActions.includes(v))
			inactiveReasons[v] =
				change.mode === "off" || change.mode === "manual"
					? change.mode
					: !enrolled
						? "unenrolled"
						: !change.actions.includes(v)
							? "not-selected"
							: "unavailable";
	return { ...scope, ...change, enrolled, inactiveReasons, effectiveActions };
}
const ready = { standingPermission: true, reviewedLayerException: true, atomicRemoteHeadAndBase: true };
const auditId = "e".repeat(64);
// Enrolled Off follows initial enrollment, never revision zero. Frozen revision-1
// requests instead start with their exact policy already provisioned by the peer.
function fixture(initial = visible(next([]))) {
	const requests: Request[] = [];
	let opens = 0;
	let state: Policy & typeof scope = initial;
	const hooks = {
		read: (): unknown => state,
		after: (v: unknown): unknown => v,
		answer: (v: Record<string, unknown>): unknown => v,
		bind: (p: Port): Port | undefined => p,
	};
	const binding: Authority<Context> = {
		...scope,
		operator,
		watcher: principal,
		scopes: [scope],
		async open(ctx, route) {
			assert.deepEqual(route, scope);
			opens++;
			return hooks.bind({
				subject: ctx.principal?.kind === "person" ? operator : principal,
				isolated: true,
				singleton: true,
				scope: { ...scope },
				async readPolicy(s) {
					assert.deepEqual(s, scope);
					return hooks.read();
				},
				async setPolicy(s, change) {
					assert.deepEqual(s, scope);
					assert.equal(change.policyRevision, state.policyRevision);
					state = visible({ ...change, policyRevision: state.policyRevision + 1 });
					return hooks.after(state);
				},
				async requestAction(s, req) {
					assert.deepEqual(s, scope);
					requests.push(req);
					return hooks.answer({ ...req, status: "would_allow", reason: "eligible", auditId, executed: false });
				},
			});
		},
	};
	const api = delegation("desk", binding);
	return {
		hooks,
		binding,
		api,
		requests,
		opens: () => opens,
		state: () => state,
		read: (ctx: Context) => api.read(ctx, "demo", "check"),
		change: (v: unknown, ctx: Context = human) => api.update(ctx, "demo", "check", v),
	};
}

test("599: revision zero is only valid for unenrolled Off", async () => {
	const bad = fixture(visible(next([], 0), true));
	await assert.rejects(bad.read(human));
	await assert.rejects(bad.api.scopes(human));
	await assert.rejects(bad.change(next(["decide"], 0)));
	assert.equal(bad.state().policyRevision, 0);
	const fresh = fixture(visible(next([], 0), false));
	assert.equal((await fresh.read(human)).enrolled, false);
	await assert.rejects(fresh.change(next(["decide"], 0)));
	const off = await fixture().read(human);
	assert.deepEqual([off.mode, off.enrolled, off.policyRevision], ["off", true, 2]);
});

test("516 exact pair: only allow the first dry request through; stale policy stops before dispatch", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	const ok = await f.api.evaluate(worker, first);
	assert.deepEqual(ok, { auditId, status: "would_allow", executed: false });
	await assert.rejects(f.api.evaluate(worker, stale), /unavailable/);
	assert.deepEqual(f.requests, [{ dashboard: "desk", ...first }]);
});

test("no authority by default; only the signed-in operator may see or change policy", async () => {
	const f = fixture();
	await assert.rejects(delegation("desk").evaluate(worker, first));
	for (const ctx of [
		{},
		worker,
		{ principal: { kind: "server" } },
		{ principal: { ...human.principal, person: "other" } },
		{ principal: { ...human.principal, signIn: undefined } },
	]) {
		await assert.rejects(f.api.scopes(ctx));
		await assert.rejects(f.read(ctx));
		await assert.rejects(f.change(next(["resume"]), ctx));
	}
	assert.equal(f.opens(), 0);
	assert.deepEqual(await f.api.scopes(human), [{ layer: "demo", workflow: "check" }]);
	assert.equal((await f.read(human)).enabled, false);
});

test("no fallback for a person, server, viewer, wrong thing, wrong workflow or spoofed actor", async () => {
	const f = fixture();
	for (const ctx of [
		{},
		human,
		{ principal: { kind: "server" } },
		{ principal: { kind: "worker", session: "other" } },
	]) {
		await assert.rejects(f.api.evaluate(ctx, first));
	}
	await assert.rejects(delegation("other", f.binding).evaluate(worker, first));
	for (const bad of [
		{ dashboard: "desk" },
		{ principal },
		{ who: operator },
		{ actor: principal },
		{ layer: "other" },
		{ workflow: "other" },
		{ layer: "*" },
		{ approval: true },
		{ items: [] },
		{ force: true },
		{ text: "override" },
	]) {
		await assert.rejects(f.api.evaluate(worker, { ...first, ...bad }));
	}
	assert.equal(f.opens(), 0);
});

test("shared session, missing port, unisolated or confused deputy fail even with right worker ID", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	for (const override of [
		{ singleton: false },
		{ isolated: false },
		{ subject: operator },
		{ subject: "worker:else" },
	]) {
		f.hooks.bind = (p) => ({ ...p, ...override }) as Port;
		await assert.rejects(f.api.evaluate(worker, first));
	}
	f.hooks.bind = () => undefined;
	await assert.rejects(f.api.evaluate(worker, first));
	assert.equal(f.requests.length, 0);
});

test("ambiguous or wildcard registration fails before opening port", async () => {
	const f = fixture();
	for (const scopes of [[], [scope, scope], [{ ...scope, workflow: "*" }], [{ ...scope, dashboard: "other" }]]) {
		await assert.rejects(delegation("desk", { ...f.binding, scopes }).evaluate(worker, first));
	}
	assert.equal(f.opens(), 0);
});

test("pinned principal, typed action set, exact CAS, positive readback and immediate off", async () => {
	const f = fixture();
	const valid = next(["decide", "resume"]);
	for (const bad of [
		{ principal: "worker:other" },
		{ principal: operator },
		{ actions: ["*"] },
		{ actions: [] },
		{ enabled: 1 },
		{ enabled: false },
		{ policyRevision: true },
		{ policyRevision: 1 },
		{ actions: ["resume", "resume"] },
	]) {
		await assert.rejects(f.change({ ...valid, ...bad }));
	}
	assert.equal(f.state().policyRevision, 2);
	assert.deepEqual(await f.change(valid), {
		...visible({ ...valid, policyRevision: 3 }),
		mergeAvailable: false,
		lastOutcome: null,
	});
	await assert.rejects(f.change(valid));
	const off = await f.change(next([], 3));
	assert.deepEqual(off.effectiveActions, []);
	assert.equal(off.enabled, false);
	assert.equal(off.policyRevision, 4);
	await assert.rejects(f.api.evaluate(worker, { ...first, policyRevision: 4 }));
	assert.equal(f.requests.length, 0);
});

test("disabled retained selections rejected; reserve final CAS for off", async () => {
	const f = fixture();
	const last = Number.MAX_SAFE_INTEGER - 1;
	f.hooks.read = () => ({ ...visible(next(["resume"], last)), enabled: false });
	await assert.rejects(f.read(human));
	f.hooks.read = () => visible(next([], last));
	await assert.rejects(f.change(next(["decide"], last)));
	await assert.rejects(f.api.evaluate(worker, { ...first, action: "resume", policyRevision: last }));
	assert.equal(f.requests.length, 0);
});

test("CAS races or unexpected mutation never confirm a policy write", async () => {
	const f = fixture();
	f.hooks.after = (result) => {
		f.hooks.read = () => ({ ...f.state(), policyRevision: 4 });
		return result;
	};
	await assert.rejects(f.change(next(["resume"])));
	const g = fixture();
	g.hooks.after = () => ({ ...g.state(), actions: ["publish-pr"], effectiveActions: ["publish-pr"] });
	await assert.rejects(g.change(next(["decide"])));
});

test("malformed policy, conflicting watcher, extra effective actions and unavailable authority", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	for (const bad of [
		{ effectiveActions: ["resume"] },
		{ principal: "worker:other" },
		{ policyRevision: 0 },
		{ effectiveActions: [] },
		{ enabled: false },
		{ actions: ["decide", "decide"] },
		{ who: "operator" },
	]) {
		f.hooks.read = () => ({ ...f.state(), ...bad });
		await assert.rejects(f.api.evaluate(worker, first));
	}
	assert.equal(f.requests.length, 0);
});

test("positive decisions do not enable resume, publish, merge, indirect operations or generic ship", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	for (const action of [
		"resume",
		"publish-pr",
		"publish_pr",
		"merge",
		"ship",
		"alter",
		"integrate",
		"bulk",
		"restart",
	]) {
		await assert.rejects(f.api.evaluate(worker, { ...first, action, ...(action === "merge" ? { pr: 1 } : {}) }));
	}
	assert.equal(f.requests.length, 0);
});

test("680: attributed approve is a fifth gate-bound closed dry action, never a person or effect", async () => {
	const f = fixture(visible(next(["approve"], 1)));
	const call = { ...first, action: "approve" as const, gate: "ask-human" as const };
	assert.deepEqual(await f.api.evaluate(worker, call), { auditId, status: "would_allow", executed: false });
	assert.deepEqual(f.requests, [{ dashboard: "desk", ...call }]);
	for (const bad of [
		{ ...first, action: "approve" },
		{ ...call, gate: "wrong" },
		{ ...call, gate: "publication-gate" },
		{ ...call, gate: true },
		{ ...call, pr: 17 },
		{ ...call, who: operator },
		{ ...call, approver: operator },
		{ ...call, kind: "ask-human" },
		{ ...call, route: "ship" },
		{ ...first, action: "decide", gate: "ask-human" },
		{ ...first, action: "resume", gate: "publication" },
		{ ...first, action: "publish-pr", gate: "ask-human" },
	])
		await assert.rejects(f.api.evaluate(worker, bad));
	assert.equal(f.requests.length, 1);
	const both = fixture(visible(next(["approve"], 1)));
	await both.api.evaluate(worker, { ...call, gate: "publication" });
	assert.equal((both.requests[0] as Request).gate, "publication");
});

test("515/517: publication separate; missing merge proof blocks even when AL reports effective", async () => {
	const f = fixture(visible(next(["publish-pr"], 1)));
	await f.api.evaluate(worker, { ...first, action: "publish-pr" });
	// V2 may request merge, but independent readiness remains necessary for evaluation.
	f.hooks.read = () => visible(next(["merge"], 1));
	const merge = { ...first, action: "merge", pr: 17 };
	for (const k of Object.keys(ready)) {
		f.hooks.bind = (p) => ({ ...p, mergeReadiness: async () => ({ ...ready, [k]: false }) });
		assert.equal((await f.api.read(human, "demo", "check", true)).mergeAvailable, false);
		await assert.rejects(f.api.evaluate(worker, merge));
	}
	assert.equal(f.requests.length, 1);
});

test("hypothetical isolated opt-in merge dry check requires explicit PR; does not enable publication", async () => {
	const f = fixture();
	f.hooks.bind = (p) => ({ ...p, mergeReadiness: async () => ready });
	const { policyRevision } = await f.change(next(["merge"]));
	const current = { ...first, policyRevision };
	for (const pr of [null, 0, true, undefined, "17", 1.5])
		await assert.rejects(f.api.evaluate(worker, { ...current, action: "merge", pr }));
	await assert.rejects(f.api.evaluate(worker, { ...current, action: "publish-pr" }));
	const receipt = await f.api.evaluate(worker, { ...current, action: "merge", pr: 17 });
	assert.equal(receipt.executed, false);
	assert.equal(f.requests.length, 1);
});

test("invalid and missing attempt, revision, refs, item, digest, request and unexpected PR", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	for (const key of Object.keys(first)) {
		const malformed: Record<string, unknown> = { ...first };
		delete malformed[key];
		await assert.rejects(f.api.evaluate(worker, malformed));
	}
	for (const bad of [
		{ attemptId: "" },
		{ itemId: "*" },
		{ head: "A".repeat(40) },
		{ tree: "0".repeat(40) },
		{ base: "ref" },
		{ requestId: "x y" },
		{ revision: true },
		{ policyRevision: 2 ** 53 },
		{ evidenceDigest: "d" },
		{ runId: "no" },
		{ runId: "00000000" },
		{ itemId: "a:b" },
		{ attemptId: "x".repeat(129) },
		{ pr: 17 },
		{ gate: "ask-human" },
	])
		await assert.rejects(f.api.evaluate(worker, { ...first, ...bad }));
	assert.equal(f.requests.length, 0);
});

test("receipt must bind every field and audit digest; interrupted or changed policy is never success", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	for (const k of [...Object.keys(first), "dashboard", "auditId", "status", "executed", "reason"]) {
		f.hooks.answer = (v) => ({ ...v, [k]: null });
		await assert.rejects(f.api.evaluate(worker, first));
	}
	f.hooks.answer = (v) => ({ ...v, executed: true });
	await assert.rejects(f.api.evaluate(worker, first));
	f.hooks.answer = (v) => ({ ...v, status: "blocked", reason: "held" });
	assert.deepEqual(await f.api.evaluate(worker, first), { status: "blocked", executed: false, auditId });
	f.hooks.answer = (v) => {
		f.hooks.read = () => visible(next([], 2));
		return v;
	};
	await assert.rejects(f.api.evaluate(worker, first));
});

test("537: only eligible can allow, and only the 31 agreed denials can block", async () => {
	const f = fixture(visible(next(["decide"], 1)));
	const denials =
		"release-protected no-change not-pr-only wrong-pr ci-not-current review-required review-not-independent-or-current missing-evidence evidence-drift target-drift stale-evidence person-only held unsafe-or-revoked unsupported-disposition unbound-input unknown-author own-work checks-not-current unexpected-release missing-admission-or-readback invalid-merge-readback spent-or-revoked request-conflict disabled stale-policy not-allowed unavailable invalid-clock invalid-evidence already-considered".split(
			" ",
		);
	assert.equal(new Set(denials).size, 31);
	for (const reason of denials) {
		f.hooks.answer = (v) => ({ ...v, reason, status: "would_allow" });
		await assert.rejects(f.api.evaluate(worker, first));
		f.hooks.answer = (v) => ({ ...v, reason, status: "blocked" });
		assert.deepEqual(await f.api.evaluate(worker, first), { status: "blocked", auditId, executed: false });
	}
	for (const status of ["blocked", "would_allow"]) {
		for (const reason of [
			"",
			"unknown",
			"Eligible",
			"eligible ",
			"stale-policy\n",
			...(status === "blocked" ? ["eligible"] : []),
		]) {
			f.hooks.answer = (v) => ({ ...v, reason, status });
			await assert.rejects(f.api.evaluate(worker, first));
		}
	}
});

test("537: a sibling route with identical actor and revision is never a policy authority", async () => {
	for (const field of ["dashboard", "layer", "workflow"]) {
		const sibling = { ...scope, [field]: "sibling" };
		const f = fixture(visible(next(["decide"], 1)));
		f.hooks.bind = (p) => ({ ...p, scope: sibling });
		await assert.rejects(f.read(human));
		await assert.rejects(f.change(next([], 1)));
		await assert.rejects(f.api.evaluate(worker, first));
		assert.equal(f.requests.length, 0);
		assert.equal(f.state().policyRevision, 1);
		f.hooks.bind = (p) => p;
		for (const wrong of ["sibling", undefined]) {
			f.hooks.read = () => ({ ...f.state(), [field]: wrong });
			await assert.rejects(f.read(human));
			await assert.rejects(f.change(next([], 1)));
			await assert.rejects(f.api.evaluate(worker, first));
			assert.equal(f.requests.length, 0);
			assert.equal(f.state().policyRevision, 1);
		}
		const g = fixture();
		g.hooks.after = () => ({ ...g.state(), ...sibling });
		await assert.rejects(g.change(next(["decide"])));
		const h = fixture();
		h.hooks.after = (result) => {
			h.hooks.read = () => ({ ...h.state(), ...sibling });
			return result;
		};
		await assert.rejects(h.change(next(["decide"])));
	}
});

test("537: authenticate route again immediately before CAS after a suspended read", async () => {
	const f = fixture();
	f.hooks.bind = (p) => {
		const route = { ...scope };
		return {
			...p,
			scope: route,
			async readPolicy(s) {
				const state = await p.readPolicy(s);
				route.workflow = "sibling";
				return state;
			},
		};
	};
	await assert.rejects(f.change(next(["decide"])));
	assert.equal(f.state().policyRevision, 2);
});

test("537: lost CAS response is unknown, no implicit retry or inference of success", async () => {
	const f = fixture();
	let attempts = 0;
	f.hooks.after = () => {
		attempts++;
		throw new Error("lost");
	};
	await assert.rejects(f.change(next(["decide"])), /lost/);
	assert.equal(attempts, 1);
	const observed = await f.read(human);
	assert.deepEqual(observed, { ...visible(next(["decide"], 3)), mergeAvailable: false, lastOutcome: null });
	await assert.rejects(f.change(next(["decide"])));
	assert.equal(attempts, 1);
	f.hooks.after = (v) => v;
	assert.equal((await f.change(next([], observed.policyRevision))).enabled, false);
});

test("537: read, nonmerge updates/checks and off never probe merge readiness", async () => {
	const f = fixture(visible(next(["decide", "resume", "publish-pr", "approve"], 1)));
	let probes = 0;
	f.hooks.bind = (p) => ({
		...p,
		async mergeReadiness() {
			probes++;
			throw new Error("unavailable");
		},
	});
	await f.read(human);
	for (const action of ["decide", "resume", "publish-pr", "approve"])
		await f.api.evaluate(worker, { ...first, action, ...(action === "approve" ? { gate: "ask-human" } : {}) });
	assert.equal((await f.change(next([], 1))).enabled, false);
	await f.change(next(["decide", "resume", "publish-pr", "approve"], 2));
	assert.equal(probes, 0);
});

test("537: concurrent off during final merge probe prevents returning stale would_allow", async () => {
	const f = fixture(visible(next(["merge"], 1)));
	let suspend!: () => void;
	let resume!: () => void;
	const suspended = new Promise<void>((done) => {
		suspend = done;
	});
	const released = new Promise<void>((done) => {
		resume = done;
	});
	let probes = 0;
	f.hooks.bind = (p) => ({
		...p,
		async mergeReadiness() {
			if (++probes === 2) {
				suspend();
				await released;
			}
			return ready;
		},
	});
	const result = f.api.evaluate(worker, { ...first, action: "merge", pr: 17 });
	await suspended;
	assert.equal(f.requests.length, 1);
	const off = await f.change(next([], 1));
	assert.equal(off.enabled, false);
	assert.equal(off.policyRevision, 2);
	assert.equal(probes, 2);
	resume();
	await assert.rejects(result, /unavailable/);
});

test("574: A/B enrollment exposes only independently authenticated and authorized B", async () => {
	const f = fixture();
	const sibling = { ...scope, workflow: "hidden" };
	for (const scopes of [
		[sibling, scope],
		[scope, sibling],
	]) {
		const api = delegation<Context>("desk", {
			...f.binding,
			scopes,
			async open(ctx, route) {
				if (route.workflow === "hidden") return undefined;
				return f.binding.open(ctx, route);
			},
		});
		assert.deepEqual(await api.scopes(human), [{ layer: "demo", workflow: "check" }]);
		await assert.rejects(api.read(human, "demo", "hidden"));
	}
});

test("574: fresh read then off completes while post-CAS merge probe is suspended", async () => {
	const f = fixture();
	let suspend!: () => void;
	let resume!: () => void;
	const suspended = new Promise<void>((done) => {
		suspend = done;
	});
	const released = new Promise<void>((done) => {
		resume = done;
	});
	let probes = 0;
	f.hooks.bind = (p) => ({
		...p,
		async mergeReadiness() {
			if (++probes === 2) {
				suspend();
				await released;
			}
			return ready;
		},
	});
	const save = f.change({ ...next(verbs), mode: "automatic" });
	await suspended;
	const observed = await f.read(human);
	assert.equal(observed.mode, "automatic");
	assert.equal(observed.policyRevision, 3);
	assert.equal((await f.change(next([], observed.policyRevision))).mode, "off");
	assert.equal(probes, 2);
	resume();
	await assert.rejects(save);
	assert.equal((await f.read(human)).mode, "off");
});

test("v2: authenticated automatic enrollment requires no human CAS; each effective action is independent", async () => {
	const f = fixture();
	const enrolled = visible({ ...next(verbs, 1), mode: "automatic" }, true, ["decide", "publish-pr"]);
	f.hooks.read = () => enrolled;
	const policy = await f.read(human);
	assert.deepEqual(policy.actions, verbs);
	assert.deepEqual(policy.inactiveReasons, {
		resume: "unavailable",
		merge: "unavailable",
		approve: "unavailable",
	});
	assert.equal(policy.lastOutcome, null);
	await f.api.evaluate(worker, first);
	const last = (await f.read(human)).lastOutcome;
	assert.deepEqual(last, { action: "decide", policyRevision: 1, status: "would_allow", auditId });
	await assert.rejects(f.api.evaluate(worker, { ...first, action: "resume" }));
	await assert.rejects(f.api.evaluate(worker, { ...first, action: "merge", pr: 3 }));
	await f.api.evaluate(worker, { ...first, action: "publish-pr" });
	assert.equal(f.requests.length, 2);
	assert.equal((await f.read(human)).lastOutcome?.action, "publish-pr");
	f.hooks.read = () => visible(next([], 2));
	assert.equal((await f.read(human)).lastOutcome, null);
	assert.equal(f.state().policyRevision, 2); // no implicit client write
});

test("v2: manual, off and restart never bootstrap or resurrect automatic", async () => {
	const f = fixture();
	await f.change({ ...next(verbs), mode: "automatic" });
	await f.change({ ...next([], 3), mode: "manual" });
	await assert.rejects(f.api.evaluate(worker, { ...first, policyRevision: 4 }));
	assert.equal((await f.read(human)).inactiveReasons.decide, "manual");
	await f.change(next([], 4));
	const restarted = delegation("desk", f.binding);
	assert.equal((await restarted.read(human, "demo", "check")).mode, "off");
	await assert.rejects(restarted.evaluate(worker, { ...first, policyRevision: 5 }));
	assert.equal(f.state().policyRevision, 5);
	assert.equal(f.requests.length, 0);
});

test("v2: missing, incoherent or revoked enrollment, wrong order and unknown reason fail closed", async () => {
	const f = fixture();
	const enrolled = visible({ ...next(verbs, 1), mode: "automatic" });
	for (const bad of [
		{ enrolled: false },
		{ enrolled: undefined },
		{ mode: "manual" },
		{ actions: ["decide"] },
		{ actions: [...verbs].reverse() },
		{ effectiveActions: ["decide"] },
		{ inactiveReasons: { decide: "manual" } },
		{
			effectiveActions: [],
			inactiveReasons: {
				decide: "unknown",
				merge: "unavailable",
				resume: "unavailable",
				"publish-pr": "unavailable",
				approve: "unavailable",
			},
		},
	]) {
		f.hooks.read = () => ({ ...enrolled, ...bad });
		await assert.rejects(f.api.evaluate(worker, first));
	}
	f.hooks.read = () => visible({ ...next(verbs, 1), mode: "automatic" }, false);
	await assert.rejects(f.change(next(["decide"], 1)));
	await assert.rejects(f.api.evaluate(worker, first));
	assert.equal(f.requests.length, 0);
	f.hooks.read = () => enrolled;
	f.hooks.answer = (v) => {
		f.hooks.read = () => visible({ ...next(verbs, 1), mode: "automatic" }, false);
		return v;
	};
	await assert.rejects(f.api.evaluate(worker, first));
	assert.equal((await f.read(human)).lastOutcome, null);
});

// Synthetic isolated peer. It never trusts a subject from the request and never accesses a real pipe.
function sorted(v: unknown): string {
	if (v === null || typeof v !== "object") return JSON.stringify(v);
	if (Array.isArray(v)) return "[" + v.map(sorted).join(",") + "]";
	return (
		"{" +
		Object.entries(v)
			.sort(([a], [b]) => (a < b ? -1 : a === b ? 0 : 1))
			.map(([key, val]) => JSON.stringify(key) + ":" + sorted(val))
			.join(",") +
		"}"
	);
}
function signedFixture() {
	const { publicKey, privateKey } = generateKeyPairSync("ed25519");
	const methods: string[] = [];
	const sha = (s: string) => createHash("sha256").update(s).digest("hex");
	let state = visible({ ...next(verbs, 1), mode: "automatic" });
	const hooks = {
		reply: (message: Record<string, unknown>) => message,
		wire: (line: string) => line,
	};
	const broker: BrokerHost<Context> = {
		dashboard: scope.dashboard,
		scopes: [scope],
		operator,
		watcher: principal,
		verificationKey: publicKey,
		async claim(ctx) {
			// Object identity stands for the single-use independent invocation witness in this fixture.
			if (ctx !== human && ctx !== worker) return undefined;
			let ticket: Record<string, unknown> | undefined;
			return new Duplex({
				read() {},
				write(data, _encoding, done) {
					const line = data.toString().trimEnd();
					const frame = JSON.parse(line);
					assert.equal(line, sorted(frame));
					assert.deepEqual(frame.scope, scope);
					assert.equal(frame.protocol, "al-standin-v3");
					let result: unknown = null;
					if (!ticket) {
						assert.deepEqual(Object.keys(frame), ["nonce", "protocol", "requestDigest", "scope"]);
						ticket = frame;
					} else {
						assert.equal(frame.nonce, ticket.nonce);
						assert.equal(sha(line), ticket.requestDigest);
						methods.push(frame.method);
						if (frame.method === "readPolicy") result = state;
						else if (frame.method === "setPolicy" && ctx === human) {
							assert.equal(frame.payload.policyRevision, state.policyRevision);
							state = visible({ ...frame.payload, policyRevision: state.policyRevision + 1 });
							result = state;
						} else if (frame.method === "requestAction" && ctx === worker) {
							result = { ...frame.payload, status: "would_allow", reason: "eligible", auditId, executed: false };
						} else if (frame.method === "mergeReadiness") result = ready;
						else assert.fail("not an allowed operation");
					}
					const message = hooks.reply({
						...ticket,
						subject: ctx === human ? operator : principal,
						isolated: true,
						singleton: true,
						signInDigest: ctx === human ? sha(human.principal.signIn) : null,
						expires: Date.now() + 2000,
						phase: result ? "result" : "ready",
						result,
					});
					const signature = sign(null, Buffer.from(sorted(message)), privateKey).toString("hex");
					const raw = Buffer.from(hooks.wire(sorted({ ...message, signature })) + "\n");
					this.push(raw.subarray(0, 17));
					this.push(raw.subarray(17));
					done();
				},
			});
		},
	};
	const authority = signedAuthority(broker);
	return { api: delegation("desk", authority), methods, hooks, broker };
}

test("v2: real Ed25519 challenge, framed stream, isolated worker and operator CAS, no actor claims", async () => {
	const { api, methods } = signedFixture();
	await assert.rejects(api.evaluate({ ...worker }, first)); // same session, no witness
	await assert.rejects(api.read({ ...human }, "demo", "check"));
	assert.deepEqual(methods, []);
	const receipt = await api.evaluate(worker, first);
	assert.deepEqual(receipt, { auditId, status: "would_allow", executed: false });
	assert.deepEqual(methods, ["readPolicy", "requestAction", "readPolicy"]);
	const readback = await api.read(human, "demo", "check", true);
	assert.equal(readback.mergeAvailable, true);
	assert.equal(readback.lastOutcome?.auditId, auditId);
	const off = await api.update(human, "demo", "check", next([], 1));
	assert.equal(off.mode, "off");
	assert.equal(off.lastOutcome, null);
	await assert.rejects(api.evaluate(worker, first));
	assert.equal(methods.filter((m) => m === "setPolicy").length, 1);
});

test("v2: signed but stale, unbound, unisolated or misrouted hello fails before payload", async () => {
	for (const override of [
		{ scope: { ...scope, workflow: "other" } },
		{ subject: operator },
		{ singleton: false },
		{ isolated: false },
		{ nonce: "a".repeat(64) },
		{ requestDigest: "b".repeat(64) },
		{ expires: 10 },
		{ expires: Date.now() + 60000 },
		{ phase: "result" },
		{ signInDigest: "unknown" },
		{ unexpected: true },
	]) {
		const { api, hooks, methods } = signedFixture();
		hooks.reply = (v) => ({ ...v, ...override });
		await assert.rejects(api.evaluate(worker, first));
		assert.deepEqual(methods, []);
	}
});

test("v2: forged, duplicate, oversized and replayed envelopes fail; wrong broker key never gets payload", async () => {
	for (const corrupt of [
		(s: string) => s.replace(/"signature":"[a-f0-9]+"/, '"signature":"' + "0".repeat(128) + '"'),
		(s: string) => '{"scope":null,' + s.slice(1),
		() => "a".repeat(32768),
		(s: string) => s + "\n" + s,
	]) {
		const { api, hooks, methods } = signedFixture();
		hooks.wire = corrupt;
		await assert.rejects(api.evaluate(worker, first));
		assert.deepEqual(methods, []);
	}
	const { api, methods, hooks, broker } = signedFixture();
	const wrong = signedAuthority({ ...broker, verificationKey: generateKeyPairSync("ed25519").publicKey });
	await assert.rejects(delegation("desk", wrong).evaluate(worker, first));
	assert.deepEqual(methods, []);
	let saved = "";
	hooks.wire = (line) => {
		if (!saved) saved = line;
		return saved;
	};
	await assert.rejects(api.evaluate(worker, first));
	assert.deepEqual(methods, ["readPolicy"]);
	await assert.rejects(api.evaluate(worker, first));
	assert.deepEqual(methods, ["readPolicy"]);
});

// Exact synthetic bytes from AL Hub579/Hub680. Each case is an independent guard scenario, not an ordered replay.
test("575/680: automatic zte v3 cross-port receipts for merge and attributed gate approval", async () => {
	const raw = `{
  "policy": {
    "dashboard": "desk",
    "layer": "demo",
    "workflow": "zte",
    "principal": "worker:watcher-a",
    "enabled": true,
    "policyRevision": 1,
    "actions": [
      "decide",
      "resume",
      "publish-pr",
      "merge",
      "approve"
    ],
    "effectiveActions": [
      "decide",
      "resume",
      "publish-pr",
      "merge",
      "approve"
    ],
    "mode": "automatic",
    "enrolled": true,
    "inactiveReasons": {}
  },
  "receipts": [
    {
      "dashboard": "desk",
      "layer": "demo",
      "workflow": "zte",
      "runId": "a1b2c3d4",
      "revision": 7,
      "itemId": "item-alpha",
      "attemptId": "attempt-alpha",
      "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "tree": "cccccccccccccccccccccccccccccccccccccccc",
      "action": "merge",
      "policyRevision": 1,
      "pr": 42,
      "requestId": "request-00000001",
      "evidenceDigest": "dee6eb96415356e0bb620f6b3d4ebb1e9e99bc2f589d7649030893988ced3b3c",
      "status": "would_allow",
      "reason": "eligible",
      "auditId": "72df32c0035f174920c7baa681f9940492a1d44a578306ae45c1894190c64121",
      "executed": false
    },
    {
      "dashboard": "desk",
      "layer": "demo",
      "workflow": "zte",
      "runId": "a1b2c3d4",
      "revision": 7,
      "itemId": "item-alpha",
      "attemptId": "attempt-alpha",
      "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "tree": "cccccccccccccccccccccccccccccccccccccccc",
      "action": "merge",
      "policyRevision": 1,
      "pr": 42,
      "requestId": "request-00000002",
      "evidenceDigest": "04f53784d369dc4211f415016bb4de5612f42c2f7f589648f0a372d4cc92ea49",
      "status": "blocked",
      "reason": "ci-not-current",
      "auditId": "883ff675006aa875b7bca6abbf2e3b33fe1ce7e4bf27217dbef742148109836e",
      "executed": false
    },
    {
      "dashboard": "desk",
      "layer": "demo",
      "workflow": "zte",
      "runId": "a1b2c3d4",
      "revision": 7,
      "itemId": "item-alpha",
      "attemptId": "attempt-alpha",
      "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "tree": "cccccccccccccccccccccccccccccccccccccccc",
      "action": "merge",
      "policyRevision": 1,
      "pr": 42,
      "requestId": "request-00000003",
      "evidenceDigest": "dee6eb96415356e0bb620f6b3d4ebb1e9e99bc2f589d7649030893988ced3b3c",
      "status": "blocked",
      "reason": "invalid-merge-readback",
      "auditId": "9c27b46723edc5194d357af444be6d3f2076c61a4c72e5bf2fe1cc6b30b07fa5",
      "executed": false
    },
    {
      "dashboard": "desk",
      "layer": "demo",
      "workflow": "zte",
      "runId": "a1b2c3d4",
      "revision": 7,
      "itemId": "item-alpha",
      "attemptId": "attempt-alpha",
      "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "tree": "cccccccccccccccccccccccccccccccccccccccc",
      "action": "merge",
      "policyRevision": 1,
      "pr": 42,
      "requestId": "request-00000004",
      "evidenceDigest": "bccecd1c7c70fefc026ebdae9afcb9c21479c54e0c7c2d87fe947af789a9f2da",
      "status": "blocked",
      "reason": "unsafe-or-revoked",
      "auditId": "1354c860d7fd6218483d611d5a7a4fb7debf5d73f2029a586aa6416a7d795ead",
      "executed": false
    },
    {
      "dashboard": "desk",
      "layer": "demo",
      "workflow": "zte",
      "runId": "a1b2c3d4",
      "revision": 7,
      "itemId": "item-alpha",
      "attemptId": "attempt-alpha",
      "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "tree": "cccccccccccccccccccccccccccccccccccccccc",
      "action": "approve",
      "policyRevision": 1,
      "gate": "ask-human",
      "requestId": "request-00000005",
      "evidenceDigest": "c1ba4e04a8fadf278549f4871d211f8c5c95bdfd167966ac5a9f05efb8bc4037",
      "status": "would_allow",
      "reason": "eligible",
      "auditId": "b5265c3dba505cdf304c3be4b596e5e43e335b0ac7d16fc58355fb7498240a23",
      "executed": false
    },
    {
      "dashboard": "desk",
      "layer": "demo",
      "workflow": "zte",
      "runId": "a1b2c3d4",
      "revision": 7,
      "itemId": "item-alpha",
      "attemptId": "attempt-alpha",
      "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "tree": "cccccccccccccccccccccccccccccccccccccccc",
      "action": "approve",
      "policyRevision": 1,
      "gate": "publication",
      "requestId": "request-00000006",
      "evidenceDigest": "22625c62a6d5f41495dded7228c4d94303a2f89b8b6bed8a4cc556d3117ee89a",
      "status": "would_allow",
      "reason": "eligible",
      "auditId": "ac389232451b86d356b4fbc05663eb7530e4708db14cf6c6b2415b4db05ad159",
      "executed": false
    }
  ]
}`;
	assert.equal(
		createHash("sha256").update(raw).digest("hex"),
		"edc5d6c8832d84dd2fe0776918ca13ae19ca713dc1195bbacadc92444ca879bd",
	);
	const { policy, receipts } = JSON.parse(raw);
	assert.deepEqual(
		receipts.map((r: { reason: string }) => r.reason),
		["eligible", "ci-not-current", "invalid-merge-readback", "unsafe-or-revoked", "eligible", "eligible"],
	);
	for (const receipt of receipts) {
		const { dashboard, status, reason, auditId, executed, ...args } = receipt;
		const target = { dashboard, layer: "demo", workflow: "zte" };
		const api = delegation<Context>(dashboard, {
			dashboard,
			operator,
			watcher: principal,
			scopes: [target],
			async open(ctx, route) {
				assert.deepEqual(route, target);
				return {
					subject: ctx === worker ? principal : operator,
					scope: target,
					isolated: true,
					singleton: true,
					async readPolicy(s) {
						assert.deepEqual(s, target);
						return policy;
					},
					async setPolicy() {
						assert.fail("automatic admission must not write policy");
					},
					async mergeReadiness() {
						return ready;
					},
					async requestAction(s, req) {
						assert.deepEqual(s, target);
						assert.deepEqual(req, { dashboard, ...args });
						return receipt;
					},
				};
			},
		});
		const result = await api.evaluate(worker, args);
		assert.equal(status, reason === "eligible" ? "would_allow" : "blocked");
		assert.equal(executed, false);
		assert.deepEqual(result, { status, auditId, executed });
		const observed = await api.read(human, "demo", "zte");
		assert.equal(observed.mode, "automatic");
		assert.equal(observed.lastOutcome?.auditId, auditId);
	}
});

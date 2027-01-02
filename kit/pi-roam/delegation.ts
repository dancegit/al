// Server-only delegation boundary. The default plugin supplies NO authority. This version can
// evaluate a dry run, never execute a run or pass an ambient DashboardClient to a delegate.
export const verbs = ["decide", "resume", "publish-pr", "merge", "approve"] as const;
export type Verb = (typeof verbs)[number];
export type Scope = { dashboard: string; layer: string; workflow: string };
export type Mode = "automatic" | "custom" | "manual" | "off";
type Inactive = "off" | "manual" | "not-selected" | "unenrolled" | "unavailable";
export type Change = { principal: string; mode: Mode; enabled: boolean; actions: Verb[]; policyRevision: number };
export type Policy = Change & {
	enrolled: boolean;
	effectiveActions: Verb[];
	inactiveReasons: Partial<Record<Verb, Inactive>>;
};
type Outcome = { action: Verb; policyRevision: number; status: "would_allow" | "blocked"; auditId: string };
export type Request = Scope & {
	action: Verb;
	runId: string;
	revision: number;
	itemId: string;
	attemptId: string;
	head: string;
	tree: string;
	base: string;
	policyRevision: number;
	evidenceDigest: string;
	requestId: string;
	pr?: number;
	gate?: "ask-human" | "publication";
};

// A port is bound out of band to a single authenticated subject for one call. The authority must
// independently check scope, revocation, CAS, uniqueness, custody, gates and replay under its lock.
// A shared session is NOT a singleton. No port from request data, agentReview, URL or bearer config.
export interface Port {
	readonly subject: string;
	readonly scope: Readonly<Scope>; // authenticated route attestation, not a URL or client echo
	readonly isolated: true;
	readonly singleton: true;
	// Independently verified at the broker for this exact scope, NOT a user preference.
	mergeReadiness?(scope: Scope): Promise<{
		standingPermission: boolean;
		reviewedLayerException: boolean;
		atomicRemoteHeadAndBase: boolean;
	}>;
	readPolicy(scope: Scope): Promise<unknown>;
	setPolicy(scope: Scope, change: Change): Promise<unknown>;
	requestAction(scope: Scope, request: Request): Promise<unknown>;
}
export interface Authority<C> {
	readonly dashboard: string;
	readonly operator: string; // host-pinned person:<id>, not the UI display name
	readonly watcher: string; // host-pinned worker:<session>, not user input
	readonly scopes: readonly Scope[];
	open(context: C, scope: Readonly<Scope>): Promise<Port | undefined>; // trusted independent attestation or no port
}
type Context = { readonly principal?: { kind: string; person?: string; signIn?: string; session?: string } | null };
type Raw = Record<string, unknown>;
function check(ok: unknown): asserts ok {
	if (!ok) throw new Error("Delegation unavailable or changed");
}
function exact(value: unknown, fields: string[]): asserts value is Raw {
	check(value && typeof value === "object" && !Array.isArray(value));
	check(Object.keys(value).length === fields.length && fields.every((k) => Object.hasOwn(value, k)));
}
function id(value: unknown): value is string {
	return typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(value);
}
function positive(v: unknown): v is number {
	return typeof v === "number" && Number.isSafeInteger(v) && v > 0;
}
function hash(v: unknown, length: number): v is string {
	return typeof v === "string" && v.length === length && /^[0-9a-f]+$/.test(v) && !/^0+$/.test(v);
}
function actions(v: unknown): Verb[] {
	check(Array.isArray(v) && v.length <= verbs.length);
	const unique = verbs.filter((a) => v.includes(a));
	check(unique.length === v.length && unique.every((a, i) => a === v[i]));
	return unique;
}
const policyFields = ["principal", "mode", "enabled", "actions", "policyRevision"];
const scopeFields = ["dashboard", "layer", "workflow"];
function matches(value: unknown, scope: Scope) {
	exact(value, scopeFields);
	check(value.dashboard === scope.dashboard && value.layer === scope.layer && value.workflow === scope.workflow);
}
function fields(value: Raw, watcher: string): Change {
	check(value.principal === watcher && typeof value.enabled === "boolean");
	check(value.policyRevision === 0 || positive(value.policyRevision));
	const selected = actions(value.actions);
	const mode = value.mode;
	check(mode === "automatic" || mode === "custom" || mode === "manual" || mode === "off");
	check(value.enabled === (mode === "automatic" || mode === "custom"));
	check(
		mode === "automatic"
			? selected.length === verbs.length
			: mode === "custom"
				? !!selected.length
				: !selected.length,
	);
	return { mode, principal: watcher, enabled: value.enabled, actions: selected, policyRevision: value.policyRevision };
}
function policy(value: unknown, watcher: string, scope: Scope): Policy {
	exact(value, [...scopeFields, ...policyFields, "effectiveActions", "inactiveReasons", "enrolled"]);
	check(value.dashboard === scope.dashboard && value.layer === scope.layer && value.workflow === scope.workflow);
	const change = fields(value, watcher);
	check(typeof value.enrolled === "boolean");
	check(change.policyRevision > 0 || (change.mode === "off" && !value.enrolled));
	const effectiveActions = actions(value.effectiveActions);
	check(
		effectiveActions.every((a) => change.actions.includes(a) && value.enrolled === true && change.policyRevision > 0),
	);
	const inactive = verbs.filter((a) => !effectiveActions.includes(a));
	exact(value.inactiveReasons, inactive);
	const inactiveReasons: Policy["inactiveReasons"] = {};
	for (const a of inactive) {
		const reason = value.inactiveReasons[a];
		const expected =
			change.mode === "off" || change.mode === "manual"
				? change.mode
				: !value.enrolled
					? "unenrolled"
					: !change.actions.includes(a)
						? "not-selected"
						: "unavailable";
		check(reason === expected);
		inactiveReasons[a] = expected;
	}
	return { ...change, enrolled: value.enrolled, effectiveActions, inactiveReasons };
}
function same(a: Policy, b: Policy): boolean {
	return (
		a.policyRevision === b.policyRevision &&
		a.principal === b.principal &&
		a.enabled === b.enabled &&
		a.mode === b.mode &&
		a.enrolled === b.enrolled &&
		a.actions.join() === b.actions.join() &&
		a.effectiveActions.join() === b.effectiveActions.join() &&
		verbs.every((v) => a.inactiveReasons[v] === b.inactiveReasons[v])
	);
}
// Hub549: fail closed on unknown future dialects as well as contradictory receipts.
const denials = new Set([
	"release-protected",
	"no-change",
	"not-pr-only",
	"wrong-pr",
	"ci-not-current",
	"review-required",
	"review-not-independent-or-current",
	"missing-evidence",
	"evidence-drift",
	"target-drift",
	"stale-evidence",
	"person-only",
	"held",
	"unsafe-or-revoked",
	"unsupported-disposition",
	"unbound-input",
	"unknown-author",
	"own-work",
	"checks-not-current",
	"unexpected-release",
	"missing-admission-or-readback",
	"invalid-merge-readback",
	"spent-or-revoked",
	"request-conflict",
	"disabled",
	"stale-policy",
	"not-allowed",
	"unavailable",
	"invalid-clock",
	"invalid-evidence",
	"already-considered",
]);
const requestFields = [
	"layer",
	"workflow",
	"action",
	"runId",
	"revision",
	"itemId",
	"attemptId",
	"head",
	"tree",
	"base",
	"policyRevision",
	"evidenceDigest",
	"requestId",
];
function requestFor(dashboard: string, raw: unknown): Request {
	const rawAction = typeof raw === "object" && raw !== null && "action" in raw ? raw.action : undefined;
	const action = verbs.find((v) => v === rawAction);
	const extra = action === "merge" ? ["pr"] : action === "approve" ? ["gate"] : [];
	exact(raw, [...requestFields, ...extra]);
	check(action && id(raw.layer) && id(raw.workflow) && id(raw.itemId) && id(raw.attemptId) && id(raw.requestId));
	check(hash(raw.runId, 8));
	check(positive(raw.revision) && positive(raw.policyRevision));
	check(hash(raw.base, 40) && hash(raw.head, 40) && hash(raw.tree, 40) && hash(raw.evidenceDigest, 64));
	const request: Request = {
		dashboard,
		layer: raw.layer,
		workflow: raw.workflow,
		action,
		runId: raw.runId,
		revision: raw.revision,
		itemId: raw.itemId,
		attemptId: raw.attemptId,
		head: raw.head,
		tree: raw.tree,
		base: raw.base,
		policyRevision: raw.policyRevision,
		evidenceDigest: raw.evidenceDigest,
		requestId: raw.requestId,
	};
	if (action === "merge") {
		check(positive(raw.pr));
		request.pr = raw.pr;
	}
	if (action === "approve") {
		const gate = raw.gate;
		check(gate === "ask-human" || gate === "publication");
		request.gate = gate;
	}
	return request;
}

export function delegation<C extends Context>(thing: string, authority?: Authority<C>) {
	// Non-authoritative, process-local display only. One entry per host-pinned scope.
	const outcomes = new Map<string, Outcome>();
	const keyOf = (s: Scope) => JSON.stringify([s.dashboard, s.layer, s.workflow]);
	function registered() {
		check(authority && id(thing) && authority.dashboard === thing);
		check(authority.operator.startsWith("person:") && id(authority.operator.slice(7)));
		check(authority.watcher.startsWith("worker:") && id(authority.watcher.slice(7)));
		check(Array.isArray(authority.scopes) && authority.scopes.length > 0);
		const seen = new Set<string>();
		for (const s of authority.scopes) {
			check(s.dashboard === thing && id(s.layer) && id(s.workflow));
			const key = `${s.layer}/${s.workflow}`;
			check(!seen.has(key));
			seen.add(key);
		}
		return authority;
	}
	async function access(ctx: C, operator: boolean, layer: string, workflow: string) {
		const auth = registered();
		const p = ctx.principal;
		const expected = operator ? auth.operator : auth.watcher;
		if (operator) check(p?.kind === "person" && id(p.person) && id(p.signIn) && `person:${p.person}` === expected);
		else check(p?.kind === "worker" && id(p.session) && `worker:${p.session}` === expected);
		check(auth.scopes.some((s) => s.layer === layer && s.workflow === workflow));
		const scope = Object.freeze({ dashboard: thing, layer, workflow });
		const port = await auth.open(ctx, scope);
		check(port);
		function authenticate() {
			check(port?.subject === expected && port.isolated === true && port.singleton === true);
			matches(port.scope, scope);
		}
		authenticate();
		const read = async (probeMerge: boolean) => {
			let mergeAvailable = false;
			if (probeMerge) {
				authenticate();
				try {
					const m = await port.mergeReadiness?.(scope);
					mergeAvailable =
						m?.standingPermission === true &&
						m.reviewedLayerException === true &&
						m.atomicRemoteHeadAndBase === true;
				} catch {
					mergeAvailable = false;
				}
			}
			// Always finish with a fresh scoped policy, after any suspended readiness probe.
			authenticate();
			const state = policy(await port.readPolicy(scope), auth.watcher, scope);
			authenticate();
			const outcome = outcomes.get(keyOf(scope));
			const lastOutcome = state.enrolled && outcome?.policyRevision === state.policyRevision ? { ...outcome } : null;
			return { ...scope, ...state, mergeAvailable: mergeAvailable && state.enrolled, lastOutcome };
		};
		return { auth, scope, port, read, authenticate };
	}
	return {
		async scopes(ctx: C) {
			const auth = registered();
			const permitted: Pick<Scope, "layer" | "workflow">[] = [];
			for (const { layer, workflow } of auth.scopes) {
				try {
					const { read } = await access(ctx, true, layer, workflow);
					await read(false);
					permitted.push({ layer, workflow });
				} catch {
					// Neither an inaccessible sibling nor its failure is disclosed.
				}
			}
			check(permitted.length);
			return permitted;
		},
		async read(ctx: C, layer: string, workflow: string, probeMerge = false) {
			const { read } = await access(ctx, true, layer, workflow);
			return read(probeMerge);
		},
		async update(ctx: C, layer: string, workflow: string, input: unknown) {
			const { auth, scope, port, read, authenticate } = await access(ctx, true, layer, workflow);
			exact(input, policyFields);
			const next = fields(input, auth.watcher);
			const merge = next.actions.includes("merge");
			const current = await read(merge);
			check(
				current.policyRevision === next.policyRevision &&
					current.policyRevision < Number.MAX_SAFE_INTEGER - Number(next.enabled),
			);
			// Automatic is a request for all five; missing readiness never grants a right.
			check(!next.enabled || current.enrolled);
			const change = { ...next, actions: [...next.actions] };
			// One CAS only. Loss or mismatch means unknown; require an explicit scoped read and review.
			authenticate();
			const written = policy(await port.setPolicy(scope, change), auth.watcher, scope);
			check(
				written.policyRevision === next.policyRevision + 1 &&
					written.enabled === next.enabled &&
					written.mode === next.mode &&
					written.actions.join() === next.actions.join(),
			);
			const confirmed = await read(merge);
			check(same(confirmed, written));
			return confirmed;
		},
		async evaluate(ctx: C, input: unknown) {
			const request = Object.freeze(requestFor(thing, input));
			const { scope, port, read, authenticate } = await access(ctx, false, request.layer, request.workflow);
			const merge = request.action === "merge";
			const before = await read(merge);
			check(!merge || before.mergeAvailable);
			check(
				before.enrolled &&
					before.enabled &&
					before.policyRevision === request.policyRevision &&
					before.effectiveActions.includes(request.action),
			);
			authenticate();
			const reply = await port.requestAction(scope, request);
			exact(reply, [...Object.keys(request), "executed", "status", "reason", "auditId"]);
			check(Object.entries(request).every(([k, v]) => reply[k] === v));
			check(reply.executed === false && (reply.status === "blocked" || reply.status === "would_allow"));
			check(typeof reply.reason === "string" && hash(reply.auditId, 64));
			check(reply.status === "would_allow" ? reply.reason === "eligible" : denials.has(reply.reason));
			const outcome: Outcome = {
				action: request.action,
				policyRevision: request.policyRevision,
				status: reply.status,
				auditId: reply.auditId,
			};
			const after = await read(merge);
			check(same(before, after) && (!merge || after.mergeAvailable));
			// No runtime free text, no capability or reusable approval token in the worker response.
			outcomes.set(keyOf(scope), outcome);
			return { status: outcome.status, auditId: outcome.auditId, executed: false } as const;
		},
	};
}

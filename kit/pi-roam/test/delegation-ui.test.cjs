// From kit/pi-roam: node test/delegation-ui.test.cjs (requires the TypeScript dev dependency).
// Exercise the actual panel and delegation guard offline. Only JSX, hooks, action context and the
// peer are synthetic; never import the dashboard entry point, SDK, transport or a live plugin.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");
const ts = require("typescript");
function compile(source, fileName) {
	return ts.transpileModule(source, {
		fileName,
		compilerOptions: {
			target: ts.ScriptTarget.ES2022,
			module: ts.ModuleKind.CommonJS,
			jsx: ts.JsxEmit.React,
			jsxFactory: "h",
			jsxFragmentFactory: "Fragment",
		},
	}).outputText;
}
const web = readFileSync("web.tsx", "utf8");
const panel = web.slice(web.indexOf("type DelegatedPolicy ="), web.indexOf("/** Per-layer counts"));
assert.ok(panel.includes("function DelegationPanel("));
const code = compile(panel, "panel.tsx");
const guard = {};
runInNewContext(compile(readFileSync("delegation.ts", "utf8"), "delegation.ts"), { exports: guard });

// A hook slot list per keyed component, explicit renders, and a pending flag per action lane.
function mount(policy) {
	const hooks = new Map();
	let slots, index, effects, nodes;
	const slot = (create) => {
		const current = index++;
		if (slots[current] === undefined) slots[current] = create();
		return slots[current];
	};
	const tasks = [];
	const Panel = runInNewContext(code + "\nDelegationPanel", {
		styles: {},
		Card: "Card",
		Text: "Text",
		Stack: "Stack",
		Heading: "Heading",
		ErrorLine: "ErrorLine",
		Button: "Button",
		Fragment: "Fragment",
		h: (type, props, ...children) => ({ type, props: props || {}, children }),
		useState(value) {
			const state = slot(() => ({ value }));
			return [
				state.value,
				(v) => {
					state.value = v;
				},
			];
		},
		useRef(current) {
			return slot(() => ({ current }));
		},
		useEffect(fn, deps) {
			const prev = slot(() => ({}));
			if (!prev.deps || deps.some((d, i) => d !== prev.deps[i]))
				effects.push(() => {
					prev.cleanup?.();
					prev.cleanup = fn();
				});
			prev.deps = deps;
		},
		useAction() {
			return slot(() => ({
				pending: false,
				run(fn) {
					assert.equal(this.pending, false);
					this.pending = true;
					this.error = undefined;
					const task = fn({})
						.catch((err) => {
							this.error = err.message;
						})
						.finally(() => {
							this.pending = false;
						});
					tasks.push(task);
					return task;
				},
			}));
		},
	});
	function visit(node) {
		if (Array.isArray(node)) return node.forEach(visit);
		if (!node || typeof node !== "object") return;
		const { type, props, children } = node;
		if (typeof type === "function") {
			const key = `${type.name}:${props.key}`;
			if (!hooks.has(key)) hooks.set(key, []);
			slots = hooks.get(key);
			index = 0;
			return visit(type(props));
		}
		nodes.push({
			type,
			props,
			text: children.filter((c) => typeof c === "string" || typeof c === "number").join(""),
		});
		children.forEach(visit);
	}
	let held = { can: { policy } },
		person = "operator";
	// Destroy every component slot and subscription. Recreate props and wrappers,
	// retaining only the module realm and the same synthetic authority.
	async function remount(as = "operator") {
		for (const list of hooks.values()) for (const state of list) state.cleanup?.();
		hooks.clear();
		held = { can: { policy: { ...policy } } };
		person = as;
		const before = tasks.length;
		render();
		await tasks[before];
	}
	function render(active = true) {
		nodes = [];
		effects = [];
		visit({ type: Panel, props: { held, thing: "desk", person, active } });
		for (const effect of effects) effect();
		return nodes;
	}
	function control(label) {
		const found = render().filter(
			(n) => n.props["aria-label"] === label || (n.type === "Button" && n.text === label),
		);
		assert.equal(found.length, 1, `unique ${label}`);
		assert.ok(!found[0].props.disabled, `${label} enabled`);
		return found[0].props;
	}
	function click(label) {
		const before = tasks.length;
		control(label).onClick();
		return tasks[before];
	}
	render();
	return {
		loaded: tasks[0],
		click,
		render,
		remount,
		select: (workflow) =>
			control("Delegation scope").onChange({ target: { value: JSON.stringify(["demo", workflow]) } }),
		automatic() {
			control("Requested mode").onChange({ target: { value: "automatic" } });
			click("Review requested policy");
			return click("Confirm: automatic");
		},
		status: () =>
			render()
				.filter((n) => n.type === "Text")
				.map((n) => n.text)
				.join("\n"),
	};
}

function latch() {
	let open;
	const wait = new Promise((resolve) => {
		open = resolve;
	});
	return { open, wait };
}
async function scenario(stallProbe, lostOff) {
	const scopes = ["A", "B"].map((workflow) => ({ dashboard: "desk", layer: "demo", workflow }));
	const principal = "worker:watcher-a";
	function visible(scope, mode, policyRevision) {
		const enabled = mode === "automatic";
		const actions = enabled ? [...guard.verbs] : [];
		return {
			...scope,
			principal,
			policyRevision,
			enrolled: true,
			mode,
			enabled,
			actions,
			effectiveActions: actions,
			inactiveReasons: enabled ? {} : Object.fromEntries(guard.verbs.map((v) => [v, "off"])),
		};
	}
	const states = { A: visible(scopes[0], "off", 2), B: visible(scopes[1], "automatic", 7) };
	const human = { principal: { kind: "person", person: "operator", signIn: "test" } };
	const stalled = latch(),
		release = latch(),
		writes = [],
		reads = [],
		attempts = [];
	let probes = 0;
	const api = guard.delegation("desk", {
		dashboard: "desk",
		watcher: principal,
		operator: "person:operator",
		scopes,
		async open(_ctx, scope) {
			const key = scope.workflow;
			return {
				scope,
				subject: "person:operator",
				singleton: true,
				isolated: true,
				async readPolicy() {
					reads.push(key);
					return states[key];
				},
				async setPolicy(route, change) {
					assert.equal(route.workflow, key);
					assert.equal(states[key].policyRevision, change.policyRevision);
					attempts.push(`${key}:${change.mode}:${change.policyRevision}`);
					if (lostOff === "before" && change.mode === "off") throw new Error("lost");
					writes.push(`${key}:${change.mode}:${change.policyRevision}`);
					states[key] = visible(scope, change.mode, change.policyRevision + 1);
					if (lostOff === "after" && change.mode === "off") throw new Error("lost");
					return states[key];
				},
				async mergeReadiness() {
					if (++probes === stallProbe) {
						stalled.open();
						await release.wait;
					}
					return { standingPermission: true, reviewedLayerException: true, atomicRemoteHeadAndBase: true };
				},
			};
		},
	});
	const policy = {
		delegationScopes: async () => ({ scopes: await api.scopes(human) }),
		readDelegation: (s) => api.read(human, s.layer, s.workflow, s.probeMerge),
		setDelegation: (s) => api.update(human, s.layer, s.workflow, s.change),
	};
	const ui = mount(policy);
	await ui.loaded;
	if (!stallProbe) return { ui, attempts, writes, reads, policy, states };
	ui.select("A");
	await ui.click("Read policy");
	assert.match(ui.status(), /revision 2 · off/);
	const save = ui.automatic();
	await stalled.wait;
	return { ui, save, policy, release: release.open, states, writes, reads, probes: () => probes };
}

test("pre-CAS Read cannot confirm old Off or discard later Automatic", async () => {
	const f = await scenario(1);
	const before = f.reads.length;
	await f.ui.click("Read policy");
	assert.equal(f.reads.length, before + 1);
	assert.deepEqual(f.writes, []);
	assert.match(f.ui.status(), /Write unconfirmed/);
	assert.doesNotMatch(f.ui.status(), /revision 2 · off/);
	f.ui.render(false);
	assert.match(f.ui.status(), /Write unconfirmed/);
	f.release();
	await f.save;
	assert.deepEqual(f.writes, ["A:automatic:2"]);
	assert.match(f.ui.status(), /revision 3 · automatic/);
	assert.doesNotMatch(f.ui.status(), /Write unconfirmed/);
});

test("delayed old Read returning after Automatic cannot restore Off", async () => {
	const f = await scenario(1);
	const hold = latch(),
		captured = latch(),
		read = f.policy.readDelegation;
	f.policy.readDelegation = async (s) => {
		const row = await read(s);
		captured.open();
		await hold.wait;
		return row;
	};
	const delayed = f.ui.click("Read policy");
	await captured.wait;
	f.release();
	await f.save;
	hold.open();
	await delayed;
	assert.match(f.ui.status(), /revision 3 · automatic/);
});

test("stalled A confirmation cannot lock selector, block B Off or overwrite B", async () => {
	const f = await scenario(2);
	assert.deepEqual(f.writes, ["A:automatic:2"]);
	f.ui.select("B");
	assert.doesNotMatch(f.ui.status(), /Last read|Write unconfirmed/);
	const before = f.reads.length;
	await f.ui.click("Turn off now");
	assert.deepEqual(f.reads.slice(before), ["B", "B", "B"]); // fresh read + CAS pre/post
	assert.equal(f.probes(), 2);
	assert.deepEqual(f.writes, ["A:automatic:2", "B:off:7"]);
	assert.match(f.ui.status(), /revision 8 · off/);
	f.release();
	await f.save;
	assert.match(f.ui.status(), /revision 8 · off/);
	assert.doesNotMatch(f.ui.status(), /revision 3|Write unconfirmed/);
	f.ui.select("A");
	assert.match(f.ui.status(), /revision 3 · automatic/);
	f.ui.select("B");
	assert.match(f.ui.status(), /revision 8 · off/);
});

test("same-scope Read and Off still work during post-CAS confirmation", async () => {
	const f = await scenario(2);
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /revision 3 · automatic/);
	await f.ui.click("Turn off now");
	assert.equal(f.probes(), 2);
	assert.match(f.ui.status(), /revision 4 · off/);
	f.release();
	await f.save;
	assert.deepEqual(f.writes, ["A:automatic:2", "A:off:3"]);
	assert.match(f.ui.status(), /revision 4 · off/);
	assert.ok(!f.ui.render().some((n) => n.type === "ErrorLine" && n.props.text));
});

test("A's pending revocation does not consume B's independent Off lane", async () => {
	const f = await scenario(1);
	const hold = latch(),
		entered = latch(),
		read = f.policy.readDelegation;
	f.policy.readDelegation = async (s) => {
		if (s.workflow === "A") {
			entered.open();
			await hold.wait;
		}
		return read(s);
	};
	const off = f.ui.click("Turn off now");
	await entered.wait;
	f.ui.select("B");
	await f.ui.click("Turn off now");
	assert.match(f.ui.status(), /revision 8 · off/);
	assert.deepEqual(f.writes, ["B:off:7"]);
	hold.open();
	await off;
	f.release();
	await f.save;
	assert.match(f.ui.status(), /revision 8 · off/);
	f.ui.select("A");
	assert.match(f.ui.status(), /revision 3 · off/);
	assert.deepEqual(f.writes, ["B:off:7", "A:off:2"]);
});

test("same-realm panel destruction cannot settle an earlier pre-CAS Automatic", async () => {
	const f = await scenario(1);
	await f.ui.remount();
	f.ui.select("A");
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /Write unconfirmed/);
	assert.doesNotMatch(f.ui.status(), /Last read .*revision 2 · off/);
	assert.deepEqual(f.writes, []);
	f.release();
	await f.save;
	// A detached completion must not convert an old observation to confirmation.
	assert.match(f.ui.status(), /Write unconfirmed/);
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /revision 3 · automatic/);
	assert.doesNotMatch(f.ui.status(), /Write unconfirmed/);
	assert.deepEqual(f.writes, ["A:automatic:2"]);
});

test("a different person does not inherit same-realm policy or uncertainty", async () => {
	const f = await scenario(1);
	await f.ui.remount("other"); // synthetic independently permitted view of the same route
	f.ui.select("A");
	assert.doesNotMatch(f.ui.status(), /Write unconfirmed|worker:|revision [0-9]/);
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /revision 2 · off/);
	assert.doesNotMatch(f.ui.status(), /Write unconfirmed/);
	await f.ui.remount();
	f.ui.select("A");
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /Write unconfirmed/);
	f.release();
	await f.save;
});

for (const loss of ["before", "after"])
	test(`lost Off ${loss} mutation shows observation, not a receipt or retry`, async () => {
		const f = await scenario(0, loss);
		f.ui.select("B");
		await f.ui.click("Turn off now");
		assert.match(f.ui.status(), /Write unconfirmed/);
		// Change readiness but not the CAS revision: prove the fresh response was
		// displayed instead of the pre-write row with an updated warning.
		if (loss === "before")
			f.states.B = {
				...f.states.B,
				effectiveActions: ["decide", "resume", "publish-pr"],
				inactiveReasons: { merge: "unavailable", approve: "unavailable" },
			};
		await f.ui.click("Read policy");
		const text = f.ui.status();
		assert.match(text, /observation only/i);
		assert.doesNotMatch(text, /success|write confirmed|off confirmed/i);
		if (loss === "before") {
			assert.match(text, /unresolved/i);
			assert.match(text, /automatic/);
			assert.match(text, /revision 7/);
			assert.match(text, /merge: unavailable/);
			assert.deepEqual(f.writes, []);
			await f.ui.remount();
			f.ui.select("B");
			await f.ui.click("Read policy");
			assert.match(f.ui.status(), /Write unconfirmed/);
			assert.match(f.ui.status(), /automatic/);
		} else {
			assert.match(text, /revision 8 · off/);
			assert.deepEqual(f.writes, ["B:off:7"]);
		}
		assert.deepEqual(f.attempts, ["B:off:7"]);
	});

test("a detached confirmation cannot erase a later unresolved Off fence", async () => {
	const f = await scenario(2, "before");
	await f.ui.remount();
	f.ui.select("A");
	await f.ui.click("Turn off now");
	assert.match(f.ui.status(), /Write unconfirmed/);
	f.release();
	await f.save;
	await f.ui.remount();
	f.ui.select("A");
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /Write unconfirmed/);
	assert.match(f.ui.status(), /automatic/);
	assert.deepEqual(f.writes, ["A:automatic:2"]);
});

test("failed enumeration is generic and explicitly retryable; no grant renders nothing", async () => {
	const absent = mount(undefined);
	assert.deepEqual(absent.render(), []);
	let calls = 0;
	const ui = mount({
		async delegationScopes() {
			if (++calls === 1) throw new Error("secret-layer / private-flow");
			return { scopes: [{ layer: "demo", workflow: "B" }] };
		},
	});
	await ui.loaded;
	assert.match(ui.status(), /unavailable/i);
	assert.doesNotMatch(JSON.stringify(ui.render()), /private-flow|secret-layer|Delegation scope|Turn off now/);
	assert.equal(calls, 1);
	await ui.click("Retry discovery");
	ui.select("B");
	assert.equal(calls, 2);
	assert.ok(ui.render().some((n) => n.type === "option" && n.text === "demo / B"));
});

test("unauthorized or empty discovery never discloses a route, count, policy, or raw error", async () => {
	let calls = 0;
	const ui = mount({
		async delegationScopes() {
			if (++calls === 1) return { scopes: [] };
			throw new Error("denied 3 workflows: private-flow");
		},
	});
	await ui.loaded;
	const first = ui.status();
	assert.match(first, /unavailable/i);
	await ui.click("Retry discovery");
	assert.equal(ui.status(), first);
	assert.equal(calls, 2);
	assert.doesNotMatch(
		JSON.stringify(ui.render()),
		/private-flow|denied|3 workflows|Delegation scope|Turn off now|Read policy/,
	);
});

test("680: automatic policy shows approve in its effective ceiling", async () => {
	const f = await scenario(0);
	f.ui.select("B");
	await f.ui.click("Read policy");
	assert.match(f.ui.status(), /Effective AL ceiling: decide, resume, publish-pr, merge, approve/);
	assert.match(
		f.ui.status(),
		/approve resolves only explicit human-reserved ask-human or publication gates as an attributed stand-in decision, never as a person/,
	);
	assert.match(f.ui.status(), /never waived/);
});

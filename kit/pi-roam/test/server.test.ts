// Dashboard permissions and HTTP behavior against an in-process fixture.
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { BACKGROUND_CONTEXT as context } from "@earendil-works/pi-roam/v1";
import { ids, type KindServer, kindServer } from "@earendil-works/pi-roam/v1/testing";
import type { Settings } from "../config.ts";
import { DashboardKind } from "../contract.ts";
import { layersPlugin } from "../plugin.ts";
import { dashboardFacet } from "../server.ts";
import { FakeDashboard } from "./fake-dashboard.ts";

const ROOT = fileURLToPath(new URL("../", import.meta.url));

/** One snapshot run with every field the projection reads, overridden by `overrides`. */
function runRow(overrides: Record<string, unknown>): Record<string, unknown> {
	return {
		layer: "flask",
		id: "a1b2c3d4",
		adw: "zte",
		status: "running",
		bucket: "running",
		title: "A request",
		klass: "feature",
		reason: "",
		next: "",
		started: 1_700_000_100,
		ended: null,
		duration: null,
		cost: null,
		branch: "agent/a1b2c3d4",
		target_branch: "main",
		commit: "",
		current: null,
		waiting_step: null,
		error: "",
		failed_step: "",
		pr: null,
		settlement: null,
		approval: null,
		steps: [],
		outcome: {
			ship: "",
			shipped: null,
			target: "main",
			url: "",
			review: null,
			rounds: 0,
			stopped_at: "",
			handover: [],
			blockers: 0,
			size_stop: null,
		},
		...overrides,
	};
}

const RUNNING = runRow({
	id: "a1b2c3d4",
	status: "running",
	bucket: "running",
	title: "Add the ZTE workflow",
	current: { step: "build", kind: "agent", action: "running pytest", since: 1_700_000_110 },
	cost: 0.12,
	reason: "at build: running pytest",
});

const WAITING_APPROVAL = runRow({
	id: "b1b2c3d4",
	adw: "fix",
	status: "failed",
	bucket: "needs-you",
	title: "Fix the parser",
	klass: "bug",
	reason: "tests: exit 1",
	next: "Start again, or Give to an agent",
	started: 1_700_000_200,
	ended: 1_700_000_260,
	duration: 60,
	cost: 0.05,
	branch: "agent/b1b2c3d4",
	error: "exit 1",
	failed_step: "tests",
	approval: {
		kind: "proof",
		items: [
			{ id: "item-1", kind: "protected-paths", text: "Approve edit of src/parser.py", paths: ["src/parser.py"] },
			{ id: "item-2", kind: "decision", text: "Approve the plan", paths: [] },
		],
		from_step: "prove",
		after: "the run resumes at prove",
		token: "fake-r",
	},
	steps: [
		{ name: "plan", kind: "agent", status: "passed" },
		{ name: "tests", kind: "check", status: "failed" },
	],
	outcome: {
		ship: "",
		shipped: null,
		target: "main",
		url: "",
		review: false,
		rounds: 1,
		stopped_at: "tests",
		handover: ["tests-failed"],
		blockers: 1,
		size_stop: null,
	},
});

const SHIP_APPROVAL = runRow({
	id: "c1b2c3d4",
	adw: "fix",
	status: "handed-over",
	bucket: "needs-you",
	title: "Ship the importer",
	reason: "diff 42 lines > limit 30 (review option zero-touch), 2 files changed",
	next: "merge agent/c1b2c3d4 into main, or `al settle`",
	started: 1_700_000_300,
	ended: 1_700_000_400,
	duration: 100,
	branch: "agent/c1b2c3d4",
	approval: {
		kind: "ship",
		items: [],
		from_step: "ship",
		after: "merged into main",
		token: "fake-s",
		ship: {
			way: "merge",
			label: "Approve & merge",
			target: "main",
			commit: "1234567",
			diff_lines: 42,
			files_total: 2,
			files: ["a.py", "b.py"],
			reasons: ["diff-too-large:42>30"],
			checks: [{ name: "tests", phase: "check", state: "passed" }],
			pr_url: "",
		},
	},
	outcome: {
		ship: "merge",
		shipped: false,
		target: "main",
		url: "",
		review: true,
		rounds: 1,
		stopped_at: "",
		handover: ["diff-too-large:42>30"],
		blockers: 0,
		size_stop: { diff_lines: 42, limit: 30, option: "zero-touch", files: 2, text: "diff 42 lines > limit 30" },
	},
});

function snapshotFixture(): Record<string, unknown> {
	return {
		version: "1",
		now: 1_700_000_500,
		layers: [
			{
				key: "flask",
				name: "flask",
				dir: "flask.al",
				description: "A flask app",
				adws: ["zte", "fix"],
				runs: 3,
				running: 1,
				needs_you: 2,
				waiting_approval: 2,
				start: { enabled: true, why: "" },
				standin: {
					available: true,
					writable: true,
					mode: "suggest",
					paused: false,
					why: "",
					loop: "on",
				},
				assign_auto: {
					available: true,
					on: false,
					writable: true,
					loop: "off: the stand-in's mode is suggest, not auto",
					why: "",
				},
				// Fields a newer dashboard may carry are not part of the projection.
				models: { base: "claude" },
			},
		],
		runs: [RUNNING, WAITING_APPROVAL, SHIP_APPROVAL],
	};
}

function startableFixture(): Record<string, unknown> {
	return {
		layer: "flask",
		workflows: [
			{ name: "zte", description: "ZTE workflow", classes: ["bug", "feature"] },
			{ name: "fix", description: "Fix a failing check", classes: ["bug", "patch"] },
		],
		commands: [],
		kit: [],
		forge: "none",
		issue: { available: false, trigger: [] },
		tiers: ["base", "heavy"],
		classes: ["chore", "bug", "feature", "patch"],
		collisions: [],
		problems: [],
		start: { enabled: true, why: "" },
	};
}

function runDetailFixture(): Record<string, unknown> {
	return {
		summary: WAITING_APPROVAL,
		steps_detail: {
			plan: { status: "passed", detail: "plan written", started: 1_700_000_210, ended: 1_700_000_230 },
			tests: { status: "failed", detail: "exit 1", started: 1_700_000_230, ended: 1_700_000_260 },
		},
		agents: [
			{
				dir: "implement-1",
				step: "review",
				role: "patch",
				status: "running",
				action: "running until",
				start: 1_700_000_210,
				end: null,
				turns: 3,
				tokens: { in: 10, out: 5, cache_read: 0, cache_write: 0 },
				cost: 0.04,
				model: "fake-model",
			},
		],
		review: {
			mode: "auto",
			success: false,
			summary: "The tests fail after the edit.",
			rounds: [
				{
					round: 1,
					success: false,
					reviewers: [
						{
							dir: "review-1",
							success: false,
							summary: "Not ready to ship.",
							issues: [
								{
									severity: "blocker",
									description: "The unmet demand is wrong.",
									resolution: "Count only usable stock.",
								},
							],
						},
					],
				},
			],
		},
		graph: { nodes: [] },
		timeline: {},
	};
}

describe("the dashboard kind on the server", () => {
	let fake: FakeDashboard;
	let config: Settings;
	let k: KindServer<typeof DashboardKind>;

	beforeEach(async () => {
		fake = new FakeDashboard();
		await fake.start();
		config = {
			url: fake.url,
			launch: [
				{ layer: "flask", workflow: "zte" },
				{ layer: "flask", workflow: "fix" },
			],
			restart: [{ layer: "flask", workflow: "fix" }],
			review: true,
		};
		fake.snapshot = snapshotFixture();
		fake.startable.flask = startableFixture();
		fake.runDetail["flask/b1b2c3d4"] = runDetailFixture();
		k = await kindServer(
			{ name: layersPlugin.name, root: ROOT, server: dashboardFacet(async () => config) },
			DashboardKind,
			context,
		);
	});
	afterEach(async () => {
		try {
			await k.close();
		} finally {
			await fake.close();
		}
	});

	/** Makes person Ann an Editor of Pi, makes a dashboard thing there with `input`, and gives Ann `role` on it. */
	async function dashboardFor(role: "viewer" | "editor") {
		const ann = await k.person("Ann");
		const thing = await k.thingIn(k.pi, "Local dashboard", {});
		await k.role(k.pi, thing, { kind: "person", person: ann.person }, role);
		return { ann, thing };
	}

	it("gives a Viewer reads but no actions", async () => {
		const { ann, thing } = await dashboardFor("viewer");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			assert.equal(ref.approve, undefined);
			assert.equal(ref.queue, undefined);
			assert.notEqual(ref.layers, undefined);
			assert.notEqual(ref.runs, undefined);
			assert.notEqual(ref.run, undefined);
			assert.equal(ref.start, undefined);
			assert.equal(ref.answer, undefined);
			assert.equal(ref.restart, undefined);
			assert.equal(ref.settle, undefined);
			assert.equal(ref.assignPreview, undefined);
			assert.equal(ref.integratePreview, undefined);
			assert.equal(ref.approveStop, undefined);
			assert.equal(ref.askStandin, undefined);
			assert.equal(ref.standinMode, undefined);
			assert.equal(ref.standinPause, undefined);
			assert.equal(ref.assignAuto, undefined);
			assert.equal(ref.assignBulkPreview, undefined);
			assert.equal(ref.assignBulkStart, undefined);
			assert.equal(ref.askStandinBulk, undefined);
			assert.equal(ref.undoSettle, undefined);

			const listed = await ref.layers!({}, ctx);
			const { revision, ...layer } = listed.layers[0];
			assert.match(revision, /^[0-9a-f]{64}$/);
			assert.deepEqual(layer, {
				key: "flask",
				name: "flask",
				dir: "flask.al",
				description: "A flask app",
				adws: ["zte", "fix"],
				launch_allowed: ["zte", "fix"],
				restart_allowed: ["fix"],
				standin_available: true,
				standin_writable: true,
				standin_mode: "suggest",
				standin_paused: false,
				standin_why: "",
				standin_loop: "on",
				assign_available: true,
				assign_auto: false,
				assign_writable: true,
				assign_loop: "off: the stand-in's mode is suggest, not auto",
				assign_why: "",
				runs: 3,
				running: 1,
				needs_you: 2,
				waiting_approval: 2,
				can_start: true,
				start_why: "",
			});
		});
	});

	it("lists, filters and limits the snapshot's runs, and reads one run's detail", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			assert.notEqual(ref.start, undefined);
			const all = await ref.runs!({}, ctx);
			assert.deepEqual(
				all.runs.map((run) => [run.id, run.bucket]),
				[
					["a1b2c3d4", "running"],
					["b1b2c3d4", "needs-you"],
					["c1b2c3d4", "needs-you"],
				],
			);
			const running = all.runs[0]!;
			assert.deepEqual(
				{
					workflow: running.workflow,
					status: running.status,
					class: running.class,
					current_step: running.current_step,
					current_action: running.current_action,
					cost: running.cost,
					duration: running.duration,
					approval: running.approval,
				},
				{
					workflow: "zte",
					status: "running",
					class: "feature",
					current_step: "build",
					current_action: "running pytest",
					cost: 0.12,
					duration: null,
					approval: null,
				},
			);
			const waiting = all.runs[1]!;
			assert.ok(!JSON.stringify(all).includes("fake-r"));
			assert.deepEqual(
				waiting.approval?.items.map((item) => item.id),
				["item-1", "item-2"],
			);
			assert.equal(all.runs[2]!.approval?.ship?.way, "merge");
			const filtered = await ref.runs!({ layer: "flask", bucket: "needs-you", limit: 1 }, ctx);
			assert.deepEqual(
				filtered.runs.map((run) => run.id),
				["b1b2c3d4"],
			);
			const none = await ref.runs!({ layer: "other" }, ctx);
			assert.deepEqual(none.runs, []);

			const detail = await ref.run!({ layer: "flask", run: "b1b2c3d4" }, ctx);
			assert.equal(detail.summary.id, "b1b2c3d4");
			assert.equal(detail.summary.settlement, null);
			assert.equal(detail.summary.approval?.kind, "proof");
			assert.deepEqual(detail.steps, [
				{
					name: "plan",
					kind: "agent",
					status: "passed",
					detail: "plan written",
					started: 1_700_000_210,
					ended: 1_700_000_230,
				},
				{
					name: "tests",
					kind: "check",
					status: "failed",
					detail: "exit 1",
					started: 1_700_000_230,
					ended: 1_700_000_260,
				},
			]);
			assert.equal(detail.outcome.review, false);
			assert.deepEqual(detail.outcome.handover, ["tests-failed"]);
			assert.equal(detail.outcome.size_stop, null);
			assert.deepEqual(detail.review, {
				mode: "auto",
				success: false,
				summary: "The tests fail after the edit.",
				rounds: 1,
				round_details: [
					{
						round: 1,
						success: false,
						reviewers: [
							{
								dir: "review-1",
								success: false,
								summary: "Not ready to ship.",
								issues: [
									{
										severity: "blocker",
										description: "The unmet demand is wrong.",
										resolution: "Count only usable stock.",
									},
								],
							},
						],
					},
				],
			});
			assert.deepEqual(detail.agents, [
				{
					dir: "implement-1",
					step: "review",
					role: "patch",
					status: "running",
					action: "running until",
					started: 1_700_000_210,
					ended: null,
					turns: 3,
					tokens_in: 10,
					tokens_out: 5,
					cost: 0.04,
					model: "fake-model",
				},
			]);
		});
	});

	it("uses the current action as a step's fallback detail while a nested agent runs", async () => {
		fake.runDetail["flask/b1b2c3d4"] = {
			...runDetailFixture(),
			summary: {
				...WAITING_APPROVAL,
				status: "running",
				bucket: "running",
				approval: null,
				current: { step: "review", kind: "review", action: "implement-1: running until" },
				steps: [{ name: "review", kind: "review", status: "running" }],
			},
			steps_detail: { review: { status: "running", detail: "", started: 1_700_000_210 } },
		};
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const detail = await ref.run!({ layer: "flask", run: "b1b2c3d4" }, ctx);
			assert.deepEqual(detail.steps, [
				{
					name: "review",
					kind: "review",
					status: "running",
					detail: "implement-1: running until",
					started: 1_700_000_210,
					ended: null,
				},
			]);
			assert.equal(detail.agents[0]?.dir, "implement-1");
			assert.equal(
				detail.review.round_details[0]?.reviewers[0]?.issues[0]?.description,
				"The unmet demand is wrong.",
			);
		});
	});

	it("starts a workflow with a prompt after checking the layer's startables", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const started = await ref.start!(
				{
					layer: "flask",
					request_key: "request-01",
					workflow: "zte",
					prompt: "Add the ZTE workflow",
					class: "feature",
				},
				ctx,
			);
			assert.deepEqual(started, {
				status: "started",
				run_id: "aaaaaaaa",
				url: "#/run/flask/aaaaaaaa",
				existing: false,
				message: "",
				queued: "",
			});
			const sent = fake.last("/api/start", "POST");
			assert.ok(sent !== undefined && sent.body !== undefined);
			assert.deepEqual(Object.keys(sent.body).sort(), ["class", "layer", "prompt", "request_key", "target"]);
			assert.deepEqual(sent.body.target, { kind: "workflow", name: "zte" });
			assert.equal(sent.body.layer, "flask");
			assert.equal(sent.body.prompt, "Add the ZTE workflow");
			assert.equal(sent.body.class, "feature");
			assert.equal(sent.body.request_key, "request-01");

			// Without a class, no class key is sent.
			await ref.start!({ layer: "flask", request_key: "request-02", workflow: "fix", prompt: "Fix it" }, ctx);
			const second = fake.last("/api/start", "POST");
			assert.ok(second !== undefined && second.body !== undefined);
			assert.ok(!("class" in second.body));

			const before = fake.requests.filter((entry) => entry.path === "/api/start").length;
			await assert.rejects(
				ref.start!({ layer: "flask", request_key: "request-01", workflow: "nope", prompt: "x" }, ctx),
				/not enabled for launch/,
			);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/start").length, before);

			await assert.rejects(
				ref.start!({ layer: "nope", request_key: "request-01", workflow: "fix", prompt: "x" }, ctx),
				/not enabled for launch/,
			);

			fake.startable.flask = {
				...(fake.startable.flask ?? {}),
				start: { enabled: false, why: "the dashboard was started with --no-start" },
			};
			await assert.rejects(
				ref.start!({ layer: "flask", request_key: "request-01", workflow: "fix", prompt: "x" }, ctx),
				/starting work in layer flask is off: the dashboard was started with --no-start/,
			);
		});
	});

	it("reports a start the dashboard wants confirmed, with its confirm field and message", async () => {
		fake.replies["/api/start"] = () => ({
			status: 409,
			body: {
				error: "this workflow ships unattended",
				confirm: "ships",
				message: "the workflow ships without a person; start it anyway?",
			},
		});
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			await assert.rejects(
				ref.start!({ layer: "flask", request_key: "request-02", workflow: "fix", prompt: "Fix it" }, ctx),
				/al dashboard refused \(409\): this workflow ships unattended \(confirm required: ships - the workflow ships without a person; start it anyway\?\)/,
			);
		});
	});

	it("binds approvals to the visible revision and never approves a changed proposal", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const queue = await ref.queue!({}, ctx);
			assert.equal(queue.enabled, true);
			assert.ok(!JSON.stringify(queue).includes("fake-r"));
			const base = { layer: "flask", run: "b1b2c3d4", who: "Ann", revision: queue.runs[0].revision };
			fake.snapshot = { runs: [{ ...WAITING_APPROVAL, approval: { kind: "proof", token: "new" } }], layers: [] };
			await assert.rejects(ref.approve!(base, ctx), /decision changed/);
			assert.equal(fake.last("/api/approve-resume"), undefined);
			fake.snapshot = snapshotFixture();
			await ref.approve!(base, ctx);
			assert.deepEqual(fake.last("/api/approve-resume")?.body, {
				layer: "flask",
				run: base.run,
				who: "Ann",
				token: "fake-r",
				items: ["item-1", "item-2"],
				note: "",
			});
			await ref.approve!({ ...base, run: "c1b2c3d4", revision: queue.runs[1].revision }, ctx);
			assert.equal(fake.last("/api/approve-ship")?.body?.token, "fake-s");
		});
	});
	it("answers the displayed suggestion, not a replacement", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			fake.snapshot = {
				layers: [],
				runs: [{ ...WAITING_APPROVAL, approval: null, suggestion: { action: "retry", summary: "Fix it" } }],
			};
			const [{ run, revision }] = (await ref.queue!({}, ctx)).runs;
			assert.equal(run.suggestion?.summary, "Fix it");
			const args = { layer: "flask", run: run.id, answer: "alter" as const, text: "Add a test", revision };
			await ref.answer!(args, ctx);
			assert.deepEqual(fake.last("/api/decision")?.body, {
				layer: "flask",
				run: run.id,
				answer: "alter",
				text: "Add a test",
			});
			fake.snapshot = snapshotFixture();
			await assert.rejects(ref.answer!(args, ctx), /decision changed/);
		});
	});
	it("lets an agent stand in for Needs you decisions only when the operator enabled agentReview", async () => {
		config = { url: fake.url, agentReview: true };
		const session = ids.session("standin-agent");
		const thing = await k.thingIn(k.pi, "Agent dashboard", {});
		await k.role(k.pi, thing, { kind: "agent", session }, "viewer");
		await k.holding({ kind: "worker", session }, k.pi, thing, async (ref, ctx) => {
			const queue = await ref.queue!({}, ctx);
			assert.equal(queue.enabled, true);
			const row = queue.runs.find((entry) => entry.run.id === "b1b2c3d4");
			assert.ok(row, "the Needs you run is in the stand-in queue");
			const approved = await ref.approve!(
				{
					layer: "flask",
					run: "b1b2c3d4",
					revision: row.revision,
					who: "agent stand-in",
					note: "verified",
				},
				ctx,
			);
			assert.equal(approved.status, "resumed");
			const body = fake.last("/api/approve-resume", "POST")?.body;
			assert.equal(body?.layer, "flask");
			assert.equal(body?.run, "b1b2c3d4");
			assert.deepEqual(body?.items, ["item-1", "item-2"]);
			assert.equal(body?.who, "agent stand-in");
			assert.equal(body?.note, "verified");
			assert.equal(typeof body?.token, "string");

			// Without agentReview the same standing agent gets no action and a clear refusal, even for restart allowlists.
			config = { url: fake.url, restart: [{ layer: "flask", workflow: "fix" }] };
			const off = await ref.queue!({}, ctx);
			assert.equal(off.enabled, false);
			await assert.rejects(
				ref.approve!(
					{
						layer: "flask",
						run: "b1b2c3d4",
						revision: row.revision,
						who: "agent stand-in",
					},
					ctx,
				),
				/Agent stand-in review is disabled/,
			);
			await assert.rejects(
				ref.restart!(
					{ layer: "flask", run: "b1b2c3d4", request_key: ["again", "b1b2c3d4"].join("-") },
					ctx,
				),
				/Agent stand-in review is disabled/,
			);
			assert.equal(fake.last("/api/approve-resume", "POST")?.body?.who, "agent stand-in");
			assert.equal(fake.last("/api/start", "POST"), undefined);
		});
	});

	it("keeps human review disabled for people when only agentReview is enabled", async () => {
		config = { url: fake.url, agentReview: true };
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const q = await ref.queue!({}, ctx);
			assert.equal(q.enabled, false);
			await assert.rejects(
				ref.approve!({ layer: "flask", run: "b1b2c3d4", revision: q.runs[0].revision, who: "Ann" }, ctx),
				/Human review is disabled/,
			);
		});
	});

	it("defaults to read only even for an Editor", async () => {
		config = { url: fake.url };
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const q = await ref.queue!({}, ctx);
			assert.equal(q.enabled, false);
			await assert.rejects(
				ref.approve!({ layer: "flask", run: "b1b2c3d4", revision: q.runs[0].revision, who: "Ann" }, ctx),
				/disabled/,
			);
			await assert.rejects(
				ref.start!({ layer: "flask", workflow: "zte", request_key: "request-01", prompt: "hello" }, ctx),
				/not enabled/,
			);
			assert.equal(fake.requests.filter((r) => r.method === "POST").length, 0);
		});
	});
	it("logs in with the password file and remembers the cookie across calls", async () => {
		fake.password = "pw";
		const dir = await mkdtemp(join(tmpdir(), "al-layers-server-"));
		const file = join(dir, "dashboard-password");
		await writeFile(file, "pw\n", "utf8");
		try {
			config = { url: fake.url, passwordFile: file };
			const { ann, thing } = await dashboardFor("editor");
			await k.holding(ann, k.pi, thing, async (ref, ctx) => {
				const layers = await ref.layers!({}, ctx);
				assert.equal(layers.layers.length, 1);
				await ref.runs!({}, ctx);
				assert.equal(fake.loginAttempts, 1);
				fake.sessionValid = false;
				await ref.layers!({}, ctx);
				assert.equal(fake.loginAttempts, 2);
			});
		} finally {
			await rm(dir, { recursive: true, force: true });
		}
	});

	it("starts a failed run again only when the operator allows that layer and workflow", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const started = await ref.restart!({ layer: "flask", run: "b1b2c3d4", request_key: "again-b1b2c3d4" }, ctx);
			assert.deepEqual(started, {
				status: "started",
				run_id: "aaaaaaaa",
				url: "#/run/flask/aaaaaaaa",
				existing: false,
				message: "",
				queued: "",
			});
			const sent = fake.last("/api/start", "POST");
			assert.deepEqual(sent?.body, { layer: "flask", again: "b1b2c3d4", request_key: "again-b1b2c3d4" });

			// The workflow zte is not in the operator's restart allowlist.
			fake.snapshot = { layers: [], runs: [{ ...WAITING_APPROVAL, id: "d1b2c3d4", adw: "zte" }] };
			await assert.rejects(
				ref.restart!({ layer: "flask", run: "d1b2c3d4", request_key: "again-d1b2c3d4" }, ctx),
				/not enabled by the operator/,
			);
			// A running run, a replaced run, an integration run and a batch run are refused before any write.
			fake.snapshot = { layers: [], runs: [{ ...WAITING_APPROVAL, status: "running" }] };
			await assert.rejects(
				ref.restart!({ layer: "flask", run: "b1b2c3d4", request_key: "again-b1b2c3d4" }, ctx),
				/Only a failed or died run/,
			);
			fake.snapshot = {
				layers: [],
				runs: [{ ...WAITING_APPROVAL, replaced_by: "e1b2c3d4" }],
			};
			await assert.rejects(
				ref.restart!({ layer: "flask", run: "b1b2c3d4", request_key: "again-b1b2c3d4" }, ctx),
				/already started again/,
			);
			fake.snapshot = { layers: [], runs: [{ ...WAITING_APPROVAL, integrates: "a1b2c3d4" }] };
			await assert.rejects(
				ref.restart!({ layer: "flask", run: "b1b2c3d4", request_key: "again-b1b2c3d4" }, ctx),
				/is not started again/,
			);
			fake.snapshot = { layers: [], runs: [{ ...WAITING_APPROVAL, acts_on: { kind: "batch" } }] };
			await assert.rejects(
				ref.restart!({ layer: "flask", run: "b1b2c3d4", request_key: "again-b1b2c3d4" }, ctx),
				/batch run/,
			);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/start").length, 1);
		});
	});

	it("settles a run on the revision the queue showed, after reading evidence", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const evidence = await ref.evidence!({ layer: "flask", run: "b1b2c3d4", kind: "landed" }, ctx);
			assert.equal(evidence.found, false);
			assert.deepEqual(
				{ layer: evidence.layer, run: evidence.run, kind: evidence.kind },
				{ layer: "flask", run: "b1b2c3d4", kind: "landed" },
			);
			assert.deepEqual(fake.last("/api/settle/evidence")?.query, {
				layer: "flask",
				run: "b1b2c3d4",
				kind: "landed",
			});

			const [row] = (await ref.queue!({}, ctx)).runs;
			const args = {
				layer: "flask",
				run: "b1b2c3d4",
				revision: row.revision,
				as: "abandoned" as const,
				evidence_kind: "landed" as const,
				who: "Ann",
				note: "duplicate",
			};
			const settled = await ref.settle!(args, ctx);
			assert.deepEqual(
				{ status: settled.status, as: settled.as, who: settled.who, note: settled.note },
				{ status: "settled", as: "abandoned", who: "Ann", note: "duplicate" },
			);
			assert.deepEqual(fake.last("/api/settle", "POST")?.body, {
				layer: "flask",
				run: "b1b2c3d4",
				as: "abandoned",
				who: "Ann",
				note: "duplicate",
			});

			fake.replies["/api/settle/evidence"] = () => ({ status: 200, body: {} });
			await assert.rejects(ref.settle!(args, ctx), /incomplete dashboard response/);
			delete fake.replies["/api/settle/evidence"];
			await assert.rejects(
				ref.settle!({ ...args, evidence_kind: undefined as unknown as "landed" }, ctx),
				/landed or replaced|Invalid|expected|evidence_kind: missing/i,
			);
			await assert.rejects(ref.settle!({ ...args, who: "   " }, ctx), /Missing your name/);

			fake.snapshot = { ...snapshotFixture(), runs: [{ ...WAITING_APPROVAL, reason: "changed" }] };
			await assert.rejects(ref.settle!(args, ctx), /decision changed/);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/settle").length, 1);
		});
	});

	it("shows the assign plan and gives the run to an agent only with its confirmation", async () => {
		fake.snapshot = {
			...snapshotFixture(),
			runs: [{ ...WAITING_APPROVAL, assign: { script: true, attempts: [], clicks: 0, left: 2 } }],
		};
		fake.assignPreview["flask/b1b2c3d4"] = {
			run: "b1b2c3d4",
			asked: "b1b2c3d4",
			title: "Fix the parser",
			status: "failed",
			stop: { status: "failed", step: "tests", kind: "check", key: "step:tests", why: "tests: exit 1" },
			kind: "resume",
			summary: "resume from tests, unchanged",
			steps: ["resume run b1b2c3d4 from step tests"],
			moved: true,
			decisions: [
				{
					id: "d1",
					kind: "decision",
					text: "Approve the plan",
					path: "",
					approvable: true,
					approved: null,
				},
			],
			blockers: [],
			found: [],
			commands: [],
			integrate: null,
			source: "b1b2c3d4",
			from_step: "tests",
			tier: "",
			attempts: [],
			clicks: 0,
			left: 2,
			same_reason: false,
			blocked: "",
			blocked_why: "",
			start: { enabled: true, why: "" },
			tiers: ["base"],
			nonce: "n-1",
		};
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const plan = await ref.assignPreview!({ layer: "flask", run: "b1b2c3d4" }, ctx);
			assert.equal(plan.kind, "resume");
			assert.equal(plan.nonce, "n-1");
			assert.equal(plan.decisions[0]?.text, "Approve the plan");

			const [{ revision }] = (await ref.queue!({}, ctx)).runs;
			const started = await ref.assignStart!(
				{
					layer: "flask",
					run: "b1b2c3d4",
					revision,
					confirm: "n-1",
					note: "  please fix  ",
					override: true,
				},
				ctx,
			);
			assert.equal(started.status, "started");
			assert.equal(started.run_id, "bbbbbbbb");
			assert.deepEqual(fake.last("/api/assign", "POST")?.body, {
				layer: "flask",
				run: "b1b2c3d4",
				action: "start",
				confirm: "n-1",
				note: "please fix",
				override: true,
			});

			await ref.assignStart!({ layer: "flask", run: "b1b2c3d4", revision, confirm: "n-2" }, ctx);
			assert.deepEqual(fake.last("/api/assign", "POST")?.body, {
				layer: "flask",
				run: "b1b2c3d4",
				action: "start",
				confirm: "n-2",
			});

			const after = await ref.assignApprove!(
				{ layer: "flask", run: "b1b2c3d4", revision, confirm: "n-3", item: "d1", who: "Ann" },
				ctx,
			);
			assert.equal(after.nonce, "n-1");
			assert.deepEqual(fake.last("/api/assign", "POST")?.body, {
				layer: "flask",
				run: "b1b2c3d4",
				action: "approve",
				confirm: "n-3",
				item: "d1",
				who: "Ann",
			});

			fake.snapshot = { ...snapshotFixture(), runs: [{ ...WAITING_APPROVAL, assign: { script: false } }] };
			await assert.rejects(
				ref.assignStart!({ layer: "flask", run: "b1b2c3d4", revision, confirm: "n-4" }, ctx),
				/not generated/,
			);
			fake.snapshot = { ...snapshotFixture(), runs: [{ ...WAITING_APPROVAL, reason: "changed" }] };
			await assert.rejects(
				ref.assignApprove!(
					{ layer: "flask", run: "b1b2c3d4", revision, confirm: "n-5", item: "d1", who: "Ann" },
					ctx,
				),
				/decision changed/,
			);
		});
	});

	it("previews an integration and starts or approves it on the revision shown", async () => {
		fake.integratePreview["flask/c1b2c3d4"] = {
			eligible: true,
			reason: "",
			why: "",
			run: "c1b2c3d4",
			branch: "agent/c1b2c3d4",
			tip: "1234567",
			target: "main",
			target_head: "89abcde",
			clean: false,
			conflicts: ["a.py"],
			generated: [],
			approval: "person",
			ahead: [],
			steps: ["prepare", "resolve", "ship"],
			start: { enabled: true, why: "" },
			tiers: ["base"],
			nonce: "i-1",
		};
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const preview = await ref.integratePreview!({ layer: "flask", run: "c1b2c3d4" }, ctx);
			assert.equal(preview.eligible, true);
			assert.equal(preview.nonce, "i-1");
			assert.deepEqual(preview.conflicts, ["a.py"]);

			const queue = await ref.queue!({}, ctx);
			const revision = queue.runs.find((row) => row.run.id === "c1b2c3d4")?.revision ?? "";
			const started = await ref.integrateStart!(
				{ layer: "flask", run: "c1b2c3d4", revision, confirm: "i-1", model_set: "base" },
				ctx,
			);
			assert.equal(started.status, "started");
			assert.equal(started.run_id, "cccccccc");
			assert.deepEqual(fake.last("/api/integrate", "POST")?.body, {
				layer: "flask",
				run: "c1b2c3d4",
				action: "start",
				confirm: "i-1",
				model_set: "base",
			});

			const approved = await ref.integrateApprove!({ layer: "flask", run: "c1b2c3d4", revision, who: "Ann" }, ctx);
			assert.equal(approved.resumed, false);
			assert.deepEqual(fake.last("/api/integrate", "POST")?.body, {
				layer: "flask",
				run: "c1b2c3d4",
				action: "approve",
				who: "Ann",
			});

			fake.snapshot = { ...snapshotFixture(), runs: [{ ...SHIP_APPROVAL, reason: "changed" }] };
			await assert.rejects(
				ref.integrateStart!({ layer: "flask", run: "c1b2c3d4", revision, confirm: "i-2" }, ctx),
				/decision changed/,
			);
		});
	});

	it("approves the proof-plan stop of a run that waits for an approver", async () => {
		fake.runDetail["flask/b1b2c3d4"] = {
			...runDetailFixture(),
			proof_plan: {
				table: "parsed",
				rows: [],
				stopped: {
					at: "prove",
					outcome: "needs-approver",
					party: "approver",
					reason: "the vocabulary change needs an approver",
					question: "",
					approvals: ["vocabulary"],
				},
			},
		};
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const detail = await ref.run!({ layer: "flask", run: "b1b2c3d4" }, ctx);
			assert.equal(detail.proof_stop?.party, "approver");
			assert.deepEqual(detail.proof_stop?.approvals, ["vocabulary"]);
			const [{ revision }] = (await ref.queue!({}, ctx)).runs;
			const approved = await ref.approveStop!({ layer: "flask", run: "b1b2c3d4", revision }, ctx);
			assert.equal(approved.status, "resumed");
			assert.deepEqual(fake.last("/api/approve", "POST")?.body, {
				layer: "flask",
				run: "b1b2c3d4",
				what: ["vocabulary"],
			});

			fake.runDetail["flask/b1b2c3d4"] = {
				...runDetailFixture(),
				proof_plan: { table: "parsed", rows: [], stopped: { at: "prove", party: "person", approvals: [] } },
			};
			await assert.rejects(
				ref.approveStop!({ layer: "flask", run: "b1b2c3d4", revision }, ctx),
				/does not wait for an approver/,
			);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/approve").length, 1);
		});
	});

	it("asks the stand-in about a waiting run on the revision the queue showed", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const [{ revision }] = (await ref.queue!({}, ctx)).runs;
			const answer = await ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision }, ctx);
			assert.equal(answer.queued, 1);
			assert.deepEqual(fake.last("/api/standin", "POST")?.body, { layer: "flask", run: "b1b2c3d4" });

			// A run with a suggestion, a running run and a changed revision are refused before any write.
			fake.snapshot = {
				...snapshotFixture(),
				runs: [{ ...WAITING_APPROVAL, suggestion: { action: "retry", summary: "Fix it" } }],
			};
			const [{ revision: withSuggestion }] = (await ref.queue!({}, ctx)).runs;
			await assert.rejects(
				ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision: withSuggestion }, ctx),
				/already has a suggestion/,
			);
			fake.snapshot = {
				...snapshotFixture(),
				runs: [{ ...WAITING_APPROVAL, suggestion: { state: "queued" } }],
			};
			const [{ revision: queuedSuggestion }] = (await ref.queue!({}, ctx)).runs;
			await assert.rejects(
				ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision: queuedSuggestion }, ctx),
				/already has a suggestion/,
			);
			const base = snapshotFixture();
			const layer = (base.layers as Record<string, unknown>[])[0];
			fake.snapshot = {
				...base,
				layers: [{ ...layer, standin: { available: false, writable: false, why: "not generated" } }],
			};
			await assert.rejects(
				ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision }, ctx),
				/stand-in is not available.*not generated/,
			);
			fake.snapshot = {
				...base,
				layers: [{ ...layer, standin: { available: true, writable: false, mode: "auto" } }],
			};
			await assert.rejects(ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision }, ctx), /not writable/);
			fake.snapshot = { ...snapshotFixture(), runs: [{ ...WAITING_APPROVAL, status: "landed" }] };
			const [{ revision: landed }] = (await ref.queue!({}, ctx)).runs;
			await assert.rejects(
				ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision: landed }, ctx),
				/failed, died, handed-over or waiting/,
			);
			await assert.rejects(ref.askStandin!({ layer: "flask", run: "b1b2c3d4", revision }, ctx), /decision changed/);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/standin").length, 1);
		});
	});

	it("changes a layer's stand-in mode, pause and Automatic assign on the revision shown", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			const [{ revision }] = (await ref.layers!({}, ctx)).layers;
			const mode = await ref.standinMode!({ layer: "flask", revision, mode: "auto" }, ctx);
			assert.equal(mode.ok, true);
			assert.equal(mode.mode, "auto");
			assert.deepEqual(fake.last("/api/decider", "POST")?.body, { layer: "flask", mode: "auto" });

			const paused = await ref.standinPause!({ layer: "flask", revision, paused: true }, ctx);
			assert.equal(paused.paused, true);
			assert.deepEqual(fake.last("/api/decider", "POST")?.body, { layer: "flask", paused: true });

			const auto = await ref.assignAuto!({ layer: "flask", revision, on: true }, ctx);
			assert.equal(auto.ok, true);
			assert.equal(auto.on, true);
			assert.equal(auto.loop, "off: the stand-in's mode is suggest, not auto");
			assert.deepEqual(fake.last("/api/assign", "POST")?.body, {
				layer: "flask",
				action: "auto",
				on: true,
			});

			await assert.rejects(
				ref.standinMode!({ layer: "flask", revision: "stale", mode: "off" }, ctx),
				/settings changed/,
			);
			const base = snapshotFixture();
			const rawLayer = (base.layers as Record<string, unknown>[])[0];
			fake.snapshot = {
				...base,
				layers: [
					{
						...rawLayer,
						standin: { available: false, writable: false, why: "not generated" },
						assign_auto: { available: false, writable: false, on: false, loop: "off", why: "not generated" },
					},
				],
			};
			const fresh = (await ref.layers!({}, ctx)).layers[0];
			await assert.rejects(
				ref.standinMode!({ layer: "flask", revision: fresh.revision, mode: "off" }, ctx),
				/not available.*not generated/,
			);
			await assert.rejects(
				ref.standinPause!({ layer: "flask", revision: fresh.revision, paused: false }, ctx),
				/not available/,
			);
			await assert.rejects(
				ref.assignAuto!({ layer: "flask", revision: fresh.revision, on: false }, ctx),
				/Automatic assign is not available.*not generated/,
			);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/decider").length, 2);
			assert.equal(
				fake.requests.filter((entry) => entry.path === "/api/assign" && entry.body?.action === "auto").length,
				1,
			);
		});
	});

	it("previews and starts a bulk assign on the previewed runs, and bulk-asks the stand-in", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			fake.assignBulk.flask = {
				layer: "flask",
				plans: [
					{ run: "b1b2c3d4", title: "Fix the parser", kind: "resume", summary: "resume it", skip: "", why: "" },
					{
						run: "c1b2c3d4",
						title: "Ship it",
						kind: "person",
						summary: "settle it",
						skip: "person",
						why: "a person",
					},
				],
				startable: 1,
				start: { enabled: true, why: "" },
				runs: ["b1b2c3d4", "c1b2c3d4"],
				nonce: "n-bulk",
			};
			const preview = await ref.assignBulkPreview!({ layer: "flask" }, ctx);
			assert.equal(preview.nonce, "n-bulk");
			assert.equal(preview.startable, 1);
			assert.match(preview.revision, /^[0-9a-f]{64}$/);
			assert.deepEqual(preview.runs, ["b1b2c3d4", "c1b2c3d4"]);
			assert.deepEqual(preview.plans[0], {
				run: "b1b2c3d4",
				title: "Fix the parser",
				kind: "resume",
				summary: "resume it",
				skip: "",
				why: "",
			});

			const original = fake.assignBulk.flask;
			fake.assignBulk.flask = { ...original, plans: [] };
			await assert.rejects(
				ref.assignBulkStart!(
					{ layer: "flask", revision: preview.revision, confirm: "n-bulk", runs: preview.runs },
					ctx,
				),
				/plans changed/,
			);
			fake.assignBulk.flask = original;
			const started = await ref.assignBulkStart!(
				{ layer: "flask", revision: preview.revision, confirm: "n-bulk", runs: preview.runs },
				ctx,
			);
			assert.equal(started.started, 1);
			assert.deepEqual(started.results[0], {
				run: "b1b2c3d4",
				kind: "resume",
				status: "started",
				run_id: "bbbbbbbb",
				why: "",
				url: "#/run/flask/bbbbbbbb",
			});
			assert.deepEqual(fake.last("/api/assign", "POST")?.body, {
				layer: "flask",
				action: "bulk",
				confirm: "n-bulk",
				runs: ["b1b2c3d4", "c1b2c3d4"],
			});
			await assert.rejects(
				ref.assignBulkStart!({ layer: "flask", revision: "stale", confirm: "n-bulk", runs: preview.runs }, ctx),
				/plans changed/,
			);

			const asked = await ref.askStandinBulk!({ layer: "flask" }, ctx);
			assert.equal(asked.queued, 1);
			assert.deepEqual(fake.last("/api/standin", "POST")?.body, {
				layer: "flask",
				runs: ["b1b2c3d4", "c1b2c3d4"],
			});
			const base = snapshotFixture();
			const rawLayer = (base.layers as Record<string, unknown>[])[0];
			fake.snapshot = {
				...base,
				layers: [
					{
						...rawLayer,
						assign_auto: { available: false, writable: false, on: false, loop: "off", why: "not generated" },
						standin: { available: false, writable: false, why: "not generated" },
					},
				],
			};
			await assert.rejects(ref.assignBulkPreview!({ layer: "flask" }, ctx), /not generated for this layer/);
			await assert.rejects(ref.askStandinBulk!({ layer: "flask" }, ctx), /not available.*not generated/);
			assert.equal(
				fake.requests.filter((entry) => entry.path === "/api/assign" && entry.body?.action === "bulk").length,
				1,
			);
		});
	});

	it("undoes only a stand-in settlement from the fresh snapshot", async () => {
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			fake.snapshot = {
				...snapshotFixture(),
				runs: [
					{
						...WAITING_APPROVAL,
						status: "settled",
						bucket: "settled",
						settlement: { as: "abandoned", via: "stand-in" },
					},
				],
			};
			const listed = await ref.runs!({ bucket: "settled" }, ctx);
			const revision = listed.runs[0].settlement_revision;
			assert.match(revision, /^[0-9a-f]{64}$/);
			await assert.rejects(
				ref.undoSettle!({ layer: "flask", run: "b1b2c3d4", revision: "stale" }, ctx),
				/settlement changed/,
			);
			const undone = await ref.undoSettle!({ layer: "flask", run: "b1b2c3d4", revision }, ctx);
			assert.equal(undone.status, "undone");
			assert.deepEqual(fake.last("/api/settle", "POST")?.body, {
				layer: "flask",
				run: "b1b2c3d4",
				undo: true,
			});

			fake.snapshot = {
				...snapshotFixture(),
				runs: [
					{
						...WAITING_APPROVAL,
						status: "settled",
						bucket: "settled",
						settlement: { as: "abandoned", via: "dashboard" },
					},
				],
			};
			const other = (await ref.runs!({ bucket: "settled" }, ctx)).runs[0].settlement_revision;
			await assert.rejects(
				ref.undoSettle!({ layer: "flask", run: "b1b2c3d4", revision: other }, ctx),
				/Only a stand-in settlement/,
			);
			fake.snapshot = snapshotFixture();
			await assert.rejects(ref.undoSettle!({ layer: "flask", run: "b1b2c3d4", revision }, ctx), /not settled/);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/settle").length, 1);
		});
	});

	it("sends a configured token as a Bearer token", async () => {
		fake.token = "fake-t";
		config = { url: fake.url, token: "fake-t" };
		const { ann, thing } = await dashboardFor("editor");
		await k.holding(ann, k.pi, thing, async (ref, ctx) => {
			await ref.layers!({}, ctx);
			assert.equal(fake.last("/api/snapshot")?.headers.authorization, "Bearer fake-t");
			assert.equal(fake.loginAttempts, 0);
		});
	});
});

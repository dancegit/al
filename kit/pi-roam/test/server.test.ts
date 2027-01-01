// Dashboard permissions and HTTP behavior against an in-process fixture.
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { BACKGROUND_CONTEXT as context } from "@earendil-works/pi-roam/v1";
import { type KindServer, kindServer } from "@earendil-works/pi-roam/v1/testing";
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
		review: { mode: "auto", success: false, summary: "The tests fail after the edit.", rounds: [{ round: 1 }] },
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

			assert.deepEqual(await ref.layers!({}, ctx), {
				layers: [
					{
						key: "flask",
						name: "flask",
						dir: "flask.al",
						description: "A flask app",
						adws: ["zte", "fix"],
						launch_allowed: ["zte", "fix"],
						runs: 3,
						running: 1,
						needs_you: 2,
						waiting_approval: 2,
						can_start: true,
						start_why: "",
					},
				],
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
			});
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

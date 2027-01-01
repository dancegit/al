// The dashboard client against a hermetic fake dashboard: the write guard headers, password login and the cookie kept
// in memory, re-login on an expired session, Bearer tokens, and refusals surfaced with their status and body.

import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { DashboardClient, DashboardError, expandHome, readPassword } from "../client.ts";
import { FakeDashboard } from "./fake-dashboard.ts";

/** An in-memory session store, as the server facet keeps one per dashboard. */
function memorySession() {
	let cookie = "";
	return {
		cookie: async () => cookie,
		remember: async (value: string) => {
			cookie = value;
		},
		forget: async () => {
			cookie = "";
		},
		current: () => cookie,
	};
}

/** A temporary password file with `content`; its folder is removed by `cleanup`. */
async function passwordFile(content: string): Promise<{ file: string; cleanup: () => Promise<void> }> {
	const dir = await mkdtemp(join(tmpdir(), "al-layers-test-"));
	const file = join(dir, "dashboard-password");
	await writeFile(file, content, "utf8");
	return { file, cleanup: () => rm(dir, { recursive: true, force: true }) };
}

describe("the dashboard client", () => {
	let fake: FakeDashboard;
	beforeEach(async () => {
		fake = new FakeDashboard();
		await fake.start();
	});
	afterEach(async () => {
		await fake.close();
	});

	it("reads the snapshot, encodes query parameters and sends the write guard headers on POST", async () => {
		fake.snapshot = { layers: [{ key: "flask" }], runs: [] };
		fake.startable.flask = { layer: "flask", workflows: [] };
		fake.runDetail["my layer/a1b2c3d4"] = { summary: {} };
		const client = new DashboardClient({ url: `${fake.url}/` }, memorySession());
		assert.deepEqual(await client.snapshot(), { layers: [{ key: "flask" }], runs: [] });
		await client.startable("flask");
		assert.deepEqual(fake.last("/api/startable")?.query, { layer: "flask" });
		await client.run("my layer", "a1b2c3d4");
		assert.deepEqual(fake.last("/api/run")?.query, { layer: "my layer", run: "a1b2c3d4" });

		const result = await client.start({
			layer: "flask",
			target: { kind: "workflow", name: "zte" },
			prompt: "fix the failing check",
			request_key: "request-1",
		});
		assert.equal(result.status, "started");
		const sent = fake.last("/api/start", "POST");
		assert.ok(sent !== undefined);
		assert.equal(sent.headers.origin, fake.url);
		assert.equal(sent.headers["x-al-dashboard"], "1");
		assert.equal(sent.headers["content-type"], "application/json");
		assert.deepEqual(sent.body, {
			layer: "flask",
			target: { kind: "workflow", name: "zte" },
			prompt: "fix the failing check",
			request_key: "request-1",
		});
		assert.equal(fake.loginAttempts, 0);
	});

	it("calls the settlement, assign and integrate endpoints with encoded queries", async () => {
		const client = new DashboardClient({ url: fake.url }, memorySession());
		fake.evidence["my layer/b1b2c3d4/landed"] = {
			layer: "my layer",
			run: "b1b2c3d4",
			kind: "landed",
			found: false,
		};
		const evidence = await client.settleEvidence("my layer", "b1b2c3d4", "landed");
		assert.equal(evidence.found, false);
		assert.deepEqual(fake.last("/api/settle/evidence")?.query, {
			layer: "my layer",
			run: "b1b2c3d4",
			kind: "landed",
		});
		await client.settle({ layer: "flask", run: "b1b2c3d4", as: "abandoned", who: "Ann" });
		assert.equal(fake.last("/api/settle", "POST")?.body?.as, "abandoned");
		const undone = await client.undoSettle("flask", "b1b2c3d4");
		assert.equal(undone.status, "undone");
		assert.deepEqual(fake.last("/api/settle", "POST")?.body, { layer: "flask", run: "b1b2c3d4", undo: true });

		fake.assignPreview["flask/b1b2c3d4"] = { kind: "resume", nonce: "n-1" };
		const plan = await client.assignPreview("flask", "b1b2c3d4");
		assert.equal(plan.kind, "resume");
		assert.deepEqual(fake.last("/api/assign/preview")?.query, { layer: "flask", run: "b1b2c3d4" });
		await client.assign({ layer: "flask", run: "b1b2c3d4", action: "start", confirm: "n-1" });
		assert.equal(fake.last("/api/assign", "POST")?.body?.confirm, "n-1");

		fake.assignBulk.flask = {
			layer: "flask",
			plans: [],
			startable: 0,
			start: { enabled: true, why: "" },
			runs: [],
		};
		const bulk = await client.assignBulkPreview("flask");
		assert.equal(bulk.layer, "flask");
		assert.deepEqual(fake.last("/api/assign/bulk")?.query, { layer: "flask" });
		await client.assign({ layer: "flask", action: "bulk", confirm: "n-bulk", runs: ["b1b2c3d4"] });
		assert.deepEqual(fake.last("/api/assign", "POST")?.body, {
			layer: "flask",
			action: "bulk",
			confirm: "n-bulk",
			runs: ["b1b2c3d4"],
		});

		fake.integratePreview["flask/c1b2c3d4"] = { eligible: true, nonce: "i-1" };
		const preview = await client.integratePreview("flask", "c1b2c3d4");
		assert.equal(preview.eligible, true);
		assert.deepEqual(fake.last("/api/integrate/preview")?.query, { layer: "flask", run: "c1b2c3d4" });
		await client.integrate({ layer: "flask", run: "c1b2c3d4", action: "approve", who: "Ann" });
		assert.deepEqual(fake.last("/api/integrate", "POST")?.body, {
			layer: "flask",
			run: "c1b2c3d4",
			action: "approve",
			who: "Ann",
		});
		await client.approve({ layer: "flask", run: "b1b2c3d4", what: ["vocabulary"] });
		assert.deepEqual(fake.last("/api/approve", "POST")?.body?.what, ["vocabulary"]);
		const asked = await client.standin({ layer: "flask", run: "b1b2c3d4" });
		assert.equal(asked.queued, 1);
		assert.deepEqual(fake.last("/api/standin", "POST")?.body, { layer: "flask", run: "b1b2c3d4" });
		const changed = await client.decider({ layer: "flask", mode: "auto" });
		assert.equal(changed.ok, true);
		assert.deepEqual(fake.last("/api/decider", "POST")?.body, { layer: "flask", mode: "auto" });
	});

	it("logs in with the password file, keeps the cookie in memory and logs in again on 401", async () => {
		fake.password = "fake-pw";
		const password = await passwordFile("fake-pw\n");
		try {
			const session = memorySession();
			const client = new DashboardClient({ url: fake.url, passwordFile: password.file }, session);
			// The first request has no cookie: 401 login required, then a login, then the retry.
			assert.deepEqual(await client.snapshot(), fake.snapshot);
			assert.equal(fake.loginAttempts, 1);
			assert.equal(session.current(), fake.sessionId);
			const login = fake.last("/api/login", "POST");
			assert.equal(login?.headers.origin, fake.url);
			assert.equal(login?.headers["x-al-dashboard"], "1");
			assert.deepEqual(login?.body, { password: "fake-pw" });
			// A second request uses the remembered cookie: no new login.
			await client.snapshot();
			assert.equal(fake.loginAttempts, 1);
			assert.equal(fake.requests.filter((entry) => entry.path === "/api/login").length, 1);
			// The dashboard restarted or the session expired: 401 again, one new login, the retry succeeds.
			fake.sessionValid = false;
			await client.snapshot();
			assert.equal(fake.loginAttempts, 2);
		} finally {
			await password.cleanup();
		}
	});

	it("sends a Bearer token and, with a password too, the token on the login as well", async () => {
		fake.token = "tok-123";
		const tokenOnly = new DashboardClient({ url: fake.url, token: "tok-123" }, memorySession());
		await tokenOnly.snapshot();
		assert.equal(fake.last("/api/snapshot")?.headers.authorization, "Bearer tok-123");
		assert.equal(fake.loginAttempts, 0);

		fake.password = "pw";
		const password = await passwordFile("pw\n");
		try {
			const session = memorySession();
			const both = new DashboardClient({ url: fake.url, token: "tok-123", passwordFile: password.file }, session);
			await both.snapshot();
			assert.equal(fake.last("/api/login")?.headers.authorization, "Bearer tok-123");
			assert.equal(fake.loginAttempts, 1);
			assert.equal(session.current(), fake.sessionId);
		} finally {
			await password.cleanup();
		}
	});

	it("does not try a password login for a refused token", async () => {
		fake.token = "tok-123";
		const password = await passwordFile("pw\n");
		try {
			const client = new DashboardClient(
				{ url: fake.url, token: "fake-b", passwordFile: password.file },
				memorySession(),
			);
			await assert.rejects(
				client.snapshot(),
				(error) => error instanceof DashboardError && error.status === 401 && error.message === "token required",
			);
			assert.equal(fake.loginAttempts, 0);
		} finally {
			await password.cleanup();
		}
	});

	it("reports a wrong password once, without looping", async () => {
		fake.password = "right";
		const password = await passwordFile("wrong\n");
		try {
			const session = memorySession();
			await session.remember("stale-cookie");
			const client = new DashboardClient({ url: fake.url, passwordFile: password.file }, session);
			await assert.rejects(
				client.snapshot(),
				(error) =>
					error instanceof DashboardError && error.status === 401 && error.message === "dashboard login refused",
			);
			assert.equal(fake.loginAttempts, 1);
			assert.equal(session.current(), "");
		} finally {
			await password.cleanup();
		}
	});

	it("surfaces a dashboard refusal with its status and JSON body", async () => {
		fake.replies["/api/start"] = () => ({
			status: 409,
			body: {
				error: "This request was started before",
				confirm: "again",
				message: "This request was started before",
				previous: "bbbbbbbb",
				newest: "bbbbbbbb",
			},
		});
		const client = new DashboardClient({ url: fake.url }, memorySession());
		await assert.rejects(
			client.start({ layer: "flask" }),
			(error) =>
				error instanceof DashboardError &&
				error.status === 409 &&
				error.message === "This request was started before" &&
				error.body.confirm === "again",
		);
	});

	it("rejects unsafe URLs and never follows a redirect with credentials", async () => {
		for (const url of [
			"http://example.invalid",
			"https://user@127.0.0.1",
			"https://example.invalid/?s=1",
			"https://example.invalid/#fragment",
		]) {
			assert.throws(() => new DashboardClient({ url }, memorySession()), /expected HTTPS/);
		}
		fake.replies["/api/start"] = () => ({ status: 307, headers: { Location: `${fake.url}/other` }, body: {} });
		const client = new DashboardClient({ url: fake.url }, memorySession());
		await assert.rejects(client.start({}), /cannot reach/);
		assert.equal(fake.last("/other"), undefined);
	});
	it("refuses malformed success replies", async () => {
		fake.replies["/api/start"] = () => ({ status: 200, body: {} });
		const client = new DashboardClient({ url: fake.url }, memorySession());
		await assert.rejects(client.start({}), /incomplete/);
		fake.replies["/api/standin"] = () => ({ status: 202, body: { status: "started" } });
		await assert.rejects(client.standin({ layer: "flask", run: "b1b2c3d4" }), /incomplete/);
		fake.replies["/api/settle"] = () => ({ status: 200, body: { queued: 1 } });
		await assert.rejects(client.settle({ layer: "flask", run: "b1b2c3d4" }), /incomplete/);
		fake.replies["/api/decider"] = () => ({ status: 200, body: { ok: true } });
		await assert.rejects(client.decider({ layer: "flask", mode: "auto" }), /incomplete/);
	});
	it("reports an unreachable dashboard without the credentials", async () => {
		const closed = new FakeDashboard();
		await closed.start();
		const url = closed.url;
		await closed.close();
		const client = new DashboardClient({ url, token: "fake-e" }, memorySession());
		await assert.rejects(client.snapshot(), (error: unknown) => {
			assert.ok(error instanceof Error);
			assert.match(error.message, /cannot reach the al dashboard at http:\/\/127\.0\.0\.1:\d+/);
			assert.ok(!error.message.includes("fake-e"));
			return true;
		});
	});
});

describe("the password file", () => {
	it("expands a leading ~ to the home directory", () => {
		assert.equal(expandHome("~/.config/al/dashboard-password", "/example"), "/example/.config/al/dashboard-password");
		assert.equal(expandHome("~", "/example"), "/example");
		assert.equal(expandHome("/etc/al/password", "/example"), "/etc/al/password");
	});

	it("reads one line, removing the trailing newline, and refuses empty or multi-line files", async () => {
		const ok = await passwordFile("secret\r\n");
		try {
			assert.equal(await readPassword(ok.file), "secret");
		} finally {
			await ok.cleanup();
		}
		const empty = await passwordFile("\n");
		try {
			await assert.rejects(readPassword(empty.file), /is empty/);
		} finally {
			await empty.cleanup();
		}
		const multiline = await passwordFile("two\nlines\n");
		try {
			await assert.rejects(readPassword(multiline.file), /one line/);
		} finally {
			await multiline.cleanup();
		}
		await assert.rejects(
			readPassword("/nonexistent/al-dashboard-password"),
			/cannot read the dashboard password file/,
		);
	});
});

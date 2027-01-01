import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { it } from "node:test";
import { settings } from "../config.ts";

it("only connects an explicitly configured thing and rejects inline credentials", async () => {
	const dir = await mkdtemp(join(tmpdir(), "al-config-"));
	try {
		const path = join(dir, "demo.json");
		const url = "https://example.invalid";
		await writeFile(path, JSON.stringify({ url }));
		const cfg = await settings("demo", dir);
		assert.equal(cfg.url, url);
		assert.equal(cfg.review, false);
		assert.equal(cfg.agentReview, false);
		assert.deepEqual(cfg.launch, []);
		assert.deepEqual(cfg.restart, []);
		await writeFile(
			path,
			JSON.stringify({ url, restart: [{ layer: "demo", workflow: "fix" }], review: true, agentReview: true }),
		);
		const withRestart = await settings("demo", dir);
		assert.deepEqual(withRestart.restart, [{ layer: "demo", workflow: "fix" }]);
		assert.equal(withRestart.review, true);
		assert.equal(withRestart.agentReview, true);
		await assert.rejects(settings("other", dir), /host operator/);
		await assert.rejects(settings("../demo", dir), /Invalid dashboard id/);
		await writeFile(path, JSON.stringify({ url, token: "fake" }));
		await assert.rejects(settings("demo", dir), /host operator/);
	} finally {
		await rm(dir, { recursive: true, force: true });
	}
});

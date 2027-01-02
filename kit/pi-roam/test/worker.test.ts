// The dashboard exposes read tools, workflow start and operator-gated human stand-in tools to agents.
// The plugin is built from a copy in a temporary folder whose `node_modules` links to this one: the build reads the
// Pi Roam package as an install outside the plugin's root, as production does (this folder's own `node_modules` sits
// inside it).

import assert from "node:assert/strict";
import { cp, mkdtemp, readdir, rm, symlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, it } from "node:test";
import { fileURLToPath } from "node:url";
import { agentKind, agentTool, BACKGROUND_CONTEXT as context } from "@earendil-works/pi-roam/v1";
import { ids, type KindServer, kindServer } from "@earendil-works/pi-roam/v1/testing";
import { KindTools, type SessionObjects } from "@earendil-works/pi-roam/v1/worker/harness";
import { DashboardKind } from "../contract.ts";
import { layersPlugin } from "../plugin.ts";
import dashboardServer from "../server.ts";

const ROOT = fileURLToPath(new URL("../", import.meta.url));
const S1 = ids.session("s1");

let k: KindServer<typeof DashboardKind>;
let copy: string;
beforeEach(async () => {
	copy = await mkdtemp(join(tmpdir(), "al-layers-plugin-"));
	for (const entry of await readdir(ROOT)) {
		if (entry.endsWith(".ts") || entry === "plugin.json" || entry === "package.json") {
			await cp(join(ROOT, entry), join(copy, entry));
		}
	}
	await symlink(join(ROOT, "node_modules"), join(copy, "node_modules"));
	k = await kindServer({ name: layersPlugin.name, root: copy, server: dashboardServer }, DashboardKind, context);
});
afterEach(async () => {
	try {
		await k.close();
	} finally {
		await rm(copy, { recursive: true, force: true });
	}
});

/** The dashboard kind's tools as the worker facet declares them (`KindTools`). */
const declared = async () => {
	const contributed = (await k.worker(S1)).contributions(KindTools);
	const entry = contributed.flatMap(({ value }) => value).find(({ kind }) => kind === DashboardKind.name);
	assert.ok(entry !== undefined, "the worker facet declares the dashboard kind's tools");
	return entry;
};

it("exposes reads, workflow start and operator-gated human stand-in tools to agents", async () => {
	const entry = await declared();
	const tools = entry.tools({} as SessionObjects);
	assert.deepEqual(
		tools.map((t) => agentTool(DashboardKind.name, t.name)).sort(),
		[
			"answer",
			"approve",
			"approve_stop",
			"ask_standin",
			"ask_standin_bulk",
			"assign_approve",
			"assign_bulk_preview",
			"assign_bulk_start",
			"assign_preview",
			"assign_start",
			"check_delegation",
			"evidence",
			"integrate_approve",
			"integrate_preview",
			"integrate_start",
			"layers",
			"queue",
			"restart",
			"run",
			"runs",
			"settle",
			"start",
			"undo_settle",
		].map((v) => `al__layers__dashboard__${v}`),
	);
	assert.equal(agentKind(DashboardKind.name), "al__layers__dashboard");
	for (const tool of tools) {
		assert.match(tool.name, /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/, `${tool.name} is a kebab-case verb`);
		assert.ok(tool.description.length > 0, `${tool.name} has a description`);
		assert.ok(tool.description.includes("dashboard"), `${tool.name} says where its dashboard id comes from`);
		assert.equal(typeof tool.structuredOutputSchema, "object", `${tool.name} has a structured output schema`);
		assert.equal(typeof tool.parameters, "object", `${tool.name} has a parameter schema`);
	}
	// Only the read-only and preview tools are safe to replay.
	const safe = tools.filter((tool) => tool.replay === "safe").map(({ name }) => name);
	assert.deepEqual(safe.sort(), [
		"assign-bulk-preview",
		"assign-preview",
		"evidence",
		"integrate-preview",
		"layers",
		"queue",
		"run",
		"runs",
	]);
});

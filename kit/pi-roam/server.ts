// Only the server knows destinations, credentials and the action allowlist.
import { createHash } from "node:crypto";
import {
	type Ctx,
	defineFacet,
	type FacetHost,
	invalid,
	isChordError,
	method,
	nul,
	obj,
	type PiRoamPrincipal,
	str,
} from "@earendil-works/pi-roam/v1";
import { thingServer } from "@earendil-works/pi-roam/v1/server";
import { type BrokerHost, signedAuthority } from "./broker.ts";
import { DashboardClient, DashboardError } from "./client.ts";
import { type Settings, settings } from "./config.ts";
import { DashboardKind } from "./contract.ts";
import { delegation } from "./delegation.ts";
import { layersPlugin } from "./plugin.ts";
import {
	projectAnswer,
	projectApprove,
	projectAssignAuto,
	projectAssignBulkPreview,
	projectAssignBulkStart,
	projectAssignPreview,
	projectAssignStart,
	projectIntegratePreview,
	projectIntegrateStart,
	projectLayers,
	projectRunDetail,
	projectRuns,
	projectSettle,
	projectSettleEvidence,
	projectStandinAsk,
	projectStandinControl,
	projectStart,
	projectSummary,
	projectUndoSettle,
	type Raw,
	rawArray,
	rawObject,
	text,
} from "./project.ts";

/**
 * The remembered `al_dashboard_session` cookies, one per dashboard thing, in a host-lifetime object (never module
 * state, never written to a store): a dashboard restart or an expired session answers 401 and the client logs in
 * again.
 */
const DashboardSessions = layersPlugin.local("sessions", {
	version: 1,
	params: {},
	members: {
		/** The cookie remembered for a dashboard, or `""`. */
		cookie: method(obj({ dashboard: str() }), str()),
		/** Remembers the cookie a login answered. */
		remember: method(obj({ dashboard: str(), cookie: str() }), nul()),
		/** Forgets a dashboard's cookie. */
		forget: method(obj({ dashboard: str() }), nul()),
	},
});

/** Serves the session cookie object on `host`. */
function serveSessions(host: FacetHost<PiRoamPrincipal>): void {
	host.serve(DashboardSessions, (_params, _self) => {
		const cookies = new Map<string, string>();
		return {
			cookie: async ({ dashboard }: { dashboard: string }) => cookies.get(dashboard) ?? "",
			remember: async ({ dashboard, cookie }: { dashboard: string; cookie: string }) => {
				cookies.set(dashboard, cookie);
				return null;
			},
			forget: async ({ dashboard }: { dashboard: string }) => {
				cookies.delete(dashboard);
				return null;
			},
		};
	});
}

/** The dashboard's refusal as one error the tool call reports, keeping its status and its confirm or reason fields. */
function failure(error: unknown): Error {
	if (isChordError(error)) return error;
	if (!(error instanceof DashboardError)) return error instanceof Error ? error : new Error(String(error));
	const body = error.body;
	const parts: string[] = [typeof body.error === "string" && body.error !== "" ? body.error : error.message];
	const reason = text(body.reason);
	if (reason !== "") parts.push(`(reason: ${reason})`);

	const confirm = text(body.confirm);
	if (confirm !== "") {
		const message = text(body.message);
		parts.push(`(confirm required: ${confirm}${message === "" ? "" : ` - ${message}`})`);
		const previous = text(body.previous);
		if (previous !== "") parts.push(`previous run: ${previous}`);
		const newest = text(body.newest);
		if (newest !== "") parts.push(`newest run: ${newest}`);
	}
	return new Error(`al dashboard refused (${error.status}): ${parts.join(" ")}`);
}

/** The revision of one layer's projected stand-in and Automatic-assign controls. */
function layerRevision(layer: Raw, url: string): string {
	return createHash("sha256")
		.update(JSON.stringify([url, text(layer.key), layer.standin ?? null, layer.assign_auto ?? null]))
		.digest("hex");
}

/** Every layer of a snapshot with the revision its setting controls are bound to. */
function layersView(snapshot: Raw, cfg: Settings) {
	const projected = projectLayers(snapshot, cfg.launch, cfg.restart);
	const raw = new Map(
		rawArray(snapshot.layers)
			.map(rawObject)
			.map((layer) => [text(layer.key), layer]),
	);
	return {
		layers: projected.layers.map((layer) => ({
			...layer,
			revision: layerRevision(raw.get(layer.key) ?? {}, cfg.url),
		})),
	};
}

/** The revision of the Needs you runs and plan a bulk preview showed for a layer. */
function bulkRevision(
	layerKey: string,
	snapshot: Raw,
	runs: string[],
	url: string,
	preview: { plans: readonly unknown[]; startable: number; start: { enabled: boolean; why: string } },
): string {
	const rows = new Map(
		rawArray(snapshot.runs)
			.map(rawObject)
			.filter((row) => text(row.layer) === layerKey)
			.map((row) => [text(row.id), row]),
	);
	const parts = runs.map((id) => {
		const row = rows.get(id);
		return row ? [id, reviewRow(row, url).revision] : [id, ""];
	});
	return createHash("sha256")
		.update(JSON.stringify([url, layerKey, parts, preview.plans, preview.startable, preview.start]))
		.digest("hex");
}

/** The revision of one run's displayed settlement record. */
function settlementRevision(layer: string, run: string, settlement: Raw, url: string): string {
	return createHash("sha256")
		.update(JSON.stringify([url, layer, run, settlement]))
		.digest("hex");
}

/** The runs of a snapshot, each settled run attached to the revision of the settlement the dashboard shows. */
function runsView(
	snapshot: Raw,
	filter: Parameters<typeof projectRuns>[1],
	cfg: Settings,
): ReturnType<typeof projectRuns> {
	const out = projectRuns(snapshot, filter);
	const raw = new Map(
		rawArray(snapshot.runs)
			.map(rawObject)
			.map((row) => [`${text(row.layer)}/${text(row.id)}`, row]),
	);
	return {
		runs: out.runs.map((run) => {
			const settlement = rawObject(raw.get(`${run.layer}/${run.id}`)?.settlement);
			return {
				...run,
				settlement_revision:
					run.settlement === null ? "" : settlementRevision(run.layer, run.id, settlement, cfg.url),
			};
		}),
	};
}

/** A validated settlement evidence view, bound to the run and kind that were asked for. */
function evidenceResult(raw: Raw, layer: string, run: string, kind: string) {
	if (
		text(raw.layer) !== layer ||
		text(raw.run) !== run ||
		text(raw.kind) !== kind ||
		typeof raw.found !== "boolean" ||
		!Array.isArray(raw.evidence)
	)
		throw new Error("al layers: incomplete dashboard response; check the evidence before retrying");
	return projectSettleEvidence(raw);
}

/** A fresh snapshot layer whose setting controls still match the revision a person saw. */
async function layerAt(client: DashboardClient, cfg: Settings, args: { layer: string; revision: string }) {
	if (!cfg.review) throw invalid("args", "Human review is disabled by the dashboard operator");
	const snapshot = await client.snapshot();
	const layer = rawArray(snapshot.layers)
		.map(rawObject)
		.find((entry) => text(entry.key) === args.layer);
	if (!layer) throw invalid("args", "Unknown layer in this dashboard");
	if (layerRevision(layer, cfg.url) !== args.revision)
		throw invalid("args", "The layer settings changed. Refresh and review them again.");
	return layer;
}

// Bind a person's decision to the exact proposal they saw. The al token is checked again by al, not shared with agents.
function reviewRow(row: Raw, url: string) {
	const run = projectSummary(row);
	const revision = createHash("sha256")
		.update(
			JSON.stringify([url, run.layer, run.id, run.status, run.commit, run.reason, row.approval, row.suggestion]),
		)
		.digest("hex");
	return { run, revision };
}

// Only an independently authenticated, dedicated host may supply this authority.
export function dashboardFacet(load: (id: string) => Promise<Settings>, broker?: BrokerHost<Ctx<PiRoamPrincipal>>) {
	return defineFacet((host) => {
		const binding = broker && signedAuthority(broker);
		const scopedGuard = binding && delegation(binding.dashboard, binding);
		serveSessions(host);
		thingServer(host, DashboardKind, {
			policy: { restrict: {} },
			implement: ({ thing, self }) => {
				const sessions = self.get(DashboardSessions, {});
				const dedicated = binding?.dashboard === thing;
				const guard = dedicated && scopedGuard ? scopedGuard : delegation<Ctx<PiRoamPrincipal>>(thing);
				async function scoped<T>(fn: () => Promise<T>): Promise<T> {
					try {
						return await fn();
					} catch {
						// No configuration, upstream error, identity or audit oracle on denial.
						throw invalid(
							"args",
							"Delegation unavailable or changed. Write outcome unknown; read and review policy before any new change.",
						);
					}
				}
				async function call<T>(
					ctx: Ctx<PiRoamPrincipal>,
					fn: (client: DashboardClient, config: Settings) => Promise<T>,
				): Promise<T> {
					try {
						// Dedicated workers never get the ambient dashboard client, not even
						// if legacy agentReview, Review or Launch were accidentally granted.
						if (dedicated && ctx.principal?.kind !== "person")
							throw invalid("args", "Use the dedicated evaluation method only");
						const cfg = await load(thing);
						const dashboard = JSON.stringify([thing, cfg.url, cfg.passwordFile]);
						const client = new DashboardClient(cfg, {
							cookie: () => sessions.cookie({ dashboard }, ctx),
							remember: async (cookie) => {
								await sessions.remember({ dashboard, cookie }, ctx);
							},
							forget: async () => {
								await sessions.forget({ dashboard }, ctx);
							},
						});
						return await fn(client, cfg);
					} catch (error) {
						throw failure(error);
					}
				}
				function canReview(ctx: Ctx<PiRoamPrincipal>, cfg: Settings): boolean {
					return ctx.principal?.kind === "person" ? cfg.review === true : cfg.agentReview === true;
				}
				function requireReview(ctx: Ctx<PiRoamPrincipal>, cfg: Settings): void {
					if (canReview(ctx, cfg)) return;
					throw invalid(
						"args",
						ctx.principal?.kind === "person"
							? "Human review is disabled by the dashboard operator"
							: "Agent stand-in review is disabled by the dashboard operator",
					);
				}
				function requireAgentReview(ctx: Ctx<PiRoamPrincipal>, cfg: Settings): void {
					if (ctx.principal?.kind === "person" || cfg.agentReview === true) return;
					throw invalid("args", "Agent stand-in review is disabled by the dashboard operator");
				}
				async function current(
					client: DashboardClient,
					cfg: Settings,
					args: { layer: string; run: string; revision: string },
					ctx: Ctx<PiRoamPrincipal>,
				) {
					requireReview(ctx, cfg);
					const rows = rawArray((await client.snapshot()).runs).map(rawObject);
					const row = rows.find((r) => r.id === args.run && r.layer === args.layer && r.bucket === "needs-you");
					if (!row || reviewRow(row, cfg.url).revision !== args.revision)
						throw invalid("args", "The decision changed. Refresh and review it again.");
					return row;
				}
				async function currentWithSnapshot(
					client: DashboardClient,
					cfg: Settings,
					args: { layer: string; run: string; revision: string },
					ctx: Ctx<PiRoamPrincipal>,
				) {
					requireReview(ctx, cfg);
					const snapshot = await client.snapshot();
					const rows = rawArray(snapshot.runs).map(rawObject);
					const row = rows.find((r) => r.id === args.run && r.layer === args.layer && r.bucket === "needs-you");
					if (!row || reviewRow(row, cfg.url).revision !== args.revision)
						throw invalid("args", "The decision changed. Refresh and review it again.");
					return { snapshot, row };
				}
				return {
					delegationScopes: (_, ctx) => scoped(async () => ({ scopes: await guard.scopes(ctx) })),
					readDelegation: ({ layer, workflow, probeMerge }, ctx) =>
						scoped(() => guard.read(ctx, layer, workflow, probeMerge)),
					setDelegation: ({ layer, workflow, change }, ctx) =>
						scoped(() => guard.update(ctx, layer, workflow, change)),
					checkDelegation: (args, ctx) => scoped(() => guard.evaluate(ctx, args)),
					layers: (_, ctx) => call(ctx, async (client, cfg) => layersView(await client.snapshot(), cfg)),
					runs: (args, ctx) => call(ctx, async (client, cfg) => runsView(await client.snapshot(), args, cfg)),
					run: (args, ctx) =>
						call(ctx, async (client) => projectRunDetail(await client.run(args.layer, args.run))),
					start: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							if (!cfg.launch?.some((entry) => entry.layer === args.layer && entry.workflow === args.workflow))
								throw invalid("args", "This layer and workflow are not enabled for launch by the operator");
							const catalog = await client.startable(args.layer);
							const start = rawObject(catalog.start);
							if (start.enabled !== true || catalog.layer !== args.layer)
								throw invalid(
									"args",
									`starting work in layer ${args.layer} is off: ${text(start.why) || "invalid start catalog"}`,
								);
							const workflow = rawArray(catalog.workflows)
								.map(rawObject)
								.find((w) => w.name === args.workflow);
							if (!workflow) throw invalid("args", "Unknown workflow in this layer");
							const body: Raw = {
								layer: args.layer,
								target: { kind: "workflow", name: args.workflow },
								prompt: args.prompt,
								request_key: args.request_key,
							};
							if (args.class !== undefined) body.class = args.class;
							return projectStart(await client.start(body));
						}),
					restart: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireAgentReview(ctx, cfg);
							const rows = rawArray((await client.snapshot()).runs).map(rawObject);
							const row = rows.find((r) => r.id === args.run && r.layer === args.layer);
							if (!row) throw invalid("args", "Unknown run in this dashboard");
							const workflow = text(row.adw);
							if (!cfg.restart?.some((entry) => entry.layer === args.layer && entry.workflow === workflow))
								throw invalid("args", "Starting this layer and workflow again is not enabled by the operator");
							const status = text(row.status);
							if (status !== "failed" && status !== "died")
								throw invalid("args", "Only a failed or died run is started again");
							if (text(row.replaced_by)) throw invalid("args", "This run was already started again");
							if (text(row.integrates))
								throw invalid("args", "An integration run is not started again: integrate the run it names");
							if (text(rawObject(row.acts_on).kind) === "batch")
								throw invalid("args", "A batch run is started with al batch, not started again");
							const catalog = await client.startable(args.layer);
							const start = rawObject(catalog.start);
							if (start.enabled !== true || catalog.layer !== args.layer)
								throw invalid(
									"args",
									`starting work in layer ${args.layer} is off: ${text(start.why) || "invalid start catalog"}`,
								);
							return projectStart(
								await client.start({
									layer: args.layer,
									again: args.run,
									request_key: args.request_key,
								}),
							);
						}),
					approveStop: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							await current(client, cfg, args, ctx);
							const detail = projectRunDetail(await client.run(args.layer, args.run));
							const stop = detail.proof_stop;
							if (
								!stop ||
								stop.party !== "approver" ||
								stop.approvals.length === 0 ||
								detail.summary.status !== "failed"
							)
								throw invalid("args", "This run does not wait for an approver");
							return projectApprove(
								await client.approve({ layer: args.layer, run: args.run, what: stop.approvals }),
							);
						}),
					askStandin: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const { snapshot, row } = await currentWithSnapshot(client, cfg, args, ctx);
							const status = text(row.status);
							if (!["failed", "died", "handed-over", "waiting"].includes(status))
								throw invalid("args", "The stand-in is asked about a failed, died, handed-over or waiting run");
							const layer = rawArray(snapshot.layers)
								.map(rawObject)
								.find((entry) => text(entry.key) === args.layer);
							if (!layer) throw invalid("args", "Unknown layer in this dashboard");
							const standin = rawObject(layer.standin);
							if (standin.available !== true)
								throw invalid(
									"args",
									`The stand-in is not available for this layer: ${text(standin.why) || "not generated"}`,
								);
							if (standin.writable !== true)
								throw invalid("args", "The stand-in is not writable in this dashboard");
							if (Object.keys(rawObject(row.suggestion)).length > 0)
								throw invalid("args", "This run already has a suggestion");
							return projectStandinAsk(await client.standin({ layer: args.layer, run: args.run }));
						}),
					evidence: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							return evidenceResult(
								rawObject(await client.settleEvidence(args.layer, args.run, args.kind)),
								args.layer,
								args.run,
								args.kind,
							);
						}),
					settle: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							await current(client, cfg, args, ctx);
							if (args.evidence_kind !== "landed" && args.evidence_kind !== "replaced")
								throw invalid("args", "Check landed or replaced evidence before settling");
							evidenceResult(
								rawObject(await client.settleEvidence(args.layer, args.run, args.evidence_kind)),
								args.layer,
								args.run,
								args.evidence_kind,
							);
							const who = args.who.trim();
							if (!who) throw invalid("args", "Missing your name");
							const body: Raw = {
								layer: args.layer,
								run: args.run,
								as: args.as,
								who,
								note: args.note ?? "",
							};
							const by = (args.by ?? "").trim();
							if (by !== "") body.by = by;
							if (args.keep_scratch === true) body.keep_scratch = true;
							return projectSettle(await client.settle(body));
						}),
					standinMode: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const layer = await layerAt(client, cfg, args);
							const standin = rawObject(layer.standin);
							if (standin.available !== true)
								throw invalid(
									"args",
									`The stand-in is not available for this layer: ${text(standin.why) || "not generated"}`,
								);
							if (standin.writable !== true)
								throw invalid("args", "The stand-in is not writable in this dashboard");
							if (!["off", "suggest", "auto"].includes(args.mode))
								throw invalid("args", "The stand-in mode is off, suggest or auto");
							return projectStandinControl(await client.decider({ layer: args.layer, mode: args.mode }));
						}),
					standinPause: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const layer = await layerAt(client, cfg, args);
							const standin = rawObject(layer.standin);
							if (standin.available !== true)
								throw invalid(
									"args",
									`The stand-in is not available for this layer: ${text(standin.why) || "not generated"}`,
								);
							if (standin.writable !== true)
								throw invalid("args", "The stand-in is not writable in this dashboard");
							return projectStandinControl(await client.decider({ layer: args.layer, paused: args.paused }));
						}),
					assignAuto: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const layer = await layerAt(client, cfg, args);
							const auto = rawObject(layer.assign_auto);
							if (auto.available !== true)
								throw invalid(
									"args",
									`Automatic assign is not available for this layer: ${text(auto.why) || "not generated"}`,
								);
							if (auto.writable !== true)
								throw invalid(
									"args",
									`Automatic assign is not writable in this dashboard: ${text(auto.why) || "read only or unavailable"}`,
								);
							return projectAssignAuto(await client.assign({ layer: args.layer, action: "auto", on: args.on }));
						}),
					askStandinBulk: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							const snapshot = await client.snapshot();
							const layer = rawArray(snapshot.layers)
								.map(rawObject)
								.find((entry) => text(entry.key) === args.layer);
							if (!layer) throw invalid("args", "Unknown layer in this dashboard");
							const standin = rawObject(layer.standin);
							if (standin.available !== true)
								throw invalid(
									"args",
									`The stand-in is not available for this layer: ${text(standin.why) || "not generated"}`,
								);
							if (standin.writable !== true)
								throw invalid("args", "The stand-in is not writable in this dashboard");
							const ids = rawArray(snapshot.runs)
								.map(rawObject)
								.filter(
									(row) =>
										text(row.layer) === args.layer &&
										text(row.bucket) === "needs-you" &&
										["failed", "died", "handed-over", "waiting"].includes(text(row.status)) &&
										Object.keys(rawObject(row.suggestion)).length === 0,
								)
								.map((row) => text(row.id))
								.filter((id) => id !== "");
							if (ids.length === 0)
								throw invalid(
									"args",
									"No eligible runs: the stand-in asks about failed, died, handed-over or waiting runs without a suggestion",
								);
							if (ids.length > 200) throw invalid("args", "At most 200 runs can be asked at once");
							return projectStandinAsk(await client.standin({ layer: args.layer, runs: ids }));
						}),
					undoSettle: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							const snapshot = await client.snapshot();
							const row = rawArray(snapshot.runs)
								.map(rawObject)
								.find((entry) => text(entry.layer) === args.layer && text(entry.id) === args.run);
							if (!row) throw invalid("args", "Unknown run in this dashboard");
							const settlement = rawObject(row.settlement);
							if (Object.keys(settlement).length === 0) throw invalid("args", "This run is not settled");
							if (text(settlement.via) !== "stand-in")
								throw invalid("args", "Only a stand-in settlement can be undone here");
							if (settlementRevision(args.layer, args.run, settlement, cfg.url) !== args.revision)
								throw invalid("args", "The settlement changed. Refresh and review it again.");
							return projectUndoSettle(await client.undoSettle(args.layer, args.run));
						}),
					assignBulkPreview: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							const snapshot = await client.snapshot();
							const layer = rawArray(snapshot.layers)
								.map(rawObject)
								.find((entry) => text(entry.key) === args.layer);
							if (!layer) throw invalid("args", "Unknown layer in this dashboard");
							if (rawObject(layer.assign_auto).available !== true)
								throw invalid("args", "Giving runs to an agent is not generated for this layer");
							const preview = projectAssignBulkPreview(await client.assignBulkPreview(args.layer));
							return {
								...preview,
								revision: bulkRevision(args.layer, snapshot, preview.runs, cfg.url, preview),
							};
						}),
					assignBulkStart: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							const snapshot = await client.snapshot();
							const layer = rawArray(snapshot.layers)
								.map(rawObject)
								.find((entry) => text(entry.key) === args.layer);
							if (!layer) throw invalid("args", "Unknown layer in this dashboard");
							if (rawObject(layer.assign_auto).available !== true)
								throw invalid("args", "Giving runs to an agent is not generated for this layer");
							if (args.runs.length === 0 || args.runs.length > 200)
								throw invalid("args", "A bulk start names 1 to 200 runs from the preview");
							const fresh = projectAssignBulkPreview(await client.assignBulkPreview(args.layer));
							if (JSON.stringify(fresh.runs) !== JSON.stringify(args.runs))
								throw invalid("args", "The layer's Needs you runs changed. Refresh and preview again.");
							if (bulkRevision(args.layer, snapshot, fresh.runs, cfg.url, fresh) !== args.revision)
								throw invalid("args", "The layer's plans changed. Refresh and preview again.");
							return projectAssignBulkStart(
								await client.assign({
									layer: args.layer,
									action: "bulk",
									confirm: args.confirm,
									runs: args.runs,
								}),
							);
						}),
					assignPreview: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							return projectAssignPreview(await client.assignPreview(args.layer, args.run));
						}),
					assignStart: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const row = await current(client, cfg, args, ctx);
							if (rawObject(row.assign).script !== true)
								throw invalid("args", "Giving runs to an agent is not generated for this layer");
							const body: Raw = {
								layer: args.layer,
								run: args.run,
								action: "start",
								confirm: args.confirm,
							};
							const note = (args.note ?? "").trim();
							if (note !== "") body.note = note;
							if (args.override === true) body.override = true;
							return projectAssignStart(await client.assign(body));
						}),
					assignApprove: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							await current(client, cfg, args, ctx);
							const who = args.who.trim();
							if (!who) throw invalid("args", "Missing your name");
							return projectAssignPreview(
								await client.assign({
									layer: args.layer,
									run: args.run,
									action: "approve",
									confirm: args.confirm,
									item: args.item,
									who,
								}),
							);
						}),
					integratePreview: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							requireReview(ctx, cfg);
							return projectIntegratePreview(await client.integratePreview(args.layer, args.run));
						}),
					integrateStart: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							await current(client, cfg, args, ctx);
							const body: Raw = {
								layer: args.layer,
								run: args.run,
								action: "start",
								confirm: args.confirm,
							};
							if (args.model_set !== undefined && args.model_set !== "") body.model_set = args.model_set;
							return projectIntegrateStart(await client.integrate(body));
						}),
					integrateApprove: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							await current(client, cfg, args, ctx);
							const who = args.who.trim();
							if (!who) throw invalid("args", "Missing your name");
							return projectIntegrateStart(
								await client.integrate({
									layer: args.layer,
									run: args.run,
									action: "approve",
									who,
								}),
							);
						}),
					queue: (_, ctx) =>
						call(ctx, async (client, cfg) => {
							const rows = rawArray((await client.snapshot()).runs)
								.map(rawObject)
								.filter((row) => row.bucket === "needs-you");
							return { enabled: canReview(ctx, cfg), runs: rows.map((row) => reviewRow(row, cfg.url)) };
						}),
					answer: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const row = await current(client, cfg, args, ctx);
							if (!text(rawObject(row.suggestion).action))
								throw invalid("args", "No suggestion waits for a decision");
							return projectAnswer(
								await client.decision({
									layer: args.layer,
									run: args.run,
									answer: args.answer,
									text: args.text ?? "",
								}),
							);
						}),
					approve: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const row = await current(client, cfg, args, ctx);
							const approval = rawObject(row.approval);
							const token = text(approval.token);
							if (!token || !text(approval.kind) || !args.who.trim())
								throw invalid("args", "Missing approval or approver name");
							const body = {
								layer: args.layer,
								run: args.run,
								who: args.who.trim(),
								note: args.note ?? "",
								token,
							};
							if (approval.kind === "ship") {
								if (!text(rawObject(approval.ship).way)) throw invalid("args", "Missing ship details");
								return projectApprove(await client.approveShip(body));
							}
							const items = rawArray(approval.items).map((i) => text(rawObject(i).id));
							if (!items.length || items.includes("")) throw invalid("args", "Missing approval items");
							return projectApprove(await client.approveResume({ ...body, items }));
						}),
				};
			},
		});
	});
}
export default dashboardFacet(settings);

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
import { DashboardClient, DashboardError } from "./client.ts";
import { type Settings, settings } from "./config.ts";
import { DashboardKind } from "./contract.ts";
import { layersPlugin } from "./plugin.ts";
import {
	projectAnswer,
	projectApprove,
	projectLayers,
	projectRunDetail,
	projectRuns,
	projectStart,
	projectSummary,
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

export function dashboardFacet(load: (id: string) => Promise<Settings>) {
	return defineFacet((host) => {
		serveSessions(host);
		thingServer(host, DashboardKind, {
			policy: { restrict: {} },
			implement: ({ thing, self }) => {
				const sessions = self.get(DashboardSessions, {});
				async function call<T>(
					ctx: Ctx<PiRoamPrincipal>,
					fn: (client: DashboardClient, config: Settings) => Promise<T>,
				): Promise<T> {
					try {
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
				async function current(
					client: DashboardClient,
					cfg: Settings,
					args: { layer: string; run: string; revision: string },
				) {
					if (!cfg.review) throw invalid("args", "Human review is disabled by the dashboard operator");
					const rows = rawArray((await client.snapshot()).runs).map(rawObject);
					const row = rows.find((r) => r.id === args.run && r.layer === args.layer && r.bucket === "needs-you");
					if (!row || reviewRow(row, cfg.url).revision !== args.revision)
						throw invalid("args", "The decision changed. Refresh and review it again.");
					return row;
				}
				return {
					layers: (_, ctx) => call(ctx, async (client, cfg) => projectLayers(await client.snapshot(), cfg.launch)),
					runs: (args, ctx) => call(ctx, async (client) => projectRuns(await client.snapshot(), args)),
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
					queue: (_, ctx) =>
						call(ctx, async (client, cfg) => {
							const rows = rawArray((await client.snapshot()).runs)
								.map(rawObject)
								.filter((row) => row.bucket === "needs-you");
							return { enabled: cfg.review === true, runs: rows.map((row) => reviewRow(row, cfg.url)) };
						}),
					answer: (args, ctx) =>
						call(ctx, async (client, cfg) => {
							const row = await current(client, cfg, args);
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
							const row = await current(client, cfg, args);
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

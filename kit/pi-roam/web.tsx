// The dashboard's page: a Needs you queue with buttons for a person's decisions (approve & resume, approve & ship,
// answer a suggestion, start again, settle, give to an agent, integrate, approve a proof-plan stop), the running
// and recent runs, a Start work form when the operator has allowed workflows, and a run detail dialog. It reads on
// open and polls every 30 seconds while visible.
import { Button, Card, Heading, InlineCode, Input, Stack, Text, TextArea } from "@earendil-works/elanor-react";
import { type Context, defineFacet, type Static, Translations } from "@earendil-works/pi-roam/v1";
import { BuildIcon, ErrorLine, type ThingViewProps, thingPage, useAction, useMe } from "@earendil-works/pi-roam/v1/web";
import { useEffect, useId, useRef, useState } from "react";
import type {
	AssignBulkPreviewOut,
	AssignPreviewOut,
	IntegratePreviewOut,
	PolicyOut,
	SettleEvidenceOut,
} from "./contract.ts";
import {
	DashboardKind,
	DashboardView,
	type DecisionAnswer,
	type LayerSummary,
	type QueueOut,
	type RunApproval,
	type RunDetail,
	type RunSummary,
	type SettleAs,
	type StandinMode,
	type WorkflowClass,
} from "./contract.ts";
import { messages } from "./messages.ts";
import styles from "./web.module.css";

export default defineFacet((_host, self) => {
	thingPage(self, DashboardKind, {
		title: messages.message("title"),
		icon: BuildIcon,
		views: [
			{ id: DashboardView, title: messages.message("queue"), area: "main", component: Inbox, read: [] as const },
		],
	});
	self.contribute(Translations, messages.translations);
});

type Layer = Static<typeof LayerSummary>;
type Run = Static<typeof RunSummary>;
type Approval = Static<typeof RunApproval>;
type Ship = NonNullable<Approval["ship"]>;
type Queue = Static<typeof QueueOut>;
type Row = Static<typeof QueueOut>["runs"][number];
type Klass = Static<typeof WorkflowClass>;
type Choice = Static<typeof DecisionAnswer> | "approve";
type Tab = "needs" | "running" | "recent" | "layers";
type Tool = "restart" | "settle" | "assign" | "integrate" | "approveIntegrate";

type Evidence = Static<typeof SettleEvidenceOut>;
type AssignPlan = Static<typeof AssignPreviewOut>;
type BulkAssignPlan = Static<typeof AssignBulkPreviewOut>;
type IntegratePlan = Static<typeof IntegratePreviewOut>;
type Detail = Static<typeof RunDetail>;
type SettleKind = Static<typeof SettleAs>;
type EvidenceKind = "landed" | "replaced";

const ANSWERS = ["go", "alter", "reject", "explain"] as const;
const ANSWER_LABEL: Record<(typeof ANSWERS)[number], string> = {
	go: "Go ahead",
	alter: "Yes, with changes",
	reject: "Reject",
	explain: "Explain",
};
const CLASSES: readonly Klass[] = ["chore", "bug", "feature", "patch"];
const SETTLE_KINDS: readonly SettleKind[] = ["landed", "superseded", "abandoned", "shipped"];
const ASSIGN_KINDS: Record<string, string> = {
	integrate: "bring it onto its target",
	blockers: "address the review's blockers",
	proof: "collect the proof",
	person: "a person decides",
	check: "resume from the failed check",
	resume: "resume",
	"start-again": "start again",
	none: "nothing to give",
};
const ASK_STATUSES = ["failed", "died", "handed-over", "waiting"];

/** What the card's tools can do; a property is present only when the tick, the operator's config and the run allow it. */
export type DecisionActions = {
	restart?: () => Promise<boolean>;
	evidence?: (kind: "landed" | "replaced") => Promise<Evidence | undefined>;
	settle?: (input: {
		as: SettleKind;
		evidence_kind: EvidenceKind;
		by: string;
		note: string;
		who: string;
		keep_scratch?: boolean;
	}) => Promise<boolean>;
	assignPreview?: () => Promise<AssignPlan>;
	assignStart?: (input: { confirm: string; note: string; override: boolean }) => Promise<boolean>;
	assignApprove?: (input: { confirm: string; item: string; who: string }) => Promise<AssignPlan>;
	integratePreview?: () => Promise<IntegratePlan>;
	integrateStart?: (input: { confirm: string; modelSet: string }) => Promise<boolean>;
	integrateApprove?: (who: string) => Promise<boolean>;
	askStandin?: () => Promise<number | undefined>;
	detail?: () => void;
};

/** A link only for an http(s) URL (run text is untrusted). */
function safeUrl(url: string): string | undefined {
	return /^https?:\/\//i.test(url) ? url : undefined;
}

/** A fresh request key for one start (8–64 letters, digits, _ or -). */
function newKey(): string {
	const bytes = new Uint8Array(12);
	crypto.getRandomValues(bytes);
	return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function settleKind(value: string): SettleKind {
	return (SETTLE_KINDS as readonly string[]).includes(value) ? (value as SettleKind) : "abandoned";
}

function errorText(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function Inbox({ held, thing }: ThingViewProps<typeof DashboardKind>) {
	const action = useAction(held);
	const read = held.can.read;
	const launch = held.can.act;
	const review = held.can.review;
	const me = useMe();
	const myName = me?.kind === "person" ? me.name : "";
	const [tab, setTab] = useState<Tab>("needs");
	const [queue, setQueue] = useState<Queue>();
	const [runs, setRuns] = useState<Run[]>();
	const [layers, setLayers] = useState<Layer[]>();
	const [message, setMessage] = useState("");
	const [detail, setDetail] = useState<{ layer: string; id: string; revision?: string }>();
	const [bulkLayer, setBulkLayer] = useState<string>();
	const started = useRef(false);

	const refreshNeeds = async (ctx: Context) => {
		if (!read) return;
		const r = await read.layers({}, ctx);
		setLayers(r.layers);
		if (review) {
			setQueue(await review.queue({}, ctx));
		} else {
			const rows = await read.runs({ bucket: "needs-you", limit: 200 }, ctx);
			setQueue({ enabled: false, runs: rows.runs.map((run) => ({ run, revision: "" })) });
		}
	};

	const load = (which: Tab, quiet = false) =>
		action.run(async (ctx) => {
			if (!read) return;
			if (!quiet) setMessage("");
			if (which === "needs") {
				await refreshNeeds(ctx);
				return;
			}
			const r = await read.layers({}, ctx);
			setLayers(r.layers);
			if (which === "layers") return;
			const rows = await read.runs(which === "running" ? { bucket: "running", limit: 200 } : { limit: 60 }, ctx);
			setRuns(rows.runs);
		});

	// Load once when the view opens (a call from an effect, never during render).
	useEffect(() => {
		if (started.current) return;
		started.current = true;
		void load("needs");
		// biome-ignore lint/correctness/useExhaustiveDependencies: load once per visit
	}, [load]);

	// Poll the visible tab every 30 seconds; never while another call is out.
	const live = useRef({ tab, load, pending: action.pending });
	live.current = { tab, load, pending: action.pending };
	useEffect(() => {
		const timer = setInterval(() => {
			if (live.current.pending) return;
			if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
			void live.current.load(live.current.tab, true);
		}, 30_000);
		return () => clearInterval(timer);
	}, []);

	if (!read) return null;

	const switchTab = (next: Tab) => {
		setTab(next);
		void load(next);
	};

	const decide = (row: Row, choice: Choice, who: string, note: string) =>
		void action.run(async (ctx) => {
			if (!review) return;
			setMessage("");
			const base = { layer: row.run.layer, run: row.run.id, revision: row.revision };
			const reply =
				choice === "approve"
					? await review.approve({ ...base, who, note }, ctx)
					: await review.answer({ ...base, answer: choice, text: note }, ctx);
			setMessage(`${row.run.layer} / ${row.run.id}: ${reply.status}${reply.message ? ` — ${reply.message}` : ""}`);
			await refreshNeeds(ctx);
		});

	const setStandinModeFor = (layer: Layer, mode: StandinMode) =>
		action.run(async (ctx) => {
			const setMode = review?.standinMode;
			if (!setMode || !read) return;
			setMessage("");
			const res = await setMode({ layer: layer.key, revision: layer.revision, mode }, ctx);
			setMessage(
				`${layer.key}: stand-in mode ${res.mode}${res.paused ? " (paused)" : ""}${res.why ? ` — ${res.why}` : ""}`,
			);
			const r = await read.layers({}, ctx);
			setLayers(r.layers);
		});

	const setStandinPauseFor = (layer: Layer, paused: boolean) =>
		action.run(async (ctx) => {
			const setPause = review?.standinPause;
			if (!setPause || !read) return;
			setMessage("");
			const res = await setPause({ layer: layer.key, revision: layer.revision, paused }, ctx);
			setMessage(`${layer.key}: stand-in ${res.paused ? "paused" : "resumed"}${res.why ? ` — ${res.why}` : ""}`);
			const r = await read.layers({}, ctx);
			setLayers(r.layers);
		});

	const setAssignAutoFor = (layer: Layer, on: boolean) =>
		action.run(async (ctx) => {
			const setAuto = review?.assignAuto;
			if (!setAuto || !read) return;
			setMessage("");
			const res = await setAuto({ layer: layer.key, revision: layer.revision, on }, ctx);
			setMessage(
				`${layer.key}: Automatic assign ${res.on ? "on" : "off"}${res.loop ? ` — ${res.loop}` : res.why ? ` — ${res.why}` : ""}`,
			);
			const r = await read.layers({}, ctx);
			setLayers(r.layers);
		});

	const askStandinBulkFor = (layer: string) =>
		action.run(async (ctx) => {
			const ask = review?.askStandinBulk;
			if (!ask) return;
			setMessage("");
			const res = await ask({ layer }, ctx);
			setMessage(
				res.queued > 0
					? `Stand-in asked about ${layer}: ${res.queued} queued`
					: `Nothing new was queued for ${layer}; the runs may already be waiting for the stand-in`,
			);
			await refreshNeeds(ctx);
		});

	const bulkPreviewFor = (layer: string) => async (): Promise<BulkAssignPlan> => {
		const preview = review?.assignBulkPreview;
		if (!preview) throw new Error("Human review is not enabled");
		const result = await action.run(async (ctx) => {
			setMessage("");
			return await preview({ layer }, ctx);
		});
		if (result.kind === "done") return result.value;
		throw new Error(result.kind === "failed" ? result.error : "busy");
	};

	const bulkStartFor =
		(layer: string) =>
		async (input: { revision: string; confirm: string; runs: string[] }): Promise<boolean> => {
			const start = review?.assignBulkStart;
			if (!start) return false;
			const result = await action.run(async (ctx) => {
				setMessage("");
				const res = await start(
					{
						layer,
						revision: input.revision,
						confirm: input.confirm,
						runs: input.runs,
					},
					ctx,
				);
				setMessage(`${layer}: ${res.started} of ${res.results.length} runs started`);
				await refreshNeeds(ctx);
				return true;
			});
			return result.kind === "done" && result.value === true;
		};

	const undoFor = (run: Run) =>
		action.run(async (ctx) => {
			const undo = review?.undoSettle;
			if (!undo || !read) return;
			setMessage("");
			const res = await undo({ layer: run.layer, run: run.id, revision: run.settlement_revision }, ctx);
			setMessage(`${run.layer} / ${run.id}: settlement ${res.status}`);
			const rows = await read.runs({ limit: 60 }, ctx);
			setRuns(rows.runs);
		});

	const startWork = (input: { layer: string; workflow: string; prompt: string; key: string; klass?: Klass }) =>
		action.run(async (ctx) => {
			if (!launch) return false;
			setMessage("");
			const res = await launch.start(
				{
					layer: input.layer,
					workflow: input.workflow,
					prompt: input.prompt,
					request_key: input.key,
					...(input.klass === undefined ? {} : { class: input.klass }),
				},
				ctx,
			);
			setMessage(
				`Started ${input.layer} / ${input.workflow}: ${res.status}${res.run_id ? ` — run ${res.run_id}` : ""}${res.queued ? ` — ${res.queued}` : ""}${res.message ? ` — ${res.message}` : ""}`,
			);
			return true;
		});

	const restartFor = (row: Row) => async (): Promise<boolean> => {
		const restart = launch?.restart;
		if (!restart) return false;
		const result = await action.run(async (ctx) => {
			setMessage("");
			const res = await restart(
				{
					layer: row.run.layer,
					run: row.run.id,
					request_key: `again-${row.run.id}`,
				},
				ctx,
			);
			setMessage(
				`Start again ${row.run.layer} / ${row.run.workflow}: ${res.status}${res.run_id ? ` — run ${res.run_id}` : ""}${res.existing ? " — existing run" : ""}${res.message ? ` — ${res.message}` : ""}`,
			);
			await refreshNeeds(ctx);
			return true;
		});
		return result.kind === "done" && result.value === true;
	};

	const askStandinFor = (row: Row) => async (): Promise<number | undefined> => {
		const ask = review?.askStandin;
		if (!ask) return undefined;
		const result = await action.run(async (ctx) => {
			setMessage("");
			const res = await ask({ layer: row.run.layer, run: row.run.id, revision: row.revision }, ctx);
			setMessage(
				res.queued > 0
					? `Stand-in asked about ${row.run.layer} / ${row.run.id}: ${res.queued} queued — its suggestion will appear here`
					: `Nothing new was queued for ${row.run.layer} / ${row.run.id}; it may already be waiting for the stand-in`,
			);
			await refreshNeeds(ctx);
			return res.queued;
		});
		return result.kind === "done" ? result.value : undefined;
	};

	const evidenceFor =
		(row: Row) =>
		async (kind: "landed" | "replaced"): Promise<Evidence | undefined> => {
			const evidence = review?.evidence;
			if (!evidence) return undefined;
			const result = await action.run(async (ctx) => {
				setMessage("");
				return await evidence({ layer: row.run.layer, run: row.run.id, kind }, ctx);
			});
			return result.kind === "done" ? result.value : undefined;
		};

	const settleFor =
		(row: Row) =>
		async (input: {
			as: SettleKind;
			evidence_kind: EvidenceKind;
			by: string;
			note: string;
			who: string;
			keep_scratch?: boolean;
		}): Promise<boolean> => {
			const settle = review?.settle;
			if (!settle) return false;
			const result = await action.run(async (ctx) => {
				setMessage("");
				const by = input.by.trim();
				const res = await settle(
					{
						layer: row.run.layer,
						run: row.run.id,
						revision: row.revision,
						as: input.as,
						evidence_kind: input.evidence_kind,
						who: input.who,
						note: input.note,
						...(by === "" ? {} : { by }),
						...(input.keep_scratch === true ? { keep_scratch: true } : {}),
					},
					ctx,
				);
				setMessage(
					`${row.run.layer} / ${row.run.id}: settled as ${res.as}${res.by ? ` by ${res.by}` : ""}${res.who ? ` (${res.who})` : ""}`,
				);
				await refreshNeeds(ctx);
				return true;
			});
			return result.kind === "done" && result.value === true;
		};

	const assignPreviewFor = (row: Row) => async (): Promise<AssignPlan> => {
		const preview = review?.assignPreview;
		if (!preview) throw new Error("Human review is not enabled");
		const result = await action.run(async (ctx) => {
			setMessage("");
			return await preview({ layer: row.run.layer, run: row.run.id }, ctx);
		});
		if (result.kind === "done") return result.value;
		throw new Error(result.kind === "failed" ? result.error : "busy");
	};

	const assignStartFor =
		(row: Row) =>
		async (input: { confirm: string; note: string; override: boolean }): Promise<boolean> => {
			const start = review?.assignStart;
			if (!start) return false;
			const note = input.note.trim();
			const result = await action.run(async (ctx) => {
				setMessage("");
				const res = await start(
					{
						layer: row.run.layer,
						run: row.run.id,
						revision: row.revision,
						confirm: input.confirm,
						...(note === "" ? {} : { note }),
						...(input.override ? { override: true } : {}),
					},
					ctx,
				);
				setMessage(
					`Give to an agent ${row.run.layer} / ${res.run || row.run.id}: ${res.status}${res.kind ? ` (${res.kind})` : ""}${res.run_id ? ` — run ${res.run_id}` : ""}${res.attempt > 0 ? ` — attempt ${res.attempt}` : ""}`,
				);
				await refreshNeeds(ctx);
				return true;
			});
			return result.kind === "done" && result.value === true;
		};

	const assignApproveFor =
		(row: Row) =>
		async (input: { confirm: string; item: string; who: string }): Promise<AssignPlan> => {
			const approve = review?.assignApprove;
			if (!approve) throw new Error("Human review is not enabled");
			const result = await action.run(async (ctx) => {
				setMessage("");
				return await approve(
					{
						layer: row.run.layer,
						run: row.run.id,
						revision: row.revision,
						confirm: input.confirm,
						item: input.item,
						who: input.who,
					},
					ctx,
				);
			});
			if (result.kind === "done") return result.value;
			throw new Error(result.kind === "failed" ? result.error : "busy");
		};

	const integratePreviewFor = (row: Row) => async (): Promise<IntegratePlan> => {
		const preview = review?.integratePreview;
		if (!preview) throw new Error("Human review is not enabled");
		const result = await action.run(async (ctx) => {
			setMessage("");
			return await preview({ layer: row.run.layer, run: row.run.id }, ctx);
		});
		if (result.kind === "done") return result.value;
		throw new Error(result.kind === "failed" ? result.error : "busy");
	};

	const integrateStartFor =
		(row: Row) =>
		async (input: { confirm: string; modelSet: string }): Promise<boolean> => {
			const start = review?.integrateStart;
			if (!start) return false;
			const result = await action.run(async (ctx) => {
				setMessage("");
				const res = await start(
					{
						layer: row.run.layer,
						run: row.run.id,
						revision: row.revision,
						confirm: input.confirm,
						...(input.modelSet === "" ? {} : { model_set: input.modelSet }),
					},
					ctx,
				);
				setMessage(
					`Integrate ${row.run.layer} / ${row.run.id}: ${res.status}${res.run_id ? ` — run ${res.run_id}` : ""}${res.resumed ? " — resumed" : ""}`,
				);
				await refreshNeeds(ctx);
				return true;
			});
			return result.kind === "done" && result.value === true;
		};

	const integrateApproveFor =
		(row: Row) =>
		async (who: string): Promise<boolean> => {
			const approve = review?.integrateApprove;
			if (!approve) return false;
			const result = await action.run(async (ctx) => {
				setMessage("");
				const res = await approve({ layer: row.run.layer, run: row.run.id, revision: row.revision, who }, ctx);
				setMessage(
					`Integrate ${row.run.layer} / ${row.run.id}: ${res.status}${res.run_id ? ` — run ${res.run_id}` : ""}`,
				);
				await refreshNeeds(ctx);
				return true;
			});
			return result.kind === "done" && result.value === true;
		};

	const approveStopFor =
		(target: { layer: string; run: string; revision: string }) => async (): Promise<string | undefined> => {
			const approve = review?.approveStop;
			if (!approve) return undefined;
			const result = await action.run(async (ctx) => {
				setMessage("");
				const res = await approve({ layer: target.layer, run: target.run, revision: target.revision }, ctx);
				const line = `${res.status}${res.message ? ` — ${res.message}` : ""}`;
				setMessage(`${target.layer} / ${target.run}: ${line}`);
				await refreshNeeds(ctx);
				return line;
			});
			return result.kind === "done" ? result.value : undefined;
		};

	const loadDetail = async (layer: string, run: string): Promise<Detail | undefined> => {
		const result = await action.run(async (ctx) => {
			if (!read) return undefined;
			return await read.run({ layer, run }, ctx);
		});
		return result.kind === "done" ? result.value : undefined;
	};

	const reviewEnabled = Boolean(review) && queue?.enabled === true;

	const actionsFor = (row: Row): DecisionActions => {
		const run = row.run;
		const layer = (layers ?? []).find((entry) => entry.key === run.layer);
		const actions: DecisionActions = {
			detail: () => setDetail({ layer: run.layer, id: run.id, revision: row.revision }),
		};
		if (
			launch?.restart &&
			layer?.restart_allowed.includes(run.workflow) === true &&
			(run.status === "failed" || run.status === "died") &&
			run.replaced_by === "" &&
			run.integrates === "" &&
			!run.batch
		) {
			actions.restart = restartFor(row);
		}
		if (reviewEnabled) {
			if (run.settlement === null && run.status !== "running" && run.status !== "unknown") {
				actions.evidence = evidenceFor(row);
				actions.settle = settleFor(row);
			}
			if (run.assignable && run.settlement === null) {
				actions.assignPreview = assignPreviewFor(row);
				actions.assignStart = assignStartFor(row);
				actions.assignApprove = assignApproveFor(row);
			}
			if (run.integrate_offered) {
				actions.integratePreview = integratePreviewFor(row);
				actions.integrateStart = integrateStartFor(row);
			}
			if (run.integrates !== "" && run.status === "waiting" && run.waiting_step === "approve") {
				actions.integrateApprove = integrateApproveFor(row);
			}
			if (
				run.bucket === "needs-you" &&
				ASK_STATUSES.includes(run.status) &&
				run.suggestion === null &&
				layer?.standin_available === true &&
				layer.standin_writable === true
			) {
				actions.askStandin = askStandinFor(row);
			}
		}
		return actions;
	};

	const allowed = (layers ?? []).filter((layer) => layer.launch_allowed.length > 0);
	const running = (layers ?? []).reduce((sum, layer) => sum + layer.running, 0);
	const total = (layers ?? []).reduce((sum, layer) => sum + layer.runs, 0);

	return (
		<section className={styles.page} data-al-dashboard={thing}>
			<header className={styles.header}>
				<div className={styles.bar}>
					<Heading level={2} size={4}>
						al dashboard
					</Heading>
					{layers && (
						<Text className={styles.muted}>
							{layers.length} layers · {total} runs · {running} running
						</Text>
					)}
					<span className={styles.spacer} />
					<Button hierarchy="tertiary" density="compact" pending={action.pending} onClick={() => switchTab(tab)}>
						Refresh
					</Button>
				</div>
				<div className={styles.bar} role="tablist" aria-label="Runs">
					<Button
						role="tab"
						aria-selected={tab === "needs"}
						hierarchy={tab === "needs" ? "secondary" : "tertiary"}
						density="compact"
						onClick={() => switchTab("needs")}
					>
						Needs you{queue ? ` · ${queue.runs.length}` : ""}
					</Button>
					<Button
						role="tab"
						aria-selected={tab === "running"}
						hierarchy={tab === "running" ? "secondary" : "tertiary"}
						density="compact"
						onClick={() => switchTab("running")}
					>
						Running
					</Button>
					<Button
						role="tab"
						aria-selected={tab === "recent"}
						hierarchy={tab === "recent" ? "secondary" : "tertiary"}
						density="compact"
						onClick={() => switchTab("recent")}
					>
						Recent
					</Button>
					<Button
						role="tab"
						aria-selected={tab === "layers"}
						hierarchy={tab === "layers" ? "secondary" : "tertiary"}
						density="compact"
						onClick={() => switchTab("layers")}
					>
						Layers
					</Button>
				</div>
			</header>

			<ErrorLine text={action.error} />
			{message !== "" && <output className={styles.message}>{message}</output>}

			{tab === "needs" && reviewEnabled && layers && (
				<div className={styles.bar} data-al-bulk="">
					{layers
						.filter((layer) => layer.needs_you > 0 && layer.assign_available)
						.map((layer) => (
							<Button
								key={`assign-${layer.key}`}
								hierarchy="secondary"
								density="compact"
								disabled={action.pending}
								onClick={() => setBulkLayer(layer.key)}
							>
								Give all {layer.needs_you} in {layer.key} to agents
							</Button>
						))}
					{layers
						.filter((layer) => layer.needs_you > 0 && layer.standin_available && layer.standin_writable)
						.map((layer) => (
							<Button
								key={`ask-${layer.key}`}
								hierarchy="tertiary"
								density="compact"
								disabled={action.pending}
								onClick={() => void askStandinBulkFor(layer.key)}
							>
								Ask stand-in about all in {layer.key}
							</Button>
						))}
				</div>
			)}
			{tab === "needs" && bulkLayer !== undefined && (
				<BulkAssignPanel
					key={bulkLayer}
					layer={bulkLayer}
					preview={bulkPreviewFor(bulkLayer)}
					start={bulkStartFor(bulkLayer)}
					busy={action.pending}
					onDone={() => setBulkLayer(undefined)}
				/>
			)}
			{tab === "needs" && (
				<NeedsList
					queue={queue}
					review={Boolean(review)}
					pending={action.pending}
					onChoose={decide}
					actionsFor={actionsFor}
					defaultWho={myName}
				/>
			)}
			{held.can.policy && me?.kind === "person" && (
				<DelegationPanel
					key={JSON.stringify([thing, me.person])}
					held={held}
					thing={thing}
					person={me.person}
					active={tab === "layers"}
				/>
			)}
			{tab === "layers" && (
				<LayersPanel
					layers={layers}
					review={reviewEnabled}
					pending={action.pending}
					onMode={(layer, mode) => void setStandinModeFor(layer, mode)}
					onPause={(layer, paused) => void setStandinPauseFor(layer, paused)}
					onAuto={(layer, on) => void setAssignAutoFor(layer, on)}
				/>
			)}
			{tab !== "needs" && tab !== "layers" && (
				<div className={styles.list}>
					{runs === undefined ? (
						<Text className={styles.empty}>{action.pending ? "Loading…" : ""}</Text>
					) : runs.length === 0 ? (
						<Text className={styles.empty}>{tab === "running" ? "Nothing is running." : "No runs yet."}</Text>
					) : (
						runs.map((run) => (
							<RunCard
								key={`${run.layer}/${run.id}`}
								run={run}
								onDetail={() => setDetail({ layer: run.layer, id: run.id })}
								onUndo={
									reviewEnabled && run.settlement_via === "stand-in" && run.settlement_revision !== ""
										? () => void undoFor(run)
										: undefined
								}
							/>
						))
					)}
				</div>
			)}

			{launch && allowed.length > 0 && <LaunchPanel layers={allowed} pending={action.pending} onStart={startWork} />}

			{detail && (
				<RunDetailDialog
					key={`${detail.layer}/${detail.id}`}
					layer={detail.layer}
					runId={detail.id}
					load={() => loadDetail(detail.layer, detail.id)}
					approveStop={
						review && detail.revision !== undefined && detail.revision !== ""
							? approveStopFor({
									layer: detail.layer,
									run: detail.id,
									revision: detail.revision,
								})
							: undefined
					}
					onClose={() => setDetail(undefined)}
				/>
			)}
		</section>
	);
}

// This is not the native AL auto-mode switch. Admin tick alone does not grant operator
// rights: the server checks the signed-in person and host-pinned binding on every call.
type DelegatedPolicy = Static<typeof PolicyOut>;
type DelegationProps = Pick<ThingViewProps<typeof DashboardKind>, "held" | "thing">;
type DelegationScope = { layer: string; workflow: string };
const scopeKey = (s: DelegationScope) => JSON.stringify([s.layer, s.workflow]);
// Same JS realm only, not a durable receipt. Never cache policy rows, credentials,
// errors or caller handles here. Only a higher scoped revision can retire a CAS
// fence. Mounted views keep their own floor even after a detached write settles.
const outstanding = new Map<string, number>();
const observers = new Map<string, Set<(minimum: number) => void>>();
function fenceWrite(key: string, base: number) {
	const minimum = Math.max(outstanding.get(key) ?? 0, base + 1);
	outstanding.set(key, minimum);
	for (const observe of observers.get(key) ?? []) observe(minimum);
}

function DelegationPanel({
	held,
	thing,
	person,
	active = true,
}: DelegationProps & { person: string; active?: boolean }) {
	const api = held.can.policy;
	const action = useAction(held);
	// Never infer authorized workflows from the run list or launch catalog.
	const [scopes, setScopes] = useState<DelegationScope[]>([]);
	const started = useRef(false);
	function discover() {
		if (!active || !api || action.pending) return;
		started.current = true;
		void action.run(async (ctx) => {
			try {
				setScopes((await api.delegationScopes({}, ctx)).scopes);
			} catch {
				// Empty, denied and unreachable look identical. No error or scope oracle.
				setScopes([]);
			}
		});
	}
	// biome-ignore lint/correctness/useExhaustiveDependencies: retry uses the current render; automatic discovery runs once
	useEffect(() => {
		if (!started.current) discover();
	}, [active, api, action]);
	const [selected, select] = useState("");
	if (!api) return null;
	if (!scopes.length) {
		if (!active) return null;
		return (
			<Card className={styles.card}>
				{action.pending || !started.current ? (
					<Text>Checking policy availability…</Text>
				) : (
					<Stack>
						<Text>Policy discovery unavailable.</Text>
						<Button onClick={discover}>Retry discovery</Button>
					</Stack>
				)}
			</Card>
		);
	}
	// Keep independent action lanes and unresolved CAS fences mounted when switching
	// workflows or tabs. Inactive controls render nothing and never initiate calls.
	return (
		<div hidden={!active}>
			<Card className={styles.card}>
				<Heading level={3} size={5}>
					Scoped stand-in policy · dry run only
				</Heading>
				<Text>
					New trusted enrollments default to Automatic. Strictly person-only work, protections and holds still
					apply.
				</Text>
				<Text>
					Automatic requests all five actions. approve resolves only explicit human-reserved ask-human or
					publication gates as an attributed stand-in decision, never as a person; proof, checks, reviews, CI,
					scope and protections are never waived.
				</Text>
				<select aria-label="Delegation scope" value={selected} onChange={(e) => select(e.target.value)}>
					<option value="">Choose layer and workflow</option>
					{scopes.map((s) => (
						<option key={scopeKey(s)} value={scopeKey(s)}>
							{s.layer} / {s.workflow}
						</option>
					))}
				</select>
				{scopes.map((scope) => (
					<ScopeControls
						key={scopeKey(scope)}
						held={held}
						thing={thing}
						scope={scope}
						fenceKey={JSON.stringify([thing, person, scope.layer, scope.workflow])}
						active={active && scopeKey(scope) === selected}
					/>
				))}
			</Card>
		</div>
	);
}

function ScopeControls({
	held,
	thing,
	scope,
	fenceKey,
	active,
}: DelegationProps & {
	scope: DelegationScope;
	fenceKey: string;
	active: boolean;
}) {
	const api = held.can.policy;
	const action = useAction(held);
	const probe = useAction(held);
	const writes = useAction(held);
	const revoke = useAction(held);
	const generation = useRef(0);
	const latestWrite = useRef(0);
	const minimumRevision = useRef(outstanding.get(fenceKey) ?? 0);
	const lastObserved = useRef(-1);
	const [seen, show] = useState<DelegatedPolicy>();
	const [draft, setDraft] = useState<DelegatedPolicy["actions"]>([]);
	const [mode, setMode] = useState<DelegatedPolicy["mode"]>("off");
	const [confirm, setConfirm] = useState(false);
	const [uncertain, setUncertain] = useState(minimumRevision.current > 0);
	useEffect(() => {
		function observe(minimum: number) {
			minimumRevision.current = Math.max(minimumRevision.current, minimum);
			setConfirm(false);
			setUncertain(true);
		}
		const listeners = observers.get(fenceKey) ?? new Set<typeof observe>();
		listeners.add(observe);
		observers.set(fenceKey, listeners);
		const pending = outstanding.get(fenceKey);
		if (pending !== undefined) observe(pending);
		return () => {
			listeners.delete(observe);
			if (!listeners.size) observers.delete(fenceKey);
		};
	}, [fenceKey]);
	useEffect(() => {
		if (!active) setConfirm(false);
	}, [active]);
	if (!active || !api) return null;
	const verbs = ["decide", "resume", "publish-pr", "merge", "approve"] as const;
	const refresh = (operation: "read" | "merge" | "save" | "off") => {
		const off = operation === "off";
		const save = operation === "save";
		const runner = off ? revoke : save ? writes : operation === "merge" ? probe : action;
		if (runner.pending || revoke.pending || (save && (!seen || uncertain))) return;
		const ticket = ++generation.current;
		setConfirm(false);
		if (save || off) {
			latestWrite.current = ticket;
			setUncertain(true);
		}
		function verify(row: DelegatedPolicy) {
			if (
				row.dashboard !== thing ||
				row.layer !== scope.layer ||
				row.workflow !== scope.workflow ||
				(row.enrolled && row.policyRevision === 0)
			)
				throw new Error("Unconfirmed policy scope; read policy again.");
		}
		// Off has its own lane, takes a fresh revision and does exactly one CAS.
		// Never wait for a merge capability probe or use the draft to revoke.
		void runner.run(async (ctx) => {
			let result =
				save && seen ? seen : await api.readDelegation({ ...scope, probeMerge: operation === "merge" }, ctx);
			verify(result);
			if (off || save) {
				const selectedMode = off ? "off" : mode;
				const actions =
					selectedMode === "automatic"
						? [...verbs]
						: selectedMode === "custom"
							? verbs.filter((v) => draft.includes(v))
							: [];
				// A read at the CAS base cannot prove this write is finished, even after
				// a lost response. Only a higher revision rules out a future commit.
				if (off && result.policyRevision >= lastObserved.current) {
					lastObserved.current = result.policyRevision;
					show(result);
				}
				fenceWrite(fenceKey, result.policyRevision);
				result = await api.setDelegation(
					{
						...scope,
						change: {
							principal: result.principal,
							mode: selectedMode,
							enabled: actions.length > 0,
							actions,
							policyRevision: result.policyRevision,
						},
					},
					ctx,
				);
				verify(result);
			}
			// A newer read may supersede a save only once it crosses that fence.
			// Off supersedes the save immediately, including while its own read waits.
			if (ticket !== (save || off ? latestWrite.current : generation.current)) return;
			if (result.policyRevision < lastObserved.current) return;
			lastObserved.current = result.policyRevision;
			// Display even an unchanged observation after a lost response. It neither
			// confirms the write nor suppresses its still-possible completion.
			const pending = outstanding.get(fenceKey) ?? 0;
			minimumRevision.current = Math.max(minimumRevision.current, pending);
			if (result.policyRevision >= pending) outstanding.delete(fenceKey);
			const unresolved = result.policyRevision < minimumRevision.current;
			if (!unresolved) latestWrite.current = 0;
			setUncertain(unresolved);
			setConfirm(false);
			show(result);
			setMode(result.mode);
			setDraft([...result.actions]);
		});
	};
	return (
		<>
			<Button disabled={action.pending || revoke.pending} onClick={() => refresh("read")}>
				Read policy
			</Button>
			<Button disabled={revoke.pending} onClick={() => refresh("off")}>
				Turn off now
			</Button>
			{uncertain && (
				<Text>Write unconfirmed. Outcome unresolved. Read again for a newer revision or turn off now.</Text>
			)}
			<ErrorLine text={action.error} />
			{uncertain && <ErrorLine text={revoke.error} />}
			{uncertain && <ErrorLine text={writes.error} />}
			<ErrorLine text={probe.error} />
			{seen && (
				<Stack>
					{uncertain ? (
						<Text>
							Observation only · unresolved · mode {seen.mode} · {seen.principal} · revision{" "}
							{seen.policyRevision} · {seen.enrolled ? "enrolled" : "not enrolled"}
						</Text>
					) : (
						<Text>
							Last read · {seen.principal} · revision {seen.policyRevision} · {seen.mode} ·{" "}
							{seen.enrolled ? "enrolled" : "not enrolled"}. Observation only, not a write receipt.
						</Text>
					)}
					<Text>
						Requested: {seen.actions.join(", ") || "none"}. Effective AL ceiling:{" "}
						{seen.effectiveActions.join(", ") || "none"}
					</Text>
					{verbs.map(
						(verb) =>
							seen.inactiveReasons[verb] && (
								<Text key={verb}>
									{verb}: {seen.inactiveReasons[verb]}
								</Text>
							),
					)}
					{!seen.mergeAvailable && (
						<Text>
							Merge unavailable or unchecked: requires signed standing permission, reviewed layer exception,
							isolated watcher and remote atomic head + base.
						</Text>
					)}
					<Button disabled={probe.pending || revoke.pending || writes.pending} onClick={() => refresh("merge")}>
						Reload and check merge readiness
					</Button>
					<Text>
						Last verified dry outcome here:{" "}
						{seen.lastOutcome
							? seen.lastOutcome.action +
								" · " +
								seen.lastOutcome.status +
								" · audit " +
								seen.lastOutcome.auditId
							: "none for this revision"}
					</Text>
					<select
						aria-label="Requested mode"
						value={mode}
						disabled={writes.pending || revoke.pending || uncertain}
						onChange={(e) => {
							setConfirm(false);
							setMode(e.target.value as DelegatedPolicy["mode"]);
						}}
					>
						<option value="automatic">Automatic · request all five within host limits</option>
						<option value="custom">Custom · choose actions</option>
						<option value="manual">Manual · human decisions only</option>
						<option value="off">Off · revoke delegation</option>
					</select>
					{mode === "custom" && (
						<>
							{verbs.map((verb) => (
								<label key={verb}>
									<input
										type="checkbox"
										checked={draft.includes(verb)}
										disabled={writes.pending || revoke.pending || uncertain}
										onChange={(e) => {
											setConfirm(false);
											setDraft(e.target.checked ? [...draft, verb] : draft.filter((a) => a !== verb));
										}}
									/>
									{verb}
								</label>
							))}
						</>
					)}
					<Button
						disabled={
							writes.pending ||
							revoke.pending ||
							uncertain ||
							(mode === "custom" && !draft.length) ||
							(!seen.enrolled && (mode === "custom" || mode === "automatic"))
						}
						onClick={() => (confirm ? refresh(mode === "off" ? "off" : "save") : setConfirm(true))}
					>
						{confirm
							? "Confirm: " + mode + (mode === "custom" ? " · " + draft.join(", ") : "")
							: "Review requested policy"}
					</Button>
				</Stack>
			)}
		</>
	);
}

/** Per-layer counts, stand-in mode/pause and Automatic assign controls; writes need the review tick. */
export function LayersPanel({
	layers,
	review,
	pending,
	onMode,
	onPause,
	onAuto,
}: {
	layers?: Layer[];
	review: boolean;
	pending: boolean;
	onMode?: (layer: Layer, mode: StandinMode) => void;
	onPause?: (layer: Layer, paused: boolean) => void;
	onAuto?: (layer: Layer, on: boolean) => void;
}) {
	if (layers === undefined) return <Text className={styles.empty}>{pending ? "Loading…" : ""}</Text>;
	return (
		<div className={styles.list}>
			{!review && (
				<Text className={styles.muted} data-al-layers-readonly="">
					Read only. The operator has not enabled review for this dashboard.
				</Text>
			)}
			{layers.length === 0 && <Text className={styles.empty}>No layers watched.</Text>}
			{layers.map((layer) => {
				const canStandin = review && layer.standin_available && layer.standin_writable && !pending;
				const canAuto = review && layer.assign_available && layer.assign_writable && !pending;
				return (
					<Card key={layer.key} className={styles.card} data-al-layer={layer.key}>
						<div className={styles.bar}>
							<span className={styles.layer}>{layer.key}</span>
							<Text className={styles.muted}>
								{layer.runs} runs · {layer.running} running · {layer.needs_you} needs you
							</Text>
						</div>
						{layer.description !== "" && <Text className={styles.muted}>{layer.description}</Text>}
						<Text className={styles.muted}>
							Workflows: {layer.adws.length > 0 ? layer.adws.join(", ") : "none"}
							{layer.can_start ? "" : ` · starting off${layer.start_why ? `: ${layer.start_why}` : ""}`}
						</Text>
						<div className={styles.block}>
							<Text className={styles.confirmTitle}>Stand-in</Text>
							<div className={styles.bar}>
								<select
									aria-label={`Stand-in mode for ${layer.key}`}
									value={layer.standin_mode || "off"}
									disabled={!canStandin}
									onChange={(event) => onMode?.(layer, event.target.value as StandinMode)}
								>
									<option value="off">off</option>
									<option value="suggest">suggest</option>
									<option value="auto">auto</option>
								</select>
								<Button
									hierarchy="secondary"
									density="compact"
									disabled={!canStandin}
									onClick={() => onPause?.(layer, !layer.standin_paused)}
								>
									{layer.standin_paused ? "Resume stand-in" : "Pause stand-in"}
								</Button>
							</div>
							<Text className={styles.muted}>
								{layer.standin_available
									? `${layer.standin_paused ? "Paused" : "Active"} · loop ${layer.standin_loop || "unknown"}`
									: `Unavailable${layer.standin_why ? `: ${layer.standin_why}` : ""}`}
								{layer.standin_available && layer.standin_why !== ""
									? ` · ${layer.standin_writable ? layer.standin_why : `not writable: ${layer.standin_why}`}`
									: ""}
							</Text>
						</div>
						<div className={styles.block}>
							<Text className={styles.confirmTitle}>Automatic assign</Text>
							<div className={styles.bar}>
								<Button
									hierarchy="secondary"
									density="compact"
									disabled={!canAuto}
									onClick={() => onAuto?.(layer, !layer.assign_auto)}
								>
									{layer.assign_auto ? "Turn Automatic off" : "Turn Automatic on"}
								</Button>
								<Text className={styles.muted}>{layer.assign_auto ? "On" : "Off"}</Text>
							</div>
							<Text className={styles.muted}>
								{layer.assign_available
									? `Loop ${layer.assign_loop || "unknown"}${layer.assign_why ? ` · ${layer.assign_why}` : ""}`
									: `Unavailable${layer.assign_why ? `: ${layer.assign_why}` : ""}`}
							</Text>
						</div>
					</Card>
				);
			})}
		</div>
	);
}

function NeedsList({
	queue,
	review,
	pending,
	onChoose,
	actionsFor,
	defaultWho,
}: {
	queue: Queue | undefined;
	review: boolean;
	pending: boolean;
	onChoose: (row: Row, choice: Choice, who: string, note: string) => void;
	actionsFor: (row: Row) => DecisionActions;
	defaultWho?: string;
}) {
	if (queue === undefined) return <Text className={styles.empty}>{pending ? "Loading…" : ""}</Text>;
	const writable = review && queue.enabled;
	const anyRestart = queue.runs.some((row) => actionsFor(row).restart !== undefined);
	return (
		<div className={styles.list}>
			{!writable && !anyRestart && (
				<Text className={styles.muted} data-al-readonly="">
					Read only.{" "}
					{review
						? "The operator has not enabled review for this dashboard."
						: "You can view these runs but need Editor permission to act."}
				</Text>
			)}
			{queue.runs.length === 0 && <Text className={styles.empty}>Nothing needs you.</Text>}
			{queue.runs.map((row) => (
				<Decision
					key={`${row.run.layer}/${row.run.id}/${row.revision}`}
					row={row}
					writable={writable && !pending}
					busy={pending}
					onChoose={(choice, who, note) => onChoose(row, choice, who, note)}
					actions={actionsFor(row)}
					defaultWho={defaultWho}
				/>
			))}
		</div>
	);
}

/** One run header line: layer, id, workflow, status and cost. */
function RunHeader({ run }: { run: Run }) {
	return (
		<div className={styles.bar}>
			<span className={styles.layer}>{run.layer}</span>
			<InlineCode>{run.id}</InlineCode>
			<span className={styles.badge}>{run.workflow}</span>
			{run.status !== "" && <span className={styles.badge}>{run.status}</span>}
			{run.cost !== null && <Text className={styles.muted}>${run.cost.toFixed(2)}</Text>}
		</div>
	);
}

/** Branch and failed step, when the run has them. */
function RunFacts({ run }: { run: Run }) {
	if (run.failed_step === "" && run.branch === "") return null;
	return (
		<Text className={styles.muted}>
			{run.failed_step !== "" && (
				<>
					failed at <InlineCode>{run.failed_step}</InlineCode>{" "}
				</>
			)}
			{run.failed_step !== "" && run.branch !== "" ? "· " : ""}
			{run.branch !== "" && (
				<>
					branch <InlineCode>{run.branch}</InlineCode>
				</>
			)}
		</Text>
	);
}

/** A run in the Running or Recent list. */
export function RunCard({ run, onDetail, onUndo }: { run: Run; onDetail?: () => void; onUndo?: () => void }) {
	const pr = safeUrl(run.pr_url);
	return (
		<Card className={styles.card}>
			<div className={styles.bar}>
				<RunHeader run={run} />
				<span className={styles.spacer} />
				{onDetail && (
					<Button hierarchy="tertiary" density="compact" onClick={onDetail}>
						Details
					</Button>
				)}
				{onUndo && (
					<Button hierarchy="tertiary" density="compact" onClick={onUndo}>
						Undo settlement
					</Button>
				)}
			</div>
			{run.title !== "" && (
				<Heading level={3} size={5}>
					{run.title}
				</Heading>
			)}
			{run.current_step !== "" || run.current_action !== "" ? (
				<Text>
					{run.current_step !== "" && <strong>{run.current_step}</strong>}
					{run.current_step !== "" && run.current_action !== "" ? " · " : ""}
					{run.current_action}
				</Text>
			) : null}
			{run.reason !== "" && <Text className={styles.muted}>{run.reason}</Text>}
			{run.next !== "" && <Text className={styles.muted}>{run.next}</Text>}
			<RunFacts run={run} />
			{pr && (
				<Text>
					<a href={pr} target="_blank" rel="noopener noreferrer">
						{run.pr_number !== null ? `Pull request #${run.pr_number}` : "Open pull request"}
					</a>
				</Text>
			)}
		</Card>
	);
}

/** What a ship approval would do. */
function ShipDetails({ ship }: { ship: Ship }) {
	const pr = safeUrl(ship.pr_url);
	const shown = ship.files.slice(0, 30);
	return (
		<div className={styles.ship}>
			<Text>
				<strong>{ship.label || "Approve & ship"}</strong>
				{ship.way !== "" && ` — ${ship.way}`}
				{ship.target !== "" && ` into ${ship.target}`}
				{ship.commit !== "" && ` @ ${ship.commit.slice(0, 12)}`}
			</Text>
			<Text className={styles.muted}>
				{ship.diff_lines} line{ship.diff_lines === 1 ? "" : "s"} in {ship.files_total} file
				{ship.files_total === 1 ? "" : "s"}
			</Text>
			{ship.reasons.length > 0 && <Text className={styles.muted}>Reasons: {ship.reasons.join(" · ")}</Text>}
			{shown.length > 0 && (
				<div className={styles.paths}>
					{shown.map((file) => (
						<InlineCode key={file}>{file}</InlineCode>
					))}
					{ship.files_total > shown.length && (
						<Text className={styles.muted}>and {ship.files_total - shown.length} more</Text>
					)}
				</div>
			)}
			{ship.checks.length > 0 && (
				<ul className={styles.checks}>
					{ship.checks.map((check, index) => (
						<li key={`${check.name}-${check.phase}-${index}`}>
							<InlineCode>{check.state || "unknown"}</InlineCode> {check.name}
							{check.phase !== "" && <span className={styles.muted}> ({check.phase})</span>}
						</li>
					))}
				</ul>
			)}
			{pr && (
				<Text>
					<a href={pr} target="_blank" rel="noopener noreferrer">
						Open pull request
					</a>
				</Text>
			)}
		</div>
	);
}

/** One run under Needs you: its details and the buttons for a person's decision. */
export function Decision({
	row,
	writable,
	onChoose,
	actions,
	busy = false,
	defaultWho = "",
}: {
	row: Row;
	writable: boolean;
	onChoose: (choice: Choice, who: string, note: string) => void;
	actions?: DecisionActions;
	busy?: boolean;
	defaultWho?: string;
}) {
	const { run } = row;
	const { approval, suggestion } = run;
	const uid = useId();
	const [choice, setChoice] = useState<Choice>();
	const [who, setWho] = useState(defaultWho);
	const [note, setNote] = useState("");
	const [tool, setTool] = useState<Tool>();
	const [asked, setAsked] = useState(false);
	const reset = () => {
		setChoice(undefined);
		setWho(defaultWho);
		setNote("");
	};
	const confirm = () => {
		if (choice === undefined) return;
		onChoose(choice, who.trim(), note);
		reset();
	};
	const approveLabel = approval?.kind === "ship" ? "Approve & ship" : "Approve & resume all items";
	const confirmLabel = choice === "approve" ? approveLabel : choice === undefined ? "" : ANSWER_LABEL[choice];
	const confirmDisabled = choice === "approve" ? who.trim() === "" : choice === "alter" && note.trim() === "";
	const hasTools = Boolean(
		actions?.restart ||
			actions?.settle ||
			actions?.assignPreview ||
			actions?.integratePreview ||
			actions?.integrateApprove ||
			actions?.askStandin,
	);

	return (
		<Card className={styles.card} data-al-run={`${run.layer}/${run.id}`}>
			<div className={styles.bar}>
				<RunHeader run={run} />
				<span className={styles.spacer} />
				{actions?.detail && (
					<Button hierarchy="tertiary" density="compact" onClick={actions.detail}>
						Details
					</Button>
				)}
			</div>
			{run.title !== "" && (
				<Heading level={3} size={5}>
					{run.title}
				</Heading>
			)}
			{run.reason !== "" && <Text>{run.reason}</Text>}
			{run.next !== "" && <Text className={styles.muted}>{run.next}</Text>}
			<RunFacts run={run} />

			{approval && (
				<div className={styles.block}>
					<Heading level={4} size={6}>
						{approval.kind === "ship" ? "Ship approval" : "Approval needed"}
						{approval.from_step !== "" ? ` · ${approval.from_step}` : ""}
					</Heading>
					{approval.after !== "" && <Text className={styles.muted}>{approval.after}</Text>}
					{approval.items.length > 0 && (
						<ul className={styles.items}>
							{approval.items.map((item) => (
								<li key={item.id}>
									<Text>
										{item.kind !== "" && <strong>{item.kind} </strong>}
										{item.text}
									</Text>
									{item.paths.length > 0 && (
										<div className={styles.paths}>
											{item.paths.map((path) => (
												<InlineCode key={path}>{path}</InlineCode>
											))}
										</div>
									)}
								</li>
							))}
						</ul>
					)}
					{approval.ship && <ShipDetails ship={approval.ship} />}
					{writable && (
						<Stack direction="row" gap="xSmall" wrap="wrap">
							<Button hierarchy="primary" onClick={() => setChoice("approve")}>
								{approveLabel}
							</Button>
						</Stack>
					)}
				</div>
			)}

			{suggestion && (
				<div className={styles.block}>
					<Heading level={4} size={6}>
						Suggestion{suggestion.kind !== "" ? ` · ${suggestion.kind}` : ""}
					</Heading>
					{suggestion.summary !== "" && <Text>{suggestion.summary}</Text>}
					{suggestion.situation !== "" && <Text className={styles.muted}>{suggestion.situation}</Text>}
					{suggestion.instructions !== "" && <Text className={styles.prewrap}>{suggestion.instructions}</Text>}
					{suggestion.from_step !== "" && <Text className={styles.muted}>From step: {suggestion.from_step}</Text>}
					{suggestion.held !== "" && <Text className={styles.muted}>{suggestion.held}</Text>}
					{writable && (
						<Stack direction="row" gap="xSmall" wrap="wrap">
							{ANSWERS.map((answer) => (
								<Button
									key={answer}
									hierarchy={answer === "go" ? "primary" : "secondary"}
									density="compact"
									onClick={() => setChoice(answer)}
								>
									{ANSWER_LABEL[answer]}
								</Button>
							))}
						</Stack>
					)}
				</div>
			)}

			{writable && choice !== undefined && (
				<div className={styles.confirm}>
					<Text className={styles.confirmTitle}>
						Confirm for {run.layer} / {run.id}: {confirmLabel}
					</Text>
					{choice === "approve" && (
						<div className={styles.field}>
							<label htmlFor={`${uid}-who`}>Your name</label>
							<Input
								id={`${uid}-who`}
								maxLength={80}
								value={who}
								placeholder="Who approves"
								onChange={(event) => setWho(event.target.value)}
							/>
						</div>
					)}
					<div className={styles.field}>
						<label htmlFor={`${uid}-note`}>{choice === "alter" ? "The change to make" : "Note (optional)"}</label>
						<TextArea
							id={`${uid}-note`}
							rows={2}
							maxLength={500}
							value={note}
							onChange={(event) => setNote(event.target.value)}
						/>
					</div>
					<Stack direction="row" gap="xSmall" wrap="wrap">
						<Button hierarchy="primary" semantic="positive" disabled={confirmDisabled} onClick={confirm}>
							Confirm
						</Button>
						<Button hierarchy="tertiary" onClick={reset}>
							Cancel
						</Button>
					</Stack>
				</div>
			)}

			{hasTools && actions && (
				<div className={styles.block}>
					<Stack direction="row" gap="xSmall" wrap="wrap">
						{actions.restart && (
							<Button
								hierarchy="secondary"
								density="compact"
								disabled={busy}
								onClick={() => setTool(tool === "restart" ? undefined : "restart")}
							>
								Start again
							</Button>
						)}
						{actions.assignPreview && (
							<Button
								hierarchy="secondary"
								density="compact"
								disabled={busy}
								onClick={() => setTool(tool === "assign" ? undefined : "assign")}
							>
								{tool === "assign" ? "Close plan" : "Give to an agent"}
							</Button>
						)}
						{actions.integratePreview && (
							<Button
								hierarchy="secondary"
								density="compact"
								disabled={busy}
								onClick={() => setTool(tool === "integrate" ? undefined : "integrate")}
							>
								{tool === "integrate" ? "Close integration" : "Resolve with an agent"}
							</Button>
						)}
						{actions.integrateApprove && (
							<Button
								hierarchy="secondary"
								density="compact"
								disabled={busy}
								onClick={() => setTool(tool === "approveIntegrate" ? undefined : "approveIntegrate")}
							>
								{tool === "approveIntegrate" ? "Close" : "Approve and ship"}
							</Button>
						)}
						{actions.settle && (
							<Button
								hierarchy="secondary"
								density="compact"
								disabled={busy}
								onClick={() => setTool(tool === "settle" ? undefined : "settle")}
							>
								{tool === "settle" ? "Close settle" : "Settle"}
							</Button>
						)}
						{actions.askStandin && (
							<Button
								hierarchy="secondary"
								density="compact"
								disabled={busy || asked}
								onClick={() => {
									void actions.askStandin?.().then((queued) => {
										if (queued !== undefined && queued > 0) setAsked(true);
									});
								}}
							>
								{asked ? "Stand-in asked" : "Ask the stand-in"}
							</Button>
						)}
					</Stack>

					{tool === "restart" && actions.restart && (
						<div className={styles.confirm}>
							<Text className={styles.confirmTitle}>
								Start {run.layer} / {run.workflow} again from run {run.id}?
							</Text>
							<Text className={styles.muted}>
								The new run uses the request run {run.id} recorded and records that it replaces it.
							</Text>
							<Stack direction="row" gap="xSmall" wrap="wrap">
								<Button
									hierarchy="primary"
									semantic="positive"
									disabled={busy}
									onClick={() => {
										void actions.restart?.().then((ok) => {
											if (ok) setTool(undefined);
										});
									}}
								>
									Confirm start again
								</Button>
								<Button hierarchy="tertiary" onClick={() => setTool(undefined)}>
									Cancel
								</Button>
							</Stack>
						</div>
					)}

					{tool === "settle" && actions.evidence && actions.settle && (
						<SettlePanel
							run={run}
							evidence={actions.evidence}
							settle={actions.settle}
							busy={busy}
							defaultWho={defaultWho}
							onDone={() => setTool(undefined)}
						/>
					)}

					{tool === "assign" && actions.assignPreview && actions.assignStart && actions.assignApprove && (
						<AssignPanel
							preview={actions.assignPreview}
							start={actions.assignStart}
							approve={actions.assignApprove}
							busy={busy}
							defaultWho={defaultWho}
							onDone={() => setTool(undefined)}
						/>
					)}

					{tool === "integrate" && actions.integratePreview && actions.integrateStart && (
						<IntegratePanel
							preview={actions.integratePreview}
							start={actions.integrateStart}
							busy={busy}
							onDone={() => setTool(undefined)}
						/>
					)}

					{tool === "approveIntegrate" && actions.integrateApprove && (
						<ApproveIntegratePanel
							run={run}
							approve={actions.integrateApprove}
							busy={busy}
							defaultWho={defaultWho}
							onDone={() => setTool(undefined)}
						/>
					)}
				</div>
			)}
		</Card>
	);
}

/** Settlement of a finished run: evidence first, then the form (as, by, note, who) and Settle. */
function SettlePanel({
	run,
	evidence,
	settle,
	busy,
	defaultWho = "",
	onDone,
}: {
	run: Run;
	evidence: (kind: EvidenceKind) => Promise<Evidence | undefined>;
	settle: (input: {
		as: SettleKind;
		evidence_kind: EvidenceKind;
		by: string;
		note: string;
		who: string;
		keep_scratch?: boolean;
	}) => Promise<boolean>;
	busy: boolean;
	defaultWho?: string;
	onDone: () => void;
}) {
	const uid = useId();
	const [found, setFound] = useState<Evidence>();
	const [evidenceKind, setEvidenceKind] = useState<EvidenceKind>();
	const [as, setAs] = useState<SettleKind>("abandoned");
	const [by, setBy] = useState("");
	const [note, setNote] = useState("");
	const [who, setWho] = useState(defaultWho);
	const [keepScratch, setKeepScratch] = useState(false);
	const [working, setWorking] = useState(false);
	const check = async (kind: EvidenceKind) => {
		setWorking(true);
		try {
			const result = await evidence(kind);
			if (!result || result.layer !== run.layer || result.run !== run.id || result.kind !== kind) {
				setFound(undefined);
				setEvidenceKind(undefined);
				return;
			}
			setFound(result);
			setEvidenceKind(kind);
			if (result.no_commits) {
				setAs("abandoned");
			} else if (result.found) {
				setAs(settleKind(result.as));
				setBy(result.by);
				setNote(result.note);
			}
		} finally {
			setWorking(false);
		}
	};
	const submit = async () => {
		if (who.trim() === "" || evidenceKind === undefined) return;
		setWorking(true);
		try {
			const ok = await settle({
				as,
				evidence_kind: evidenceKind,
				by,
				note,
				who: who.trim(),
				...(keepScratch ? { keep_scratch: true } : {}),
			});
			if (ok) onDone();
		} finally {
			setWorking(false);
		}
	};
	const locked = working || busy;
	const byRequired = as === "shipped" && by.trim() === "";
	const settleLabel = found?.found ? `Settle as ${found.as} by ${found.by}` : "Settle";
	const landedDisabled = found?.no_commits === true;
	return (
		<div className={styles.confirm} data-al-settle="">
			<Text className={styles.confirmTitle}>
				Settle {run.layer} / {run.id}
			</Text>
			<Text className={styles.muted}>
				Check the evidence first. Settling removes the run's worktree and deletes its large scratch copies unless
				you keep scratch; the run's record and logs stay.
			</Text>
			<Stack direction="row" gap="xSmall" wrap="wrap">
				<Button hierarchy="secondary" density="compact" disabled={locked} onClick={() => void check("landed")}>
					Check if it has landed
				</Button>
				<Button hierarchy="secondary" density="compact" disabled={locked} onClick={() => void check("replaced")}>
					Find what replaced it
				</Button>
			</Stack>
			{found && (
				<output className={styles.evidenceBox}>
					<Text className={styles.confirmTitle}>
						{found.kind === "landed" ? "Has it landed?" : "What replaced it?"}
					</Text>
					{found.evidence.length > 0 && (
						<ul className={styles.items}>
							{found.evidence.map((line, index) => (
								<li key={`${index}-${line}`}>{line}</li>
							))}
						</ul>
					)}
					{found.found ? (
						<Text className={styles.muted}>
							Proposed: settle as {found.as} by {found.by}. Nothing is written until you click the button below.
						</Text>
					) : found.no_commits ? (
						<Text className={styles.muted}>{found.why}</Text>
					) : (
						<Text className={styles.muted}>Nothing to propose{found.why ? `: ${found.why}` : ""}.</Text>
					)}
				</output>
			)}
			<div className={styles.rowFields}>
				<label className={styles.field}>
					Settle as
					<select value={as} onChange={(event) => setAs(settleKind(event.target.value))}>
						{SETTLE_KINDS.map((kind) => (
							<option key={kind} value={kind} disabled={kind === "landed" && landedDisabled}>
								{kind}
							</option>
						))}
					</select>
				</label>
				<div className={styles.field}>
					<label htmlFor={`${uid}-by`}>By run, commit{as === "shipped" ? " or pull request URL" : ""}</label>
					<Input
						id={`${uid}-by`}
						maxLength={300}
						value={by}
						placeholder={as === "shipped" ? "pull request URL or commit" : "optional"}
						onChange={(event) => setBy(event.target.value)}
					/>
				</div>
			</div>
			<div className={styles.field}>
				<label htmlFor={`${uid}-who`}>Your name</label>
				<Input
					id={`${uid}-who`}
					maxLength={80}
					value={who}
					placeholder="Who settles"
					onChange={(event) => setWho(event.target.value)}
				/>
			</div>
			<label className={styles.field}>
				<input type="checkbox" checked={keepScratch} onChange={(event) => setKeepScratch(event.target.checked)} />{" "}
				Keep the run's large scratch copies (the worktree is still removed)
			</label>
			<div className={styles.field}>
				<label htmlFor={`${uid}-note`}>Note (optional)</label>
				<TextArea
					id={`${uid}-note`}
					rows={2}
					maxLength={500}
					value={note}
					onChange={(event) => setNote(event.target.value)}
				/>
			</div>
			<Stack direction="row" gap="xSmall" wrap="wrap">
				<Button
					hierarchy="primary"
					semantic="positive"
					disabled={locked || who.trim() === "" || byRequired || found === undefined || evidenceKind === undefined}
					onClick={() => void submit()}
				>
					{settleLabel}
				</Button>
				<Button hierarchy="tertiary" onClick={onDone}>
					Close
				</Button>
			</Stack>
		</div>
	);
}

/** Every Needs you run of one layer: each bulk plan, then one confirmation to give the startable ones to agents. */
export function BulkAssignPanel({
	layer,
	preview,
	start,
	busy,
	onDone,
}: {
	layer: string;
	preview: () => Promise<BulkAssignPlan>;
	start: (input: { revision: string; confirm: string; runs: string[] }) => Promise<boolean>;
	busy: boolean;
	onDone: () => void;
}) {
	const [plan, setPlan] = useState<BulkAssignPlan>();
	const [problem, setProblem] = useState("");
	const [working, setWorking] = useState(false);
	const started = useRef(false);
	const load = () => {
		setProblem("");
		preview()
			.then((next) => setPlan(next))
			.catch((error) => setProblem(errorText(error)));
	};
	// biome-ignore lint/correctness/useExhaustiveDependencies: load once per layer on open
	useEffect(() => {
		if (started.current) return;
		started.current = true;
		load();
	}, [preview]);
	const locked = working || busy;
	const go = async () => {
		if (!plan || plan.nonce === "" || plan.revision === "") return;
		setWorking(true);
		setProblem("");
		try {
			const ok = await start({ revision: plan.revision, confirm: plan.nonce, runs: plan.runs });
			if (ok) onDone();
		} finally {
			setWorking(false);
		}
	};
	if (plan === undefined) {
		return (
			<div className={styles.confirm} data-al-bulk-assign={layer}>
				<Text className={styles.confirmTitle}>Give all in {layer} to agents</Text>
				{problem !== "" ? (
					<Text className={styles.error}>{problem}</Text>
				) : (
					<Text className={styles.muted}>Loading the plans…</Text>
				)}
				<Stack direction="row" gap="xSmall" wrap="wrap">
					{problem !== "" && (
						<Button hierarchy="secondary" density="compact" onClick={load}>
							Retry
						</Button>
					)}
					<Button hierarchy="tertiary" density="compact" onClick={onDone}>
						Close
					</Button>
				</Stack>
			</div>
		);
	}
	const canStart = plan.start.enabled && plan.nonce !== "" && plan.revision !== "" && plan.startable > 0 && !locked;
	return (
		<div className={styles.confirm} data-al-bulk-assign={layer}>
			<Text className={styles.confirmTitle}>Give all in {layer} to agents</Text>
			<Text className={styles.muted}>
				{plan.plans.length} runs under Needs you · {plan.startable} startable
				{plan.start.enabled ? "" : ` · starting off${plan.start.why ? `: ${plan.start.why}` : ""}`}
			</Text>
			{problem !== "" && <Text className={styles.error}>{problem}</Text>}
			<ol className={styles.steps}>
				{plan.plans.map((item) => (
					<li key={item.run}>
						<InlineCode>{item.run}</InlineCode> · {ASSIGN_KINDS[item.kind] ?? item.kind}
						{item.summary !== "" ? ` — ${item.summary}` : ""}
						{item.skip !== "" ? ` · skipped: ${item.skip}${item.why !== "" ? ` — ${item.why}` : ""}` : ""}
					</li>
				))}
			</ol>
			<Stack direction="row" gap="xSmall" wrap="wrap">
				<Button hierarchy="primary" disabled={!canStart} onClick={() => void go()}>
					Give {plan.startable} {plan.startable === 1 ? "run" : "runs"} to agents
				</Button>
				<Button hierarchy="tertiary" onClick={onDone}>
					Close
				</Button>
			</Stack>
		</div>
	);
}

/** The plan of giving a run to an agent: what it would do, who decides what, then Start. */
function AssignPanel({
	preview,
	start,
	approve,
	busy,
	defaultWho = "",
	onDone,
}: {
	preview: () => Promise<AssignPlan>;
	start: (input: { confirm: string; note: string; override: boolean }) => Promise<boolean>;
	approve: (input: { confirm: string; item: string; who: string }) => Promise<AssignPlan>;
	busy: boolean;
	defaultWho?: string;
	onDone: () => void;
}) {
	const uid = useId();
	const [plan, setPlan] = useState<AssignPlan>();
	const [problem, setProblem] = useState("");
	const [note, setNote] = useState("");
	const [override, setOverride] = useState(false);
	const [who, setWho] = useState(defaultWho);
	const [working, setWorking] = useState(false);
	const started = useRef(false);
	useEffect(() => {
		if (started.current) return;
		started.current = true;
		preview()
			.then((next) => setPlan(next))
			.catch((error) => setProblem(errorText(error)));
	}, [preview]);

	const approveItem = async (item: string) => {
		if (!plan || plan.nonce === "" || who.trim() === "") return;
		setWorking(true);
		setProblem("");
		try {
			setPlan(await approve({ confirm: plan.nonce, item, who: who.trim() }));
		} catch (error) {
			setProblem(errorText(error));
		} finally {
			setWorking(false);
		}
	};
	const startPlan = async () => {
		if (!plan || plan.nonce === "") return;
		setWorking(true);
		setProblem("");
		try {
			const ok = await start({ confirm: plan.nonce, note, override });
			if (ok) onDone();
		} finally {
			setWorking(false);
		}
	};

	const locked = working || busy;
	if (plan === undefined) {
		return (
			<div className={styles.confirm} data-al-assign="">
				<Text className={styles.confirmTitle}>Give to an agent</Text>
				{problem !== "" ? (
					<Text className={styles.error}>{problem}</Text>
				) : (
					<Text className={styles.muted}>Loading the plan…</Text>
				)}
			</div>
		);
	}
	const integrateRefusal = plan.integrate;
	const merge = integrateRefusal?.eligible ? integrateRefusal : null;
	const refusal =
		integrateRefusal !== null && !integrateRefusal.eligible && integrateRefusal.reason !== ""
			? `${integrateRefusal.reason}: ${integrateRefusal.why}`
			: "";
	const limited = plan.blocked === "limit";
	const startable = plan.kind !== "none" && plan.kind !== "person" && (plan.blocked === "" || limited);
	const openDecisions = plan.decisions.filter((decision) => decision.approvable && !decision.approved);
	const canStart = plan.start.enabled && plan.nonce !== "" && startable && (!limited || override) && !locked;
	return (
		<div className={styles.confirm} data-al-assign="">
			<Text className={styles.confirmTitle}>Give to an agent</Text>
			<Text className={styles.muted}>{plan.stop.why || plan.status}</Text>
			<Text>
				<span className={styles.badge}>{ASSIGN_KINDS[plan.kind] ?? plan.kind}</span> <strong>{plan.summary}</strong>
			</Text>
			{plan.kind !== "person" && plan.kind !== "none" && plan.steps.length > 0 && (
				<ol className={styles.steps}>
					{plan.steps.map((line, index) => (
						<li key={`${index}-${line}`} className={/^ {3}/.test(line) ? styles.subStep : undefined}>
							{line.trim()}
						</li>
					))}
				</ol>
			)}
			{plan.blocked !== "" && !limited && plan.kind !== "person" && (
				<Text className={styles.error}>
					Cannot start ({plan.blocked}): {plan.blocked_why}
				</Text>
			)}
			{refusal !== "" && <Text className={styles.muted}>Integration: {refusal}</Text>}
			{merge && (
				<Text className={styles.muted}>
					branch <InlineCode>{merge.branch}</InlineCode> at {merge.tip.slice(0, 7)} (unchanged) → target{" "}
					<InlineCode>{merge.target}</InlineCode> at {merge.target_head.slice(0, 7)}
					{merge.conflicts !== null && (
						<> · conflicts: {merge.conflicts.length === 0 ? "none" : merge.conflicts.join(", ")}</>
					)}
					{merge.approval === "person" ? " · waits for your approval before it ships" : ""}
					{merge.ahead.length > 0 ? ` · queued behind ${merge.ahead.join(", ")}` : ""}
				</Text>
			)}
			{plan.decisions.length > 0 && (
				<div className={styles.block}>
					<Text className={styles.confirmTitle}>A person decides</Text>
					{plan.decisions.map((decision) => {
						const open = decision.approvable && !decision.approved;
						return (
							<div key={decision.id} className={styles.decisionBox}>
								<Text>
									<span className={styles.badge}>
										{decision.approved
											? `approved by ${decision.approved.by}`
											: open
												? "a person decides"
												: "a person's only"}
									</span>{" "}
									{decision.text}
								</Text>
								{open && (
									<Stack direction="row" gap="xSmall" wrap="wrap" align="center">
										<Button
											hierarchy="primary"
											density="compact"
											disabled={locked || plan.nonce === "" || who.trim() === ""}
											onClick={() => void approveItem(decision.id)}
										>
											I approve this, continue
										</Button>
									</Stack>
								)}
							</div>
						);
					})}
					{openDecisions.length > 0 && (
						<div className={styles.field}>
							<label htmlFor={`${uid}-assignwho`}>Your name (for the approval)</label>
							<Input
								id={`${uid}-assignwho`}
								maxLength={80}
								value={who}
								placeholder="Who approves this item"
								onChange={(event) => setWho(event.target.value)}
							/>
						</div>
					)}
				</div>
			)}
			{plan.blockers.length > 0 && (
				<ul className={styles.items}>
					{plan.blockers.map((blocker, index) => (
						<li key={`${index}-${blocker.description.slice(0, 40)}`}>
							{blocker.description}
							{blocker.resolution !== "" && <span className={styles.muted}> — {blocker.resolution}</span>}
						</li>
					))}
				</ul>
			)}
			{plan.attempts.length > 0 && (
				<Text className={styles.muted}>
					Earlier attempts:{" "}
					{plan.attempts
						.map(
							(attempt) =>
								`${attempt.at} by ${attempt.by || "?"}${attempt.who ? ` (${attempt.who})` : ""} · ${attempt.kind || "?"}${attempt.run ? ` ${attempt.run}` : ""} · ${attempt.outcome || "?"}${attempt.why ? `: ${attempt.why}` : ""}`,
						)
						.join(" | ")}
				</Text>
			)}
			<Text className={styles.muted}>
				Given to an agent {plan.clicks} time{plan.clicks === 1 ? "" : "s"}
				{limited ? `: ${plan.blocked_why || "the limit is reached"}` : ""}
			</Text>
			{startable && (
				<div className={styles.field}>
					<label htmlFor={`${uid}-assignnote`}>A sentence for the agent (optional)</label>
					<Input
						id={`${uid}-assignnote`}
						maxLength={500}
						value={note}
						onChange={(event) => setNote(event.target.value)}
					/>
				</div>
			)}
			{limited && (
				<label className={styles.checkLine}>
					<input type="checkbox" checked={override} onChange={(event) => setOverride(event.target.checked)} /> give
					it once more (override)
				</label>
			)}
			{problem !== "" && <Text className={styles.error}>{problem}</Text>}
			<Stack direction="row" gap="xSmall" wrap="wrap" align="center">
				{startable && (
					<Button hierarchy="primary" disabled={!canStart} onClick={() => void startPlan()}>
						Start
					</Button>
				)}
				{!plan.start.enabled && plan.start.why !== "" && <Text className={styles.muted}>{plan.start.why}</Text>}
				{!startable && plan.kind === "person" && openDecisions.length === 0 && (
					<Text className={styles.muted}>A person does this, or settles the run below.</Text>
				)}
				<Button hierarchy="tertiary" onClick={onDone}>
					Close
				</Button>
			</Stack>
		</div>
	);
}

/** Resolving a handed-over run with an agent: what it would do, then Start. */
function IntegratePanel({
	preview,
	start,
	busy,
	onDone,
}: {
	preview: () => Promise<IntegratePlan>;
	start: (input: { confirm: string; modelSet: string }) => Promise<boolean>;
	busy: boolean;
	onDone: () => void;
}) {
	const uid = useId();
	const [plan, setPlan] = useState<IntegratePlan>();
	const [problem, setProblem] = useState("");
	const [modelSet, setModelSet] = useState("");
	const [working, setWorking] = useState(false);
	const started = useRef(false);
	useEffect(() => {
		if (started.current) return;
		started.current = true;
		preview()
			.then((next) => setPlan(next))
			.catch((error) => setProblem(errorText(error)));
	}, [preview]);

	const go = async () => {
		if (!plan || plan.nonce === "") return;
		setWorking(true);
		setProblem("");
		try {
			const ok = await start({ confirm: plan.nonce, modelSet });
			if (ok) onDone();
		} finally {
			setWorking(false);
		}
	};

	const locked = working || busy;
	if (plan === undefined) {
		return (
			<div className={styles.confirm} data-al-integrate="">
				<Text className={styles.confirmTitle}>Resolve with an agent</Text>
				{problem !== "" ? (
					<Text className={styles.error}>{problem}</Text>
				) : (
					<Text className={styles.muted}>Loading the preview…</Text>
				)}
			</div>
		);
	}
	if (!plan.eligible) {
		return (
			<div className={styles.confirm} data-al-integrate="">
				<Text className={styles.confirmTitle}>Resolve with an agent</Text>
				<Text className={styles.error}>
					Cannot be integrated ({plan.reason}): {plan.why}
				</Text>
				<Text className={styles.muted}>A person merges it, or settles it below.</Text>
				<Button hierarchy="tertiary" onClick={onDone}>
					Close
				</Button>
			</div>
		);
	}
	return (
		<div className={styles.confirm} data-al-integrate="">
			<Text className={styles.confirmTitle}>Resolve with an agent</Text>
			<Text className={styles.muted}>
				branch <InlineCode>{plan.branch}</InlineCode> at {plan.tip.slice(0, 7)} (unchanged) → target{" "}
				<InlineCode>{plan.target}</InlineCode> at {plan.target_head.slice(0, 7)}
			</Text>
			<Text className={styles.muted}>
				Conflicted files:{" "}
				{plan.conflicts === null
					? "known once it starts"
					: plan.conflicts.length === 0
						? "none — the branch applies cleanly"
						: plan.conflicts.join(", ")}
			</Text>
			{plan.steps.length > 0 && <Text className={styles.muted}>Steps: {plan.steps.join(" → ")}</Text>}
			{plan.approval === "person" && (
				<Text className={styles.muted}>It waits for your approval before it ships.</Text>
			)}
			{plan.ahead.length > 0 && <Text className={styles.muted}>Queued behind {plan.ahead.join(", ")}.</Text>}
			<div className={styles.field}>
				<label htmlFor={`${uid}-tier`}>Model tier</label>
				<select id={`${uid}-tier`} value={modelSet} onChange={(event) => setModelSet(event.target.value)}>
					<option value="">the layer's tiers (heavy for the resolve step)</option>
					{plan.tiers.map((name) => (
						<option key={name} value={name}>
							every agent step on {name}
						</option>
					))}
				</select>
			</div>
			<Stack direction="row" gap="xSmall" wrap="wrap">
				<Button
					hierarchy="primary"
					disabled={locked || !plan.start.enabled || plan.nonce === ""}
					onClick={() => void go()}
				>
					Start the integration
				</Button>
				<Button hierarchy="tertiary" onClick={onDone}>
					Close
				</Button>
				{!plan.start.enabled && plan.start.why !== "" && <Text className={styles.muted}>{plan.start.why}</Text>}
			</Stack>
		</div>
	);
}

/** A waiting integration: who approves, then it ships. */
function ApproveIntegratePanel({
	run,
	approve,
	busy,
	defaultWho = "",
	onDone,
}: {
	run: Run;
	approve: (who: string) => Promise<boolean>;
	busy: boolean;
	defaultWho?: string;
	onDone: () => void;
}) {
	const uid = useId();
	const [who, setWho] = useState(defaultWho);
	const [working, setWorking] = useState(false);
	const locked = working || busy;
	const go = async () => {
		if (who.trim() === "") return;
		setWorking(true);
		try {
			const ok = await approve(who.trim());
			if (ok) onDone();
		} finally {
			setWorking(false);
		}
	};
	return (
		<div className={styles.confirm} data-al-integrate-approve="">
			<Text className={styles.confirmTitle}>Approve and ship</Text>
			<Text className={styles.muted}>
				The conflicts are resolved, the checks and the review passed; run {run.integrates} lands when you approve.
			</Text>
			<div className={styles.field}>
				<label htmlFor={`${uid}-approve`}>Your name</label>
				<Input
					id={`${uid}-approve`}
					maxLength={80}
					value={who}
					placeholder="Who approves"
					onChange={(event) => setWho(event.target.value)}
				/>
			</div>
			<Stack direction="row" gap="xSmall" wrap="wrap">
				<Button hierarchy="primary" disabled={locked || who.trim() === ""} onClick={() => void go()}>
					Approve and ship
				</Button>
				<Button hierarchy="tertiary" onClick={onDone}>
					Close
				</Button>
			</Stack>
		</div>
	);
}

/** One run's detail: steps, outcome, review and a proof-plan stop that waits for an approver. */
export function RunDetailDialog({
	layer,
	runId,
	load,
	approveStop,
	onClose,
}: {
	layer: string;
	runId: string;
	load: () => Promise<Detail | undefined>;
	approveStop?: () => Promise<string | undefined>;
	onClose: () => void;
}) {
	const [detail, setDetail] = useState<Detail>();
	const [message, setMessage] = useState("");
	const [loading, setLoading] = useState(true);
	const [working, setWorking] = useState(false);
	const started = useRef(false);
	useEffect(() => {
		if (started.current) return;
		started.current = true;
		void load()
			.then((next) => setDetail(next))
			.finally(() => setLoading(false));
	}, [load]);

	const closeRef = useRef(onClose);
	closeRef.current = onClose;
	useEffect(() => {
		const onKey = (event: KeyboardEvent) => {
			if (event.key !== "Escape") return;
			event.preventDefault();
			closeRef.current();
		};
		window.addEventListener("keydown", onKey);
		return () => window.removeEventListener("keydown", onKey);
	}, []);

	const approve = async () => {
		if (!approveStop) return;
		setWorking(true);
		try {
			const line = await approveStop();
			if (line !== undefined) setMessage(`Approved: ${line}`);
			const next = await load();
			if (next) setDetail(next);
		} finally {
			setWorking(false);
		}
	};

	const stop = detail?.proof_stop;
	const canApprove =
		approveStop !== undefined &&
		stop !== null &&
		stop !== undefined &&
		stop.party === "approver" &&
		stop.approvals.length > 0 &&
		detail?.summary.status === "failed";

	return (
		<div className={styles.overlay}>
			<div className={styles.dialog} role="dialog" aria-modal="true" aria-label={`Run ${layer} / ${runId}`}>
				<div className={styles.bar}>
					<Heading level={3} size={5}>
						{layer} / {runId}
					</Heading>
					<span className={styles.spacer} />
					<Button hierarchy="tertiary" density="compact" onClick={onClose}>
						Close
					</Button>
				</div>
				{message !== "" && <output className={styles.message}>{message}</output>}
				{loading && detail === undefined && <Text className={styles.muted}>Loading…</Text>}
				{detail && (
					<>
						<RunHeader run={detail.summary} />
						{detail.summary.title !== "" && (
							<Heading level={4} size={6}>
								{detail.summary.title}
							</Heading>
						)}
						{detail.summary.reason !== "" && <Text>{detail.summary.reason}</Text>}
						{detail.summary.next !== "" && <Text className={styles.muted}>{detail.summary.next}</Text>}
						{(detail.summary.current_step !== "" || detail.summary.current_action !== "") && (
							<Text className={styles.muted}>
								active: {detail.summary.current_step}
								{detail.summary.current_step !== "" && detail.summary.current_action !== "" ? " · " : ""}
								{detail.summary.current_action}
							</Text>
						)}
						<Text className={styles.muted}>
							{detail.summary.failed_step !== "" && (
								<>
									failed at <InlineCode>{detail.summary.failed_step}</InlineCode>{" "}
								</>
							)}
							{detail.summary.branch !== "" && (
								<>
									· branch <InlineCode>{detail.summary.branch}</InlineCode>{" "}
								</>
							)}
							{detail.summary.commit !== "" && (
								<>
									· commit <InlineCode>{detail.summary.commit.slice(0, 12)}</InlineCode>
								</>
							)}
						</Text>
						{detail.summary.error !== "" && <Text className={styles.prewrap}>{detail.summary.error}</Text>}
						{safeUrl(detail.summary.pr_url) && (
							<Text>
								<a href={safeUrl(detail.summary.pr_url)} target="_blank" rel="noopener noreferrer">
									{detail.summary.pr_number !== null
										? `Pull request #${detail.summary.pr_number}`
										: "Open pull request"}
								</a>
							</Text>
						)}
						{detail.summary.replaces !== "" && (
							<Text className={styles.muted}>replaces {detail.summary.replaces}</Text>
						)}
						{detail.summary.replaced_by !== "" && (
							<Text className={styles.muted}>replaced by {detail.summary.replaced_by}</Text>
						)}
						{detail.summary.integrates !== "" && (
							<Text className={styles.muted}>integrates {detail.summary.integrates}</Text>
						)}

						{detail.steps.length > 0 && (
							<div className={styles.block}>
								<Heading level={4} size={6}>
									Steps
								</Heading>
								<ul className={styles.items}>
									{detail.steps.map((step) => (
										<li key={step.name}>
											<InlineCode>{step.status || "?"}</InlineCode> <strong>{step.name}</strong>
											{step.kind !== "" && <span className={styles.muted}> ({step.kind})</span>}
											{step.detail !== "" && <Text className={styles.muted}>{step.detail}</Text>}
										</li>
									))}
								</ul>
							</div>
						)}

						{detail.agents.length > 0 && (
							<div className={styles.block} data-al-agents="">
								<Heading level={4} size={6}>
									Agents
								</Heading>
								<ul className={styles.items}>
									{detail.agents.map((agent) => (
										<li key={agent.dir}>
											<InlineCode>{agent.status || "?"}</InlineCode> <strong>{agent.dir}</strong>
											{agent.step !== "" && (
												<span className={styles.muted}>
													{" "}
													· {agent.step}
													{agent.role !== "" ? ` (${agent.role})` : ""}
												</span>
											)}
											{agent.action !== "" && <Text className={styles.muted}>{agent.action}</Text>}
											{(agent.turns > 0 || agent.tokens_in > 0 || agent.tokens_out > 0) && (
												<Text className={styles.muted}>
													{agent.turns > 0 ? `${agent.turns} turns` : ""}
													{agent.turns > 0 && (agent.tokens_in > 0 || agent.tokens_out > 0) ? " · " : ""}
													{agent.tokens_in > 0 || agent.tokens_out > 0
														? `${agent.tokens_in} in / ${agent.tokens_out} out`
														: ""}
												</Text>
											)}
										</li>
									))}
								</ul>
							</div>
						)}

						<div className={styles.block}>
							<Heading level={4} size={6}>
								Outcome
							</Heading>
							<Text className={styles.muted}>
								ship: {detail.outcome.ship || "—"}
								{detail.outcome.shipped !== null && ` · shipped: ${detail.outcome.shipped ? "yes" : "no"}`}
								{detail.outcome.target !== "" && ` · target: ${detail.outcome.target}`}
								{detail.outcome.stopped_at !== "" && ` · stopped at: ${detail.outcome.stopped_at}`}
								{detail.outcome.blockers > 0 && ` · blockers: ${detail.outcome.blockers}`}
							</Text>
							{safeUrl(detail.outcome.url) && (
								<Text>
									<a href={safeUrl(detail.outcome.url)} target="_blank" rel="noopener noreferrer">
										Open outcome
									</a>
								</Text>
							)}
							{detail.outcome.handover.length > 0 && (
								<Text className={styles.muted}>handover: {detail.outcome.handover.join(" · ")}</Text>
							)}
							{detail.outcome.size_stop !== null && (
								<Text className={styles.muted}>{detail.outcome.size_stop}</Text>
							)}
						</div>

						{(detail.review.mode !== "" ||
							detail.review.summary !== "" ||
							detail.review.round_details.length > 0) && (
							<div className={styles.block} data-al-review="">
								<Heading level={4} size={6}>
									Review
								</Heading>
								<Text className={styles.muted}>
									mode: {detail.review.mode || "—"}
									{detail.review.success !== null && ` · success: ${detail.review.success ? "yes" : "no"}`}
									{detail.review.rounds > 0 && ` · rounds: ${detail.review.rounds}`}
								</Text>
								{detail.review.summary !== "" && (
									<Text className={styles.prewrap}>{detail.review.summary}</Text>
								)}
								{detail.review.round_details.map((round) => {
									const findings = round.reviewers.reduce((sum, reviewer) => sum + reviewer.issues.length, 0);
									return (
										<details
											key={round.round}
											className={styles.field}
											open={round.round === detail.review.rounds}
										>
											<summary>
												Round {round.round}:{" "}
												{round.success === null ? "unknown" : round.success ? "approved" : "not approved"} ·{" "}
												{findings} {findings === 1 ? "finding" : "findings"}
											</summary>
											{round.reviewers.map((reviewer) => (
												<div key={reviewer.dir}>
													<Text className={styles.prewrap}>
														<InlineCode>{reviewer.dir}</InlineCode> {reviewer.summary}
													</Text>
													{reviewer.issues.length > 0 && (
														<ul className={styles.items}>
															{reviewer.issues.map((issue, index) => (
																<li key={`${index}-${issue.description}`}>
																	<span className={styles.badge}>{issue.severity || "issue"}</span>{" "}
																	{issue.description}
																	{issue.resolution !== "" && (
																		<Text className={styles.muted}>→ {issue.resolution}</Text>
																	)}
																</li>
															))}
														</ul>
													)}
												</div>
											))}
										</details>
									);
								})}
							</div>
						)}

						{stop !== null && stop !== undefined && (
							<div className={styles.block}>
								<Heading level={4} size={6}>
									Proof plan stop{stop.at !== "" ? ` · ${stop.at}` : ""}
								</Heading>
								<Text className={styles.muted}>who can clear it: {stop.party || "—"}</Text>
								{stop.reason !== "" && <Text className={styles.prewrap}>{stop.reason}</Text>}
								{stop.question !== "" && <Text className={styles.prewrap}>Question: {stop.question}</Text>}
								{stop.approvals.length > 0 && (
									<Text className={styles.muted}>approvals: {stop.approvals.join(", ")}</Text>
								)}
								{canApprove && (
									<Stack direction="row" gap="xSmall" wrap="wrap">
										<Button
											hierarchy="primary"
											semantic="positive"
											disabled={working}
											onClick={() => void approve()}
										>
											Approve {stop.approvals.join(", ")}
										</Button>
									</Stack>
								)}
							</div>
						)}
					</>
				)}
			</div>
		</div>
	);
}

/** Start a workflow the operator has allowed for this dashboard. */
function LaunchPanel({
	layers,
	pending,
	onStart,
}: {
	layers: readonly Layer[];
	pending: boolean;
	onStart: (input: {
		layer: string;
		workflow: string;
		prompt: string;
		key: string;
		klass?: Klass;
	}) => Promise<unknown>;
}) {
	const uid = useId();
	const first = layers[0];
	const [layerKey, setLayerKey] = useState(first?.key ?? "");
	const chosen = layers.find((layer) => layer.key === layerKey) ?? first;
	const [workflow, setWorkflow] = useState(chosen?.launch_allowed[0] ?? "");
	const [klass, setKlass] = useState("");
	const [prompt, setPrompt] = useState("");
	const [key, setKey] = useState(newKey);
	if (!chosen) return null;
	const workflows = chosen.launch_allowed;
	const currentWorkflow = workflows.includes(workflow) ? workflow : (workflows[0] ?? "");
	const start = async () => {
		if (currentWorkflow === "" || prompt.trim() === "") return;
		const result = await onStart({
			layer: chosen.key,
			workflow: currentWorkflow,
			prompt,
			key,
			...(klass === "" ? {} : { klass: klass as Klass }),
		});
		if (result !== undefined) {
			setPrompt("");
			setKey(newKey());
		}
	};
	return (
		<Card className={styles.launch} data-al-launch="">
			<Heading level={3} size={5}>
				Start work
			</Heading>
			<Stack direction="row" gap="small" wrap="wrap">
				<label className={styles.field}>
					Layer
					<select
						value={chosen.key}
						onChange={(event) => {
							const next = layers.find((layer) => layer.key === event.target.value);
							if (!next) return;
							setLayerKey(next.key);
							setWorkflow(next.launch_allowed[0] ?? "");
						}}
					>
						{layers.map((layer) => (
							<option key={layer.key} value={layer.key}>
								{layer.key}
							</option>
						))}
					</select>
				</label>
				<label className={styles.field}>
					Workflow
					<select value={currentWorkflow} onChange={(event) => setWorkflow(event.target.value)}>
						{workflows.map((name) => (
							<option key={name} value={name}>
								{name}
							</option>
						))}
					</select>
				</label>
				<label className={styles.field}>
					Class
					<select value={klass} onChange={(event) => setKlass(event.target.value)}>
						<option value="">default</option>
						{CLASSES.map((item) => (
							<option key={item} value={item}>
								{item}
							</option>
						))}
					</select>
				</label>
			</Stack>
			<div className={styles.field}>
				<label htmlFor={`${uid}-prompt`}>Request</label>
				<TextArea
					id={`${uid}-prompt`}
					rows={3}
					maxLength={60_000}
					value={prompt}
					placeholder="What should the workflow work on?"
					onChange={(event) => setPrompt(event.target.value)}
				/>
			</div>
			<Stack direction="row" gap="xSmall" align="center" wrap="wrap">
				<Button
					hierarchy="primary"
					pending={pending}
					disabled={pending || currentWorkflow === "" || prompt.trim() === ""}
					onClick={() => void start()}
				>
					Start
				</Button>
				<Text className={styles.muted}>
					Starts {chosen.key} / {currentWorkflow}. The dashboard may still ask for confirmation.
				</Text>
			</Stack>
		</Card>
	);
}

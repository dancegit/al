// The dashboard's JSON, projected to the compact shapes the plugin answers with. The dashboard's snapshots and run
// details are large and may carry fields of a newer dashboard: every projection keeps only the fields the contract's
// answer schemas declare (a closed object refuses unknown fields) and turns absent values into empty text or null.

import type { Static } from "@earendil-works/pi-roam/v1";
import type {
	AnswerOut,
	ApprovalShip,
	ApproveOut,
	AssignAutoOut,
	AssignBulkPreviewOut,
	AssignBulkStartOut,
	AssignPreviewOut,
	AssignStartOut,
	IntegratePreviewOut,
	IntegrateStartOut,
	LayerSummary,
	LayersOut,
	RunAgent,
	RunApproval,
	RunDetail,
	RunOutcome,
	RunProofStop,
	RunReview,
	RunStep,
	RunSummary,
	RunsOut,
	SettleEvidenceOut,
	SettleOut,
	StandinAskOut,
	StandinControlOut,
	StartOut,
	UndoSettleOut,
} from "./contract.ts";

/** A JSON object as the dashboard answers it. */
export type Raw = Record<string, unknown>;

/** `value` as an object (an absent, null or array value reads as `{}`). */
export function rawObject(value: unknown): Raw {
	return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Raw) : {};
}

/** `value` as an array (anything else reads as `[]`). */
export function rawArray(value: unknown): unknown[] {
	return Array.isArray(value) ? value : [];
}

/** `value` as text (`fallback` when absent or not a string). */
export function text(value: unknown, fallback = ""): string {
	return typeof value === "string" ? value : fallback;
}

/** `value` as a finite number, else null. */
export function numberOrNull(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** `value` as a whole number (`fallback` when absent or not finite). */
export function intOf(value: unknown, fallback = 0): number {
	return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : fallback;
}

/** `value` as a boolean, else null. */
export function boolOrNull(value: unknown): boolean | null {
	return typeof value === "boolean" ? value : null;
}

/** A list of strings from a raw array; other entries are dropped. */
function strings(value: unknown): string[] {
	return rawArray(value).filter((entry): entry is string => typeof entry === "string");
}

/** One layer of the snapshot. */
type LaunchList = readonly { layer: string; workflow: string }[];
export function projectLayer(raw: Raw, launch: LaunchList = [], restart: LaunchList = []): Static<typeof LayerSummary> {
	const start = rawObject(raw.start);
	const standin = rawObject(raw.standin);
	const assign = rawObject(raw.assign_auto);
	return {
		key: text(raw.key),
		name: text(raw.name),
		dir: text(raw.dir),
		description: text(raw.description),
		adws: strings(raw.adws),
		launch_allowed: launch.filter((l) => l.layer === raw.key).map((l) => l.workflow),
		restart_allowed: restart.filter((l) => l.layer === raw.key).map((l) => l.workflow),
		revision: "",
		standin_available: standin.available === true,
		standin_writable: standin.writable === true,
		standin_mode: text(standin.mode),
		standin_paused: standin.paused === true,
		standin_why: text(standin.why),
		standin_loop: text(standin.loop),
		assign_available: assign.available === true,
		assign_auto: assign.on === true,
		assign_writable: assign.writable === true,
		assign_loop: text(assign.loop),
		assign_why: text(assign.why),
		runs: intOf(raw.runs),
		running: intOf(raw.running),
		needs_you: intOf(raw.needs_you),
		waiting_approval: intOf(raw.waiting_approval),
		can_start: start.enabled === true,
		start_why: text(start.why),
	};
}

/** Every layer of a snapshot. */
export function projectLayers(
	snapshot: Raw,
	launch: LaunchList = [],
	restart: LaunchList = [],
): Static<typeof LayersOut> {
	return { layers: rawArray(snapshot.layers).map((entry) => projectLayer(rawObject(entry), launch, restart)) };
}

/** A ship approval's view. */
function projectShip(raw: Raw): Static<typeof ApprovalShip> {
	return {
		way: text(raw.way),
		label: text(raw.label),
		target: text(raw.target),
		commit: text(raw.commit),
		diff_lines: intOf(raw.diff_lines),
		files_total: intOf(raw.files_total),
		files: strings(raw.files),
		reasons: strings(raw.reasons),
		checks: rawArray(raw.checks).map((entry) => {
			const check = rawObject(entry);
			return { name: text(check.name), phase: text(check.phase), state: text(check.state) };
		}),
		pr_url: text(raw.pr_url),
	};
}

/** A run's waiting approval, or null when it waits for none. */
export function projectApproval(value: unknown): Static<typeof RunApproval> | null {
	if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
	const raw = value as Raw;
	const shipValue = raw.ship;
	const ship =
		typeof shipValue === "object" && shipValue !== null && !Array.isArray(shipValue)
			? projectShip(shipValue as Raw)
			: null;
	return {
		kind: text(raw.kind),
		items: rawArray(raw.items).map((entry) => {
			const item = rawObject(entry);
			return { id: text(item.id), kind: text(item.kind), text: text(item.text), paths: strings(item.paths) };
		}),
		from_step: text(raw.from_step),
		after: text(raw.after),

		ship,
	};
}

/** A run of a snapshot as the compact summary. */
export function projectSummary(raw: Raw): Static<typeof RunSummary> {
	const current = rawObject(raw.current);
	const pr = rawObject(raw.pr);
	const waiting = rawObject(raw.waiting_step);
	const assign = rawObject(raw.assign);
	const integrate = rawObject(raw.integrate);
	const hasSettlement =
		typeof raw.settlement === "object" && raw.settlement !== null && !Array.isArray(raw.settlement);
	return {
		layer: text(raw.layer),
		id: text(raw.id),
		workflow: text(raw.adw),
		status: text(raw.status, "unknown"),
		bucket: text(raw.bucket),
		title: text(raw.title),
		class: text(raw.klass),
		reason: text(raw.reason),
		next: text(raw.next),
		started: numberOrNull(raw.started),
		ended: numberOrNull(raw.ended),
		duration: numberOrNull(raw.duration),
		cost: numberOrNull(raw.cost),
		branch: text(raw.branch),
		target_branch: text(raw.target_branch),
		commit: text(raw.commit),
		replaces: text(raw.replaces),
		replaced_by: text(raw.replaced_by),
		superseded_by: text(raw.superseded_by),
		integrates: text(raw.integrates),
		assignable: assign.script === true,
		batch: text(rawObject(raw.acts_on).kind) === "batch",
		integrate_offered: integrate.offered === true,
		integrate_why: text(integrate.why),
		current_step: text(current.step),
		current_action: text(current.action),
		waiting_step: text(waiting.name),
		error: text(raw.error),
		failed_step: text(raw.failed_step),
		pr_number: numberOrNull(pr.number),
		pr_url: text(pr.url),
		settlement: hasSettlement ? text(rawObject(raw.settlement).as) : null,
		settlement_via: hasSettlement ? text(rawObject(raw.settlement).via) : "",
		settlement_revision: "",
		approval: projectApproval(raw.approval),
		suggestion: projectSuggestion(rawObject(raw.suggestion)),
	};
}

/** The snapshot's runs, filtered by layer and bucket and limited to `limit` (newest first, as the snapshot sorts). */
export function projectRuns(
	snapshot: Raw,
	filter: { readonly layer?: string; readonly bucket?: string; readonly limit?: number },
): Static<typeof RunsOut> {
	let rows = rawArray(snapshot.runs).map((entry) => rawObject(entry));
	if (filter.layer !== undefined) rows = rows.filter((row) => text(row.layer) === filter.layer);
	if (filter.bucket !== undefined) rows = rows.filter((row) => text(row.bucket) === filter.bucket);
	const limit = filter.limit ?? 50;
	return { runs: rows.slice(0, limit).map(projectSummary) };
}

/** A run's steps from its summary's step list and `steps_detail`; the active step falls back to its current action. */
function projectSteps(summary: Raw, stepsDetailValue: unknown): Static<typeof RunStep>[] {
	const details = rawObject(stepsDetailValue);
	const current = rawObject(summary.current);
	const currentStep = text(current.step);
	const currentAction = text(current.action);
	return rawArray(summary.steps).map((entry) => {
		const step = rawObject(entry);
		const name = text(step.name);
		const detail = rawObject(details[name]);
		return {
			name,
			kind: text(step.kind),
			status: text(detail.status, text(step.status)),
			detail: text(detail.detail) || (name === currentStep ? currentAction : ""),
			started: numberOrNull(detail.started) ?? numberOrNull(step.started),
			ended: numberOrNull(detail.ended) ?? numberOrNull(step.ended),
		};
	});
}

/** The agents of a run (main step agents, reviewers, patch/implement attempts), newest reads first as given. */
function projectAgents(detail: Raw): Static<typeof RunAgent>[] {
	return rawArray(detail.agents).map((entry) => {
		const agent = rawObject(entry);
		const tokens = rawObject(agent.tokens);
		return {
			dir: text(agent.dir),
			step: text(agent.step),
			role: text(agent.role),
			status: text(agent.status),
			action: text(agent.action),
			started: numberOrNull(agent.start),
			ended: numberOrNull(agent.end),
			turns: intOf(agent.turns),
			tokens_in: intOf(tokens.in),
			tokens_out: intOf(tokens.out),
			cost: numberOrNull(agent.cost),
			model: text(agent.model),
		};
	});
}

/** A run's outcome block. */
function projectOutcome(summary: Raw): Static<typeof RunOutcome> {
	const raw = rawObject(summary.outcome);
	const hasSizeStop = typeof raw.size_stop === "object" && raw.size_stop !== null && !Array.isArray(raw.size_stop);
	return {
		ship: text(raw.ship),
		shipped: boolOrNull(raw.shipped),
		target: text(raw.target),
		url: text(raw.url),
		review: boolOrNull(raw.review),
		rounds: intOf(raw.rounds),
		stopped_at: text(raw.stopped_at),
		handover: strings(raw.handover),
		blockers: intOf(raw.blockers),
		size_stop: hasSizeStop ? text(rawObject(raw.size_stop).text) : null,
	};
}

/** A run's review block (`detail.review`), including each round's reviewer findings. */
function projectReview(detail: Raw): Static<typeof RunReview> {
	const raw = rawObject(detail.review);
	const rounds = rawArray(raw.rounds);
	return {
		mode: text(raw.mode),
		success: boolOrNull(raw.success),
		summary: text(raw.summary),
		rounds: Array.isArray(raw.rounds) ? raw.rounds.length : intOf(raw.rounds),
		round_details: rounds.map((entry, index) => {
			const round = rawObject(entry);
			return {
				round: intOf(round.round, index + 1),
				success: boolOrNull(round.success),
				reviewers: rawArray(round.reviewers).map((reviewerEntry) => {
					const reviewer = rawObject(reviewerEntry);
					return {
						dir: text(reviewer.dir),
						success: boolOrNull(reviewer.success),
						summary: text(reviewer.summary),
						issues: rawArray(reviewer.issues).map((issueEntry) => {
							const issue = rawObject(issueEntry);
							return {
								severity: text(issue.severity),
								description: text(issue.description),
								resolution: text(issue.resolution),
							};
						}),
					};
				}),
			};
		}),
	};
}

/** The stopped block of a run's proof plan, or null when the plan did not stop. */
function projectProofStop(detail: Raw): Static<typeof RunProofStop> | null {
	const stopped = rawObject(rawObject(detail.proof_plan).stopped);
	if (Object.keys(stopped).length === 0) return null;
	return {
		at: text(stopped.at),
		outcome: text(stopped.outcome),
		party: text(stopped.party),
		reason: text(stopped.reason),
		question: text(stopped.question),
		approvals: strings(stopped.approvals),
	};
}

/** `GET /api/run` as the `run` method answers. */
export function projectRunDetail(detail: Raw): Static<typeof RunDetail> {
	const summaryRaw = rawObject(detail.summary);
	return {
		summary: projectSummary(summaryRaw),
		steps: projectSteps(summaryRaw, detail.steps_detail),
		agents: projectAgents(detail),
		outcome: projectOutcome(summaryRaw),
		review: projectReview(detail),
		proof_stop: projectProofStop(detail),
	};
}

/** `POST /api/start` as the `start` method answers. */
export function projectStart(raw: Raw): Static<typeof StartOut> {
	return {
		status: text(raw.status),
		run_id: text(raw.run_id),
		url: text(raw.url),
		existing: raw.existing === true,
		message: text(raw.message),
		queued: text(raw.queued),
	};
}

/** `POST /api/decision` as the `answer` method answers. */
export function projectAnswer(raw: Raw): Static<typeof AnswerOut> {
	return { status: text(raw.status), message: text(raw.message) };
}

/** `POST /api/approve-resume` and `POST /api/approve-ship` as the approval methods answer. */
export function projectApprove(raw: Raw): Static<typeof ApproveOut> {
	return {
		status: text(raw.status),
		message: text(raw.message),
		run_id: text(raw.run_id),
		url: text(raw.url),
	};
}

/** `GET /api/settle/evidence` as the `evidence` method answers. */
export function projectSettleEvidence(raw: Raw): Static<typeof SettleEvidenceOut> {
	return {
		layer: text(raw.layer),
		run: text(raw.run),
		kind: text(raw.kind),
		found: raw.found === true,
		as: text(raw.as),
		by: text(raw.by),
		note: text(raw.note),
		evidence: strings(raw.evidence),
		why: text(raw.why),
		no_commits: raw.no_commits === true,
		offer: strings(raw.offer),
	};
}

/** `POST /api/settle {undo: true}` as the `undoSettle` method answers. */
export function projectUndoSettle(raw: Raw): Static<typeof UndoSettleOut> {
	return { status: text(raw.status) };
}

/** `POST /api/standin` as the `askStandin` method answers. */
export function projectStandinAsk(raw: Raw): Static<typeof StandinAskOut> {
	return { queued: intOf(raw.queued) };
}

/** `POST /api/decider` as the `standinMode` and `standinPause` methods answer. */
export function projectStandinControl(raw: Raw): Static<typeof StandinControlOut> {
	const standin = rawObject(raw.standin);
	return {
		ok: raw.ok === true,
		available: standin.available === true,
		writable: standin.writable === true,
		mode: text(standin.mode),
		paused: standin.paused === true,
		why: text(standin.why),
	};
}

/** `POST /api/assign {action: "auto"}` as the `assignAuto` method answers. */
export function projectAssignAuto(raw: Raw): Static<typeof AssignAutoOut> {
	const assign = rawObject(raw.assign_auto);
	return {
		ok: raw.ok === true,
		available: assign.available === true,
		on: assign.on === true,
		writable: assign.writable === true,
		loop: text(assign.loop),
		why: text(assign.why),
	};
}

/** `POST /api/settle` as the `settle` method answers. */
export function projectSettle(raw: Raw): Static<typeof SettleOut> {
	const record = rawObject(raw.record);
	return {
		status: text(raw.status),
		as: text(record.as),
		by: text(record.by),
		note: text(record.note),
		who: text(record.who),
		at: text(record.at),
		worktree: text(raw.worktree),
	};
}

/** The integration block of an assign plan, or null. */
function projectAssignIntegrate(raw: Raw): Static<typeof AssignPreviewOut>["integrate"] {
	if (Object.keys(raw).length === 0) return null;
	return {
		eligible: raw.eligible === true,
		reason: text(raw.reason),
		why: text(raw.why),
		branch: text(raw.branch),
		tip: text(raw.tip),
		target: text(raw.target),
		target_head: text(raw.target_head),
		clean: boolOrNull(raw.clean),
		conflicts: Array.isArray(raw.conflicts) ? strings(raw.conflicts) : null,
		generated: strings(raw.generated),
		approval: text(raw.approval),
		ahead: strings(raw.ahead),
		steps: strings(raw.steps),
	};
}

/** `GET /api/assign/preview` and the plan `POST /api/assign {action: "approve"}` answers. */
export function projectAssignPreview(raw: Raw): Static<typeof AssignPreviewOut> {
	const stop = rawObject(raw.stop);
	const start = rawObject(raw.start);
	const integrateValue = raw.integrate;
	const integrate =
		typeof integrateValue === "object" && integrateValue !== null && !Array.isArray(integrateValue)
			? projectAssignIntegrate(integrateValue as Raw)
			: null;
	return {
		run: text(raw.run),
		asked: text(raw.asked),
		title: text(raw.title),
		status: text(raw.status),
		stop: {
			status: text(stop.status),
			step: text(stop.step),
			kind: text(stop.kind),
			key: text(stop.key),
			why: text(stop.why),
		},
		kind: text(raw.kind),
		summary: text(raw.summary),
		steps: strings(raw.steps),
		moved: raw.moved === true,
		decisions: rawArray(raw.decisions).map((entry) => {
			const item = rawObject(entry);
			const approvedValue = item.approved;
			const approved =
				typeof approvedValue === "object" && approvedValue !== null && !Array.isArray(approvedValue)
					? (approvedValue as Raw)
					: null;
			return {
				id: text(item.id),
				kind: text(item.kind),
				text: text(item.text),
				path: text(item.path),
				approvable: item.approvable === true,
				approved: approved && text(approved.by) ? { by: text(approved.by), at: text(approved.at) } : null,
			};
		}),
		blockers: rawArray(raw.blockers).map((entry) => {
			const item = rawObject(entry);
			return { description: text(item.description), resolution: text(item.resolution) };
		}),
		found: strings(raw.found),
		commands: strings(raw.commands),
		integrate,
		source: text(raw.source),
		from_step: text(raw.from_step),
		tier: text(raw.tier),
		attempts: rawArray(raw.attempts).map((entry) => {
			const item = rawObject(entry);
			return {
				after: text(item.after),
				at: text(item.at),
				by: text(item.by),
				kind: text(item.kind),
				n: intOf(item.n),
				note: text(item.note),
				outcome: text(item.outcome),
				reason: text(item.reason),
				run: text(item.run),
				who: text(item.who),
				why: text(item.why),
			};
		}),
		clicks: intOf(raw.clicks),
		left: intOf(raw.left),
		same_reason: raw.same_reason === true,
		blocked: text(raw.blocked),
		blocked_why: text(raw.blocked_why),
		start: { enabled: start.enabled === true, why: text(start.why) },
		tiers: strings(raw.tiers),
		nonce: text(raw.nonce),
	};
}

/** `GET /api/assign/bulk` as the `assignBulkPreview` method answers (the server adds `revision`). */
export function projectAssignBulkPreview(raw: Raw): Static<typeof AssignBulkPreviewOut> {
	const start = rawObject(raw.start);
	return {
		layer: text(raw.layer),
		plans: rawArray(raw.plans).map((entry) => {
			const item = rawObject(entry);
			return {
				run: text(item.run),
				title: text(item.title),
				kind: text(item.kind),
				summary: text(item.summary),
				skip: text(item.skip),
				why: text(item.why),
			};
		}),
		startable: intOf(raw.startable),
		start: { enabled: start.enabled === true, why: text(start.why) },
		runs: strings(raw.runs),
		nonce: text(raw.nonce),
		revision: "",
	};
}

/** `POST /api/assign {action: "bulk"}` as the `assignBulkStart` method answers. */
export function projectAssignBulkStart(raw: Raw): Static<typeof AssignBulkStartOut> {
	return {
		status: text(raw.status),
		results: rawArray(raw.results).map((entry) => {
			const item = rawObject(entry);
			return {
				run: text(item.run),
				kind: text(item.kind),
				status: text(item.status),
				run_id: text(item.run_id),
				why: text(item.why),
				url: text(item.url),
			};
		}),
		started: intOf(raw.started),
	};
}

/** `POST /api/assign {action: "start"}` as the `assignStart` method answers. */
export function projectAssignStart(raw: Raw): Static<typeof AssignStartOut> {
	return {
		status: text(raw.status),
		kind: text(raw.kind),
		run: text(raw.run),
		run_id: text(raw.run_id),
		attempt: intOf(raw.attempt),
		url: text(raw.url),
	};
}

/** `GET /api/integrate/preview` as the `integratePreview` method answers. */
export function projectIntegratePreview(raw: Raw): Static<typeof IntegratePreviewOut> {
	const start = rawObject(raw.start);
	return {
		eligible: raw.eligible === true,
		reason: text(raw.reason),
		why: text(raw.why),
		run: text(raw.run),
		branch: text(raw.branch),
		tip: text(raw.tip),
		target: text(raw.target),
		target_head: text(raw.target_head),
		clean: boolOrNull(raw.clean),
		conflicts: Array.isArray(raw.conflicts) ? strings(raw.conflicts) : null,
		generated: strings(raw.generated),
		approval: text(raw.approval),
		ahead: strings(raw.ahead),
		steps: strings(raw.steps),
		start: { enabled: start.enabled === true, why: text(start.why) },
		tiers: strings(raw.tiers),
		nonce: text(raw.nonce),
	};
}

/** `POST /api/integrate` as the `integrateStart` and `integrateApprove` methods answer. */
export function projectIntegrateStart(raw: Raw): Static<typeof IntegrateStartOut> {
	return {
		status: text(raw.status),
		run_id: text(raw.run_id),
		original: text(raw.original),
		url: text(raw.url),
		resumed: raw.resumed === true,
	};
}

function projectSuggestion(s: Raw) {
	if (!text(s.action)) return null;
	return {
		kind: text(s.kind),
		action: text(s.action),
		summary: text(s.summary),
		instructions: text(s.instructions),
		from_step: text(s.from_step),
		settle_as: text(s.settle_as),
		promote: text(s.promote),
		at: text(s.at),
		situation: text(s.situation),
		held: text(s.held),
	};
}

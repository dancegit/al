// The dashboard's JSON, projected to the compact shapes the plugin answers with. The dashboard's snapshots and run
// details are large and may carry fields of a newer dashboard: every projection keeps only the fields the contract's
// answer schemas declare (a closed object refuses unknown fields) and turns absent values into empty text or null.

import type { Static } from "@earendil-works/pi-roam/v1";
import type {
	AnswerOut,
	ApprovalShip,
	ApproveOut,
	LayerSummary,
	LayersOut,
	RunApproval,
	RunDetail,
	RunOutcome,
	RunReview,
	RunStep,
	RunSummary,
	RunsOut,
	StartOut,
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
export function projectLayer(raw: Raw, launch: LaunchList = []): Static<typeof LayerSummary> {
	const start = rawObject(raw.start);
	return {
		key: text(raw.key),
		name: text(raw.name),
		dir: text(raw.dir),
		description: text(raw.description),
		adws: strings(raw.adws),
		launch_allowed: launch.filter((l) => l.layer === raw.key).map((l) => l.workflow),
		runs: intOf(raw.runs),
		running: intOf(raw.running),
		needs_you: intOf(raw.needs_you),
		waiting_approval: intOf(raw.waiting_approval),
		can_start: start.enabled === true,
		start_why: text(start.why),
	};
}

/** Every layer of a snapshot. */
export function projectLayers(snapshot: Raw, launch: LaunchList = []): Static<typeof LayersOut> {
	return { layers: rawArray(snapshot.layers).map((entry) => projectLayer(rawObject(entry), launch)) };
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
		current_step: text(current.step),
		current_action: text(current.action),
		waiting_step: text(waiting.name),
		error: text(raw.error),
		failed_step: text(raw.failed_step),
		pr_number: numberOrNull(pr.number),
		pr_url: text(pr.url),
		settlement: hasSettlement ? text(rawObject(raw.settlement).as) : null,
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

/** A run's steps from its summary's step list and `steps_detail`. */
function projectSteps(summary: Raw, stepsDetailValue: unknown): Static<typeof RunStep>[] {
	const details = rawObject(stepsDetailValue);
	return rawArray(summary.steps).map((entry) => {
		const step = rawObject(entry);
		const name = text(step.name);
		const detail = rawObject(details[name]);
		return {
			name,
			kind: text(step.kind),
			status: text(detail.status, text(step.status)),
			detail: text(detail.detail),
			started: numberOrNull(detail.started),
			ended: numberOrNull(detail.ended),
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

/** A run's review block (`detail.review`). */
function projectReview(detail: Raw): Static<typeof RunReview> {
	const raw = rawObject(detail.review);
	return {
		mode: text(raw.mode),
		success: boolOrNull(raw.success),
		summary: text(raw.summary),
		rounds: Array.isArray(raw.rounds) ? raw.rounds.length : intOf(raw.rounds),
	};
}

/** `GET /api/run` as the `run` method answers. */
export function projectRunDetail(detail: Raw): Static<typeof RunDetail> {
	const summaryRaw = rawObject(detail.summary);
	return {
		summary: projectSummary(summaryRaw),
		steps: projectSteps(summaryRaw, detail.steps_detail),
		outcome: projectOutcome(summaryRaw),
		review: projectReview(detail),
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

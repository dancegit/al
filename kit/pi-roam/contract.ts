// Connection settings live on the server. No secret or destination in make input, state or tool arguments.
import {
	arr,
	bool,
	editor,
	type IdOf,
	int,
	method,
	nul,
	num,
	obj,
	oneOf,
	opt,
	str,
	union,
	viewer,
} from "@earendil-works/pi-roam/v1";
import { messages } from "./messages.ts";
import { layersPlugin } from "./plugin.ts";

export const DashboardView = layersPlugin.view("queue");

/** A layer's key in the dashboard (its directory name, `al`'s short name of the layer). */
export const LayerKey = str({ min: 1, max: 200 });

/** A run's id: 8 hexadecimal characters. */
export const RunId = str({ min: 1, max: 64, pattern: "^[0-9a-fA-F]{8}$" });

/** A workflow's name, from the layer's declared workflows (`adws` of the snapshot, `workflows` of `/api/startable`). */
export const WorkflowName = str({ min: 1, max: 200 });

/** The request a workflow run works on. */
export const Prompt = str({ min: 1, max: 60_000 });

/** The classes an al layer starts a workflow with. */
export const WorkflowClass = oneOf("chore", "bug", "feature", "patch");

/** A person's answer to the stand-in's suggestion. */
export const DecisionAnswer = oneOf("go", "alter", "reject", "explain");

/** A name of the person approving or settling (1 to 80 printable characters on one line). */
export const Who = str({ min: 1, max: 80 });

/** An optional one-line note kept with an approval or a settlement (at most 500 characters). */
export const Note = str({ max: 500 });

/** A JSON number or null. */
const MaybeNum = union([num(), nul()]);

/** A JSON string or null. */
const MaybeStr = union([str(), nul()]);

/** A JSON boolean or null. */
const MaybeBool = union([bool(), nul()]);

/** One layer as the dashboard snapshot lists it. */
export const LayerSummary = obj({
	key: str(),
	name: str(),
	dir: str(),
	description: str(),
	adws: arr(str()),
	launch_allowed: arr(str()),
	runs: int(),
	running: int(),
	needs_you: int(),
	waiting_approval: int(),
	can_start: bool(),
	start_why: str(),
});

/** One item of a run's waiting approval. */
export const ApprovalItem = obj({
	id: str(),
	kind: str(),
	text: str(),
	paths: arr(str()),
});

/** One check of a ship approval. */
export const ApprovalCheck = obj({
	name: str(),
	phase: str(),
	state: str(),
});

/** What a ship approval would merge or ship. */
export const ApprovalShip = obj({
	way: str(),
	label: str(),
	target: str(),
	commit: str(),
	diff_lines: int(),
	files_total: int(),
	files: arr(str()),
	reasons: arr(str()),
	checks: arr(ApprovalCheck),
	pr_url: str(),
});

/** What a run under Needs you waits for a person's approval of (`approval` of a snapshot run). */
export const RunApproval = obj({
	kind: str(),
	items: arr(ApprovalItem),
	from_step: str(),
	after: str(),

	ship: union([ApprovalShip, nul()]),
});

/** A run in a list: the compact projection of a snapshot run. */
export const RunSummary = obj({
	layer: str(),
	id: str(),
	workflow: str(),
	status: str(),
	bucket: str(),
	title: str(),
	class: str(),
	reason: str(),
	next: str(),
	started: MaybeNum,
	ended: MaybeNum,
	duration: MaybeNum,
	cost: MaybeNum,
	branch: str(),
	target_branch: str(),
	commit: str(),
	current_step: str(),
	current_action: str(),
	waiting_step: str(),
	error: str(),
	failed_step: str(),
	pr_number: MaybeNum,
	pr_url: str(),
	settlement: MaybeStr,
	approval: union([RunApproval, nul()]),
	suggestion: union([
		obj({
			kind: str(),
			action: str(),
			summary: str(),
			instructions: str(),
			from_step: str(),
			settle_as: str(),
			promote: str(),
			at: str(),
			situation: str(),
			held: str(),
		}),
		nul(),
	]),
});

/** One step of a run's workflow. */
export const RunStep = obj({
	name: str(),
	kind: str(),
	status: str(),
	detail: str(),
	started: MaybeNum,
	ended: MaybeNum,
});

/** The outcome block of a run. */
export const RunOutcome = obj({
	ship: str(),
	shipped: MaybeBool,
	target: str(),
	url: str(),
	review: MaybeBool,
	rounds: int(),
	stopped_at: str(),
	handover: arr(str()),
	blockers: int(),
	size_stop: MaybeStr,
});

/** A run's review block. */
export const RunReview = obj({
	mode: str(),
	success: MaybeBool,
	summary: str(),
	rounds: int(),
});

/** A run with its steps, outcome and review (`GET /api/run`). */
export const RunDetail = obj({
	summary: RunSummary,
	steps: arr(RunStep),
	outcome: RunOutcome,
	review: RunReview,
});

/** Answers `layers`: every watched layer. */
export const LayersOut = obj({ layers: arr(LayerSummary) });

/** Answers `runs`: the snapshot's runs, newest first, filtered and limited. */
export const RunsOut = obj({ runs: arr(RunSummary) });

/** What `POST /api/start` answers (a started run or an issue the trigger will start). */
export const StartOut = obj({
	status: str(),
	run_id: str(),
	url: str(),
	existing: bool(),
	message: str(),
	queued: str(),
});

/** What `POST /api/decision` answers. */
export const AnswerOut = obj({ status: str(), message: str() });

/** What `POST /api/approve-resume` or `POST /api/approve-ship` answers. */
export const ApproveOut = obj({ status: str(), message: str(), run_id: str(), url: str() });

export const QueueOut = obj({ enabled: bool(), runs: arr(obj({ run: RunSummary, revision: str() })) });
export const RequestKey = str({ pattern: "^[A-Za-z0-9_-]{8,64}$" });

/** A dashboard: its configuration, its read calls and the writes on the dashboard it reaches. */
export const DashboardKind = layersPlugin.thing("dashboard", {
	version: 1,
	make: { atLeast: editor, for: "people" },
	state: {},
	methods: {
		/** Every layer the dashboard watches, with its workflows and counts (`GET /api/snapshot`). */
		layers: method(obj({}), LayersOut),
		/** The runs in the snapshot, newest first; `layer`, `bucket` and `limit` narrow the list. */
		runs: method(
			obj({
				layer: opt(LayerKey),
				bucket: opt(oneOf("needs-you", "running", "landed", "settled", "done")),
				limit: opt(int({ min: 1, max: 500 })),
			}),
			RunsOut,
		),
		/** One run with its steps, outcome and review (`GET /api/run`). */
		run: method(obj({ layer: LayerKey, run: RunId }), RunDetail),
		/** Starts a workflow of a layer with a prompt (`GET /api/startable`, `POST /api/start`). */
		start: method(
			obj({
				layer: LayerKey,
				workflow: WorkflowName,
				prompt: Prompt,
				request_key: RequestKey,
				class: opt(WorkflowClass),
			}),
			StartOut,
		),
		queue: method(obj({}), QueueOut),
		/** Answers a waiting suggestion of a run (`POST /api/decision`). */
		answer: method(
			obj({ layer: LayerKey, run: RunId, revision: str(), answer: DecisionAnswer, text: opt(str({ max: 4000 })) }),
			AnswerOut,
		),
		/** Only people, on the exact revision the queue showed. */
		approve: method(obj({ layer: LayerKey, run: RunId, revision: str(), who: Who, note: opt(Note) }), ApproveOut),
	},
	ticks: {
		read: {
			label: messages.message("tickRead"),
			gives: ["layers", "runs", "run"],
			atLeast: viewer,
		},
		act: {
			label: messages.message("tickAct"),
			gives: ["read", "start"],
			atLeast: editor,
		},
		review: {
			label: messages.message("tickReview"),
			for: "people",
			gives: ["read", "queue", "answer", "approve"],
			atLeast: editor,
		},
	},
	input: obj({}),
});

/** A dashboard's id. */
export type DashboardId = IdOf<typeof DashboardKind>;
export const DashboardId = str<DashboardId>();

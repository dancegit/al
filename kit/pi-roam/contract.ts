// Connection settings live on the server. No secret or destination in make input, state or tool arguments.
import {
	admin,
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

/** A person's settlement of a finished run: what it came to. */
export const SettleAs = oneOf("landed", "superseded", "abandoned", "shipped");

/** What the settlement evidence looks at: whether the work landed, or what replaced it. */
export const SettleEvidenceKind = oneOf("landed", "replaced");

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
	restart_allowed: arr(str()),
	revision: str(),
	standin_available: bool(),
	standin_writable: bool(),
	standin_mode: str(),
	standin_paused: bool(),
	standin_why: str(),
	standin_loop: str(),
	assign_available: bool(),
	assign_auto: bool(),
	assign_writable: bool(),
	assign_loop: str(),
	assign_why: str(),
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
	replaces: str(),
	replaced_by: str(),
	superseded_by: str(),
	integrates: str(),
	assignable: bool(),
	batch: bool(),
	integrate_offered: bool(),
	integrate_why: str(),
	current_step: str(),
	current_action: str(),
	waiting_step: str(),
	error: str(),
	failed_step: str(),
	pr_number: MaybeNum,
	pr_url: str(),
	settlement: MaybeStr,
	settlement_via: str(),
	settlement_revision: str(),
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

/** One issue a reviewer recorded in a review round. */
export const ReviewIssue = obj({
	severity: str(),
	description: str(),
	resolution: str(),
});

/** One reviewer's verdict in a review round. */
export const ReviewReviewer = obj({
	dir: str(),
	success: MaybeBool,
	summary: str(),
	issues: arr(ReviewIssue),
});

/** One review round with its reviewers and findings. */
export const ReviewRound = obj({
	round: int(),
	success: MaybeBool,
	reviewers: arr(ReviewReviewer),
});

/** A run's review block. */
export const RunReview = obj({
	mode: str(),
	success: MaybeBool,
	summary: str(),
	rounds: int(),
	round_details: arr(ReviewRound),
});

/** One agent call of a run (a step may have several: review, patch, implement). */
export const RunAgent = obj({
	dir: str(),
	step: str(),
	role: str(),
	status: str(),
	action: str(),
	started: MaybeNum,
	ended: MaybeNum,
	turns: int(),
	tokens_in: int(),
	tokens_out: int(),
	cost: MaybeNum,
	model: str(),
});

/** A proof plan stop a person or a tool can clear (the `stopped` block of the run's proof plan). */
export const RunProofStop = obj({
	at: str(),
	outcome: str(),
	party: str(),
	reason: str(),
	question: str(),
	approvals: arr(str()),
});

/** A run with its steps, outcome, review and proof-plan stop (`GET /api/run`). */
export const RunDetail = obj({
	summary: RunSummary,
	steps: arr(RunStep),
	agents: arr(RunAgent),
	outcome: RunOutcome,
	review: RunReview,
	proof_stop: union([RunProofStop, nul()]),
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

/** What `POST /api/approve-resume`, `POST /api/approve-ship` or `POST /api/approve` answers. */
export const ApproveOut = obj({ status: str(), message: str(), run_id: str(), url: str() });

/** Whether a dashboard may start this layer's assign or integration scripts, and why not. */
export const StartState = obj({ enabled: bool(), why: str() });

/** Read-only evidence for settling a run as landed or replaced (`GET /api/settle/evidence`). */
export const SettleEvidenceOut = obj({
	layer: str(),
	run: str(),
	kind: str(),
	found: bool(),
	as: str(),
	by: str(),
	note: str(),
	evidence: arr(str()),
	why: str(),
	no_commits: bool(),
	offer: arr(str()),
});

/** What `POST /api/settle {undo: true}` answers. */
export const UndoSettleOut = obj({ status: str() });

/** What `POST /api/settle` answers: the record written. */
export const SettleOut = obj({
	status: str(),
	as: str(),
	by: str(),
	note: str(),
	who: str(),
	at: str(),
	worktree: str(),
});

/** Why a run stopped, as the assign preview says. */
export const AssignStop = obj({ status: str(), step: str(), kind: str(), key: str(), why: str() });

/** A decision of an assign plan that only a person may take. */
export const AssignDecision = obj({
	id: str(),
	kind: str(),
	text: str(),
	path: str(),
	approvable: bool(),
	approved: union([obj({ by: str(), at: str() }), nul()]),
});

/** A blocker an assign plan would hand to the agent. */
export const AssignBlocker = obj({ description: str(), resolution: str() });

/** An earlier attempt to give a run to an agent. */
export const AssignAttempt = obj({
	after: str(),
	at: str(),
	by: str(),
	kind: str(),
	n: int(),
	note: str(),
	outcome: str(),
	reason: str(),
	run: str(),
	who: str(),
	why: str(),
});

/** The integration an assign plan would run, when its kind is integrate. */
export const AssignIntegrate = obj({
	eligible: bool(),
	reason: str(),
	why: str(),
	branch: str(),
	tip: str(),
	target: str(),
	target_head: str(),
	clean: MaybeBool,
	conflicts: union([arr(str()), nul()]),
	generated: arr(str()),
	approval: str(),
	ahead: arr(str()),
	steps: arr(str()),
});

/** What giving a run to an agent would do (`GET /api/assign/preview`); `nonce` confirms the plan. */
export const AssignPreviewOut = obj({
	run: str(),
	asked: str(),
	title: str(),
	status: str(),
	stop: AssignStop,
	kind: str(),
	summary: str(),
	steps: arr(str()),
	moved: bool(),
	decisions: arr(AssignDecision),
	blockers: arr(AssignBlocker),
	found: arr(str()),
	commands: arr(str()),
	integrate: union([AssignIntegrate, nul()]),
	source: str(),
	from_step: str(),
	tier: str(),
	attempts: arr(AssignAttempt),
	clicks: int(),
	left: int(),
	same_reason: bool(),
	blocked: str(),
	blocked_why: str(),
	start: StartState,
	tiers: arr(str()),
	nonce: str(),
});

/** What `POST /api/standin {layer, run}` answers: the suggestion was queued. */
export const StandinAskOut = obj({ queued: int() });

/** One run's plan in a bulk Give all to agents preview. */
export const AssignBulkPlan = obj({
	run: str(),
	title: str(),
	kind: str(),
	summary: str(),
	skip: str(),
	why: str(),
});

/** What `GET /api/assign/bulk` answers plus the revision it was previewed at. */
export const AssignBulkPreviewOut = obj({
	layer: str(),
	plans: arr(AssignBulkPlan),
	startable: int(),
	start: StartState,
	runs: arr(str()),
	nonce: str(),
	revision: str(),
});

/** One run's outcome of a bulk Give all to agents start. */
export const AssignBulkResult = obj({
	run: str(),
	kind: str(),
	status: str(),
	run_id: str(),
	why: str(),
	url: str(),
});

/** What `POST /api/assign {action: "bulk"}` answers. */
export const AssignBulkStartOut = obj({
	status: str(),
	results: arr(AssignBulkResult),
	started: int(),
});

/** A stand-in mode a layer's local setting allows. */
export const StandinMode = oneOf("off", "suggest", "auto");
export type StandinMode = "off" | "suggest" | "auto";

/** What `POST /api/decider` answers when the setting changed. */
export const StandinControlOut = obj({
	ok: bool(),
	available: bool(),
	writable: bool(),
	mode: str(),
	paused: bool(),
	why: str(),
});

/** What `POST /api/assign {action: "auto"}` answers for the Automatic switch. */
export const AssignAutoOut = obj({
	ok: bool(),
	available: bool(),
	on: bool(),
	writable: bool(),
	loop: str(),
	why: str(),
});

/** What `POST /api/assign` answers for action start. */
export const AssignStartOut = obj({
	status: str(),
	kind: str(),
	run: str(),
	run_id: str(),
	attempt: int(),
	url: str(),
});

/** What `POST /api/integrate/preview` answers: what resolving the run with an agent would do. */
export const IntegratePreviewOut = obj({
	eligible: bool(),
	reason: str(),
	why: str(),
	run: str(),
	branch: str(),
	tip: str(),
	target: str(),
	target_head: str(),
	clean: MaybeBool,
	conflicts: union([arr(str()), nul()]),
	generated: arr(str()),
	approval: str(),
	ahead: arr(str()),
	steps: arr(str()),
	start: StartState,
	tiers: arr(str()),
	nonce: str(),
});

/** What `POST /api/integrate` answers for start or approve. */
export const IntegrateStartOut = obj({
	status: str(),
	run_id: str(),
	original: str(),
	url: str(),
	resumed: bool(),
});

export const QueueOut = obj({ enabled: bool(), runs: arr(obj({ run: RunSummary, revision: str() })) });
export const RequestKey = str({ pattern: "^[A-Za-z0-9_-]{8,64}$" });

// Scoped delegation is separate from the people Review and legacy agentReview flags.
export const DelegatedVerb = oneOf("decide", "resume", "publish-pr", "merge", "approve");
const PolicyVersion = int({ min: 0, max: Number.MAX_SAFE_INTEGER });
const PositiveInt = int({ min: 1, max: Number.MAX_SAFE_INTEGER });
const PolicyFields = {
	principal: str(),
	mode: oneOf("automatic", "custom", "manual", "off"),
	enabled: bool(),
	actions: arr(DelegatedVerb),
	policyRevision: PolicyVersion,
};
const Inactive = opt(oneOf("off", "manual", "not-selected", "unenrolled", "unavailable"));
export const PolicyChange = obj(PolicyFields);
const Selector = { layer: LayerKey, workflow: WorkflowName };
export const PolicyOut = obj({
	dashboard: str(),
	...Selector,
	...PolicyFields,
	effectiveActions: arr(DelegatedVerb),
	mergeAvailable: bool(),
	enrolled: bool(),
	inactiveReasons: obj({
		decide: Inactive,
		resume: Inactive,
		"publish-pr": Inactive,
		merge: Inactive,
		approve: Inactive,
	}),
	lastOutcome: union([
		obj({
			action: DelegatedVerb,
			policyRevision: PolicyVersion,
			status: oneOf("would_allow", "blocked"),
			auditId: str(),
		}),
		nul(),
	]),
});
const CommitId = str({ pattern: "^[0-9a-f]{40}$" });
export const DelegatedFields = {
	...Selector,
	runId: RunId,
	revision: PositiveInt,
	policyRevision: PositiveInt,
	action: DelegatedVerb,
	itemId: str({ min: 1, max: 128 }),
	attemptId: str({ min: 1, max: 128 }),
	requestId: str({ min: 1, max: 128 }),
	base: CommitId,
	head: CommitId,
	tree: CommitId,
	evidenceDigest: str({ pattern: "^[0-9a-f]{64}$" }),
	pr: opt(PositiveInt),
	gate: opt(oneOf("ask-human", "publication")),
};
export const DryCheckOut = obj({ status: oneOf("blocked", "would_allow"), auditId: str(), executed: bool() });

/** A dashboard: its configuration, its read calls and the writes on the dashboard it reaches. */
export const DashboardKind = layersPlugin.thing("dashboard", {
	version: 1,
	make: { atLeast: editor, for: "people" },
	state: {},
	methods: {
		delegationScopes: method(obj({}), obj({ scopes: arr(obj(Selector)) })),
		readDelegation: method(obj({ ...Selector, probeMerge: opt(bool()) }), PolicyOut),
		setDelegation: method(obj({ ...Selector, change: PolicyChange }), PolicyOut),
		checkDelegation: method(obj(DelegatedFields), DryCheckOut),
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
		/** Starts a failed or died run again from its own records (`POST /api/start {again}`). */
		restart: method(obj({ layer: LayerKey, run: RunId, request_key: RequestKey }), StartOut),
		queue: method(obj({}), QueueOut),
		/** Answers a waiting suggestion of a run (`POST /api/decision`). */
		answer: method(
			obj({ layer: LayerKey, run: RunId, revision: str(), answer: DecisionAnswer, text: opt(str({ max: 4000 })) }),
			AnswerOut,
		),
		/** Only people, on the exact revision the queue showed. */
		approve: method(obj({ layer: LayerKey, run: RunId, revision: str(), who: Who, note: opt(Note) }), ApproveOut),
		/** Approves the proof-plan stop that waits for an approver (`POST /api/approve`). */
		approveStop: method(obj({ layer: LayerKey, run: RunId, revision: str() }), ApproveOut),
		/** Asks the stand-in about a failed, died, handed-over or waiting run (`POST /api/standin`). */
		askStandin: method(obj({ layer: LayerKey, run: RunId, revision: str() }), StandinAskOut),
		/** Read-only settlement evidence (`GET /api/settle/evidence`). */
		evidence: method(obj({ layer: LayerKey, run: RunId, kind: SettleEvidenceKind }), SettleEvidenceOut),
		/** Settles a finished run (`POST /api/settle`), only on the revision the queue showed. */
		settle: method(
			obj({
				layer: LayerKey,
				run: RunId,
				revision: str(),
				as: SettleAs,
				evidence_kind: SettleEvidenceKind,
				by: opt(str({ max: 300 })),
				note: opt(Note),
				who: Who,
				keep_scratch: opt(bool()),
			}),
			SettleOut,
		),
		/** Every Needs you run of a layer and the plan of giving them all to agents (`GET /api/assign/bulk`). */
		assignBulkPreview: method(obj({ layer: LayerKey }), AssignBulkPreviewOut),
		/** Starts the bulk plan a preview showed (`POST /api/assign {action: "bulk"}`), on its revision. */
		assignBulkStart: method(
			obj({
				layer: LayerKey,
				revision: str(),
				confirm: str({ min: 1, max: 200 }),
				runs: arr(str()),
			}),
			AssignBulkStartOut,
		),
		/** Asks the stand-in about every eligible Needs you run of a layer (`POST /api/standin {runs}`). */
		askStandinBulk: method(obj({ layer: LayerKey }), StandinAskOut),
		/** Sets a layer's stand-in mode (`POST /api/decider`), only on the layer revision shown. */
		standinMode: method(obj({ layer: LayerKey, revision: str(), mode: StandinMode }), StandinControlOut),
		/** Pauses or resumes a layer's stand-in (`POST /api/decider`), only on the layer revision shown. */
		standinPause: method(obj({ layer: LayerKey, revision: str(), paused: bool() }), StandinControlOut),
		/** Turns a layer's Automatic assign switch on or off (`POST /api/assign {action: "auto"}`). */
		assignAuto: method(obj({ layer: LayerKey, revision: str(), on: bool() }), AssignAutoOut),
		/** Takes back a stand-in's settlement (`POST /api/settle {undo: true}`). */
		undoSettle: method(obj({ layer: LayerKey, run: RunId, revision: str() }), UndoSettleOut),
		/** What giving a run to an agent would do (`GET /api/assign/preview`). */
		assignPreview: method(obj({ layer: LayerKey, run: RunId }), AssignPreviewOut),
		/** Starts the assign plan a preview showed (`POST /api/assign {action: "start"}`). */
		assignStart: method(
			obj({
				layer: LayerKey,
				run: RunId,
				revision: str(),
				confirm: str({ min: 1, max: 200 }),
				note: opt(Note),
				override: opt(bool()),
			}),
			AssignStartOut,
		),
		/** Approves one item only a person may decide in an assign plan (`POST /api/assign {action: "approve"}`). */
		assignApprove: method(
			obj({
				layer: LayerKey,
				run: RunId,
				revision: str(),
				confirm: str({ min: 1, max: 200 }),
				item: str({ min: 1, max: 200 }),
				who: Who,
			}),
			AssignPreviewOut,
		),
		/** What resolving a handed-over run with an agent would do (`GET /api/integrate/preview`). */
		integratePreview: method(obj({ layer: LayerKey, run: RunId }), IntegratePreviewOut),
		/** Starts an integration a preview showed (`POST /api/integrate {action: "start"}`). */
		integrateStart: method(
			obj({
				layer: LayerKey,
				run: RunId,
				revision: str(),
				confirm: str({ min: 1, max: 200 }),
				model_set: opt(str({ max: 80 })),
			}),
			IntegrateStartOut,
		),
		/** Approves a waiting integration (`POST /api/integrate {action: "approve"}`). */
		integrateApprove: method(obj({ layer: LayerKey, run: RunId, revision: str(), who: Who }), IntegrateStartOut),
	},
	ticks: {
		policy: {
			label: messages.message("tickPolicy"),
			for: "people",
			gives: ["delegationScopes", "readDelegation", "setDelegation"],
			atLeast: admin,
		},
		read: {
			label: messages.message("tickRead"),
			gives: ["layers", "runs", "run"],
			atLeast: viewer,
		},
		act: {
			label: messages.message("tickAct"),
			gives: ["read", "start", "restart"],
			atLeast: editor,
		},
		// Reachability only: no legacy write methods, no viewer or role is a delegate.
		evaluate: {
			label: messages.message("tickEvaluate"),
			for: "agents",
			gives: ["checkDelegation"],
			atLeast: viewer,
		},
		standin: {
			label: messages.message("tickStandin"),
			for: "agents",
			gives: [
				"read",
				"queue",
				"answer",
				"approve",
				"approveStop",
				"askStandin",
				"evidence",
				"settle",
				"undoSettle",
				"restart",
				"assignBulkPreview",
				"assignBulkStart",
				"askStandinBulk",
				"assignPreview",
				"assignStart",
				"assignApprove",
				"integratePreview",
				"integrateStart",
				"integrateApprove",
			],
			atLeast: viewer,
		},
		review: {
			label: messages.message("tickReview"),
			for: "people",
			gives: [
				"read",
				"queue",
				"answer",
				"approve",
				"approveStop",
				"askStandin",
				"evidence",
				"settle",
				"undoSettle",
				"standinMode",
				"standinPause",
				"assignAuto",
				"assignBulkPreview",
				"assignBulkStart",
				"askStandinBulk",
				"assignPreview",
				"assignStart",
				"assignApprove",
				"integratePreview",
				"integrateStart",
				"integrateApprove",
			],
			atLeast: editor,
		},
	},
	input: obj({}),
});

/** A dashboard's id. */
export type DashboardId = IdOf<typeof DashboardKind>;
export const DashboardId = str<DashboardId>();

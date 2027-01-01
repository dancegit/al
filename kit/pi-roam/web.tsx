// The dashboard's page: a Needs you queue with buttons for a person's decisions (approve & resume, approve & ship,
// answer a suggestion), the running and recent runs, and a Start work form when the operator has allowed workflows.
// It reads on open; nothing is polled.
import { Button, Card, Heading, InlineCode, Input, Stack, Text, TextArea } from "@earendil-works/elanor-react";
import { defineFacet, type Static, Translations } from "@earendil-works/pi-roam/v1";
import { BuildIcon, ErrorLine, type ThingViewProps, thingPage, useAction } from "@earendil-works/pi-roam/v1/web";
import { useEffect, useId, useRef, useState } from "react";
import {
	DashboardKind,
	DashboardView,
	type DecisionAnswer,
	type LayerSummary,
	type QueueOut,
	type RunApproval,
	type RunSummary,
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
type Tab = "needs" | "running" | "recent";

const ANSWERS = ["go", "alter", "reject", "explain"] as const;
const ANSWER_LABEL: Record<(typeof ANSWERS)[number], string> = {
	go: "Go ahead",
	alter: "Yes, with changes",
	reject: "Reject",
	explain: "Explain",
};
const CLASSES: readonly Klass[] = ["chore", "bug", "feature", "patch"];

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

function Inbox({ held, thing }: ThingViewProps<typeof DashboardKind>) {
	const action = useAction(held);
	const read = held.can.read;
	const launch = held.can.act;
	const review = held.can.review;
	const [tab, setTab] = useState<Tab>("needs");
	const [queue, setQueue] = useState<Queue>();
	const [runs, setRuns] = useState<Run[]>();
	const [layers, setLayers] = useState<Layer[]>();
	const [message, setMessage] = useState("");
	const started = useRef(false);

	const load = (which: Tab) =>
		action.run(async (ctx) => {
			if (!read) return;
			setMessage("");
			if (which === "needs") {
				const r = await read.layers({}, ctx);
				setLayers(r.layers);
				setRuns(undefined);
				if (review) {
					setQueue(await review.queue({}, ctx));
				} else {
					const rows = await read.runs({ bucket: "needs-you", limit: 200 }, ctx);
					setQueue({ enabled: false, runs: rows.runs.map((run) => ({ run, revision: "" })) });
				}
				return;
			}
			const r = await read.layers({}, ctx);
			setLayers(r.layers);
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
			setQueue(await review.queue({}, ctx));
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
				</div>
			</header>

			<ErrorLine text={action.error} />
			{message !== "" && <output className={styles.message}>{message}</output>}

			{tab === "needs" && (
				<NeedsList queue={queue} review={Boolean(review)} pending={action.pending} onChoose={decide} />
			)}
			{tab !== "needs" && (
				<div className={styles.list}>
					{runs === undefined ? (
						<Text className={styles.empty}>{action.pending ? "Loading…" : ""}</Text>
					) : runs.length === 0 ? (
						<Text className={styles.empty}>{tab === "running" ? "Nothing is running." : "No runs yet."}</Text>
					) : (
						runs.map((run) => <RunCard key={`${run.layer}/${run.id}`} run={run} />)
					)}
				</div>
			)}

			{launch && allowed.length > 0 && <LaunchPanel layers={allowed} pending={action.pending} onStart={startWork} />}
		</section>
	);
}

function NeedsList({
	queue,
	review,
	pending,
	onChoose,
}: {
	queue: Queue | undefined;
	review: boolean;
	pending: boolean;
	onChoose: (row: Row, choice: Choice, who: string, note: string) => void;
}) {
	if (queue === undefined) return <Text className={styles.empty}>{pending ? "Loading…" : ""}</Text>;
	const writable = review && queue.enabled;
	return (
		<div className={styles.list}>
			{!writable && (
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
					onChoose={(choice, who, note) => onChoose(row, choice, who, note)}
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

/** A run in the Running or Recent list. */
function RunCard({ run }: { run: Run }) {
	const pr = safeUrl(run.pr_url);
	return (
		<Card className={styles.card}>
			<RunHeader run={run} />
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
}: {
	row: Row;
	writable: boolean;
	onChoose: (choice: Choice, who: string, note: string) => void;
}) {
	const { run } = row;
	const { approval, suggestion } = run;
	const uid = useId();
	const [choice, setChoice] = useState<Choice>();
	const [who, setWho] = useState("");
	const [note, setNote] = useState("");
	const reset = () => {
		setChoice(undefined);
		setWho("");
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

	return (
		<Card className={styles.card} data-al-run={`${run.layer}/${run.id}`}>
			<RunHeader run={run} />
			{run.title !== "" && (
				<Heading level={3} size={5}>
					{run.title}
				</Heading>
			)}
			{run.reason !== "" && <Text>{run.reason}</Text>}
			{run.next !== "" && <Text className={styles.muted}>{run.next}</Text>}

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
		</Card>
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

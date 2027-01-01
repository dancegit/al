import { defineFacet, type Static, Translations } from "@earendil-works/pi-roam/v1";
import { BuildIcon, ErrorLine, type ThingViewProps, thingPage, useAction } from "@earendil-works/pi-roam/v1/web";
import { useState } from "react";
import { DashboardKind, DashboardView, type DecisionAnswer, type QueueOut } from "./contract.ts";
import { messages } from "./messages.ts";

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

type Queue = Static<typeof QueueOut>;
type Choice = Static<typeof DecisionAnswer> | "approve";
function Inbox({ held, thing }: ThingViewProps<typeof DashboardKind>) {
	const action = useAction(held);
	const [queue, setQueue] = useState<Queue>();
	const [result, setResult] = useState("");
	const read = held.can.read;
	const review = held.can.review;
	if (!read) return null;
	const refresh = () =>
		action.run(async (ctx) => {
			setResult("");
			setQueue(undefined);
			if (review) {
				setQueue(await review.queue({}, ctx));
				return;
			}
			const { runs } = await read.runs({ bucket: "needs-you", limit: 500 }, ctx);
			setQueue({ enabled: false, runs: runs.map((run) => ({ run, revision: "" })) });
		});
	return (
		<section style={{ padding: 18, overflowY: "auto", height: "100%", overflowWrap: "anywhere" }}>
			<h2>Needs you {queue && `· ${queue.runs.length}`}</h2>
			<button type="button" disabled={action.pending} onClick={refresh}>
				{action.pending ? "Working…" : "Refresh"}
			</button>
			<p>
				Dashboard ID: <code>{thing}</code>
			</p>
			<ErrorLine text={action.error} />
			<output>{result}</output>
			{queue && !queue.enabled && <p>Read only</p>}
			{queue?.runs.map((row) => (
				<Decision
					key={`${row.run.layer}/${row.run.id}/${row.revision}`}
					row={row}
					writable={!!review && queue.enabled && !action.pending}
					submit={(choice, who, note) => {
						if (!review || !queue.enabled || action.pending) return;
						const base = { layer: row.run.layer, run: row.run.id, revision: row.revision };
						action.run(async (ctx) => {
							setQueue(undefined);
							const reply =
								choice === "approve"
									? await review.approve({ ...base, who, note }, ctx)
									: await review.answer({ ...base, answer: choice, text: note }, ctx);
							setResult(
								`${base.layer} / ${base.run}: ${reply.status} ${reply.message}. Refresh for the latest queue.`,
							);
						});
					}}
				/>
			))}
		</section>
	);
}

export function Decision({
	row,
	writable,
	submit,
}: {
	row: Queue["runs"][number];
	writable: boolean;
	submit: (choice: Choice, who: string, note: string) => void;
}) {
	const { run } = row;
	const { approval, suggestion } = run;
	const [choice, choose] = useState<Choice>();
	const [who, name] = useState("");
	const [note, edit] = useState("");
	const label = approval?.kind === "ship" ? "Approve & ship" : "Approve all listed items & resume";
	return (
		<article style={{ borderTop: "1px solid currentColor", paddingBlock: 12 }}>
			<strong>
				{run.layer} / {run.id} · {run.workflow}
			</strong>
			<h3>{run.title}</h3>
			<p>{run.reason}</p>
			<p>{run.next}</p>
			{approval && (
				<>
					<h4>
						{approval.kind} · {approval.after}
					</h4>
					{approval.items.map((item) => (
						<p key={item.id}>
							{item.text} {item.paths.join(", ")}
						</p>
					))}
					{approval.ship && <pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(approval.ship, null, 2)}</pre>}
					{writable && (
						<button type="button" onClick={() => choose("approve")}>
							{label}
						</button>
					)}
				</>
			)}
			{suggestion && (
				<>
					<h4>Suggestion</h4>
					<pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(suggestion, null, 2)}</pre>
					{writable &&
						(["go", "alter", "reject", "explain"] as const).map((value) => (
							<button type="button" key={value} onClick={() => choose(value)}>
								{value}
							</button>
						))}
				</>
			)}
			{writable && choice && (
				<fieldset>
					<legend>
						Confirm for {run.layer} / {run.id}: {choice === "approve" ? label : choice}
					</legend>
					{choice === "approve" && (
						<label>
							Your name <input maxLength={80} value={who} onChange={(event) => name(event.target.value)} />
						</label>
					)}
					<label>
						{choice === "alter" ? "Change" : "Note"}{" "}
						<input maxLength={500} value={note} onChange={(event) => edit(event.target.value)} />
					</label>
					<button
						type="button"
						disabled={(choice === "approve" && !who.trim()) || (choice === "alter" && !note.trim())}
						onClick={() => submit(choice, who, note)}
					>
						Confirm
					</button>
					<button
						type="button"
						onClick={() => {
							choose(undefined);
							edit("");
							name("");
						}}
					>
						Cancel
					</button>
				</fieldset>
			)}
		</article>
	);
}

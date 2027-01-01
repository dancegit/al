import assert from "node:assert/strict";
import { it } from "node:test";
import type { Static } from "@earendil-works/pi-roam/v1";
import { componentPage } from "@earendil-works/pi-roam/v1/testing/component";
import { fireEvent } from "@testing-library/dom";
import { DashboardKind, DashboardView, type LayerSummary, type QueueOut } from "../contract.ts";
import {
	projectAssignBulkPreview,
	projectAssignPreview,
	projectIntegratePreview,
	projectLayer,
	projectRunDetail,
	projectSettleEvidence,
	projectSummary,
} from "../project.ts";
import { BulkAssignPanel, Decision, LayersPanel, RunCard, RunDetailDialog } from "../web.tsx";

type Row = Static<typeof QueueOut>["runs"][number];
type Layer = Static<typeof LayerSummary>;

it("opens an unconnected dashboard and says the host operator must connect it", async () => {
	const page = await componentPage({ as: "editor" });
	const id = await page.make(DashboardKind, { name: "Work" });
	page.show(id, DashboardView);
	await page.screen.findByText(/Ask the host operator/);
});

it("requires a name and explicit confirmation to approve a proof", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "a1b2c3d4",
			approval: {
				kind: "proof",
				items: [{ id: "one", kind: "decision", text: "Review the plan", paths: ["src/app.py"] }],
				from_step: "prove",
				after: "the run resumes at prove",
			},
		}),
	};
	const sent: [string, string, string][] = [];
	page.render(<Decision row={row} writable={true} onChoose={(choice, who, note) => sent.push([choice, who, note])} />);
	await page.screen.findByText("Review the plan");
	assert.equal(page.screen.queryByRole("button", { name: "Confirm" }), null);
	await page.user.click(await page.screen.findByRole("button", { name: "Approve & resume all items" }));
	const confirm = await page.screen.findByRole("button", { name: "Confirm" });
	assert.ok(confirm.hasAttribute("disabled"));
	await page.user.type(page.screen.getByLabelText("Your name"), "Ann");
	assert.equal(sent.length, 0);
	await page.user.click(confirm);
	assert.deepEqual(sent, [["approve", "Ann", ""]]);
});

it("asks to approve and ship with its target and checks shown", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "b1b2c3d4",
			approval: {
				kind: "ship",
				items: [],
				token: "fk-1",
				after: "merged into main",
				ship: {
					way: "merge",
					label: "Approve & merge",
					target: "main",
					commit: "1234567",
					diff_lines: 12,
					files_total: 1,
					files: ["a.py"],
					reasons: ["diff-too-large"],
					checks: [{ name: "tests", phase: "check", state: "passed" }],
					pr_url: "",
				},
			},
		}),
	};
	const sent: [string, string, string][] = [];
	page.render(<Decision row={row} writable={true} onChoose={(choice, who, note) => sent.push([choice, who, note])} />);
	await page.screen.findByText(/@ 1234567/);
	await page.screen.findByText(/^passed$/);
	await page.user.click(await page.screen.findByRole("button", { name: "Approve & ship" }));
	await page.user.type(page.screen.getByLabelText("Your name"), "Ann");
	await page.user.click(await page.screen.findByRole("button", { name: "Confirm" }));
	assert.deepEqual(sent, [["approve", "Ann", ""]]);
});

it("requires change text for an alter answer to a suggestion", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "c1b2c3d4",
			suggestion: {
				kind: "retry",
				action: "retry",
				summary: "Fix the failing tests",
				instructions: "Retry the check after the edit",
			},
		}),
	};
	const sent: [string, string, string][] = [];
	page.render(<Decision row={row} writable={true} onChoose={(choice, who, note) => sent.push([choice, who, note])} />);
	await page.screen.findByText("Fix the failing tests");
	await page.user.click(await page.screen.findByRole("button", { name: "Yes, with changes" }));
	const confirm = await page.screen.findByRole("button", { name: "Confirm" });
	assert.ok(confirm.hasAttribute("disabled"));
	await page.user.type(page.screen.getByLabelText("The change to make"), "Add a test");
	await page.user.click(confirm);
	assert.deepEqual(sent, [["alter", "", "Add a test"]]);
});

it("starts a failed run again only after confirmation", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({ layer: "demo", id: "e1b2c3d4", adw: "fix", status: "failed", bucket: "needs-you" }),
	};
	const calls: string[] = [];
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not decide");
			}}
			actions={{
				restart: async () => {
					calls.push("restart");
					return true;
				},
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Start again" }));
	await page.screen.findByText(/The new run uses the request run e1b2c3d4 recorded/);
	assert.equal(calls.length, 0);
	await page.user.click(await page.screen.findByRole("button", { name: "Confirm start again" }));
	assert.deepEqual(calls, ["restart"]);
});

it("shows settlement evidence first and settles with the prefilled proposal", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({ layer: "demo", id: "f1b2c3d4", adw: "fix", status: "failed", bucket: "needs-you" }),
	};
	const settled: {
		as: string;
		evidence_kind: string;
		by: string;
		note: string;
		who: string;
		keep_scratch?: boolean;
	}[] = [];
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not decide");
			}}
			actions={{
				evidence: async (kind) =>
					projectSettleEvidence({
						layer: "demo",
						run: "f1b2c3d4",
						kind,
						found: true,
						as: "landed",
						by: "1234567",
						note: "landed (merge) on main",
						evidence: ["tip 1234567 is on main"],
					}),
				settle: async (input) => {
					settled.push(input);
					return true;
				},
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Settle" }));
	await page.screen.findByText(/Settling removes the run's worktree/);
	const submit = await page.screen.findByRole("button", { name: "Settle" });
	assert.ok(submit.hasAttribute("disabled"));
	await page.user.click(await page.screen.findByRole("button", { name: "Check if it has landed" }));
	await page.screen.findByText(/Proposed: settle as landed by 1234567/);
	await page.user.type(page.screen.getByLabelText("Your name"), "Ann");
	await page.user.click(page.screen.getByLabelText(/Keep the run's large scratch copies/));
	await page.user.click(await page.screen.findByRole("button", { name: "Settle as landed by 1234567" }));
	assert.deepEqual(settled, [
		{
			as: "landed",
			evidence_kind: "landed",
			by: "1234567",
			note: "landed (merge) on main",
			who: "Ann",
			keep_scratch: true,
		},
	]);
});

it("previews a bulk assign and starts it with the previewed nonce, runs and revision", async () => {
	const page = await componentPage();
	const sent: { revision: string; confirm: string; runs: string[] }[] = [];
	page.render(
		<BulkAssignPanel
			layer="demo"
			busy={false}
			preview={async () => ({
				...projectAssignBulkPreview({
					layer: "demo",
					plans: [
						{ run: "b1b2c3d4", title: "Fix it", kind: "resume", summary: "resume from tests", skip: "", why: "" },
						{
							run: "c1b2c3d4",
							title: "Settle it",
							kind: "person",
							summary: "a person decides",
							skip: "person",
							why: "settle",
						},
					],
					startable: 1,
					start: { enabled: true, why: "" },
					runs: ["b1b2c3d4", "c1b2c3d4"],
					nonce: "n-bulk",
				}),
				revision: "rev-bulk",
			})}
			start={async (input) => {
				sent.push(input);
				return true;
			}}
			onDone={() => {}}
		/>,
	);
	await page.screen.findByText(/1 startable/);
	await page.screen.findByText(/skipped: person — settle/);
	await page.user.click(await page.screen.findByRole("button", { name: "Give 1 run to agents" }));
	assert.deepEqual(sent, [{ revision: "rev-bulk", confirm: "n-bulk", runs: ["b1b2c3d4", "c1b2c3d4"] }]);
});

it("gives a run to an agent only with its plan, an override when limited and a confirmation", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "a2b2c3d4",
			adw: "fix",
			status: "handed-over",
			bucket: "needs-you",
		}),
	};
	const plan = projectAssignPreview({
		run: "a2b2c3d4",
		title: "Fix it",
		status: "handed-over",
		stop: { status: "handed-over", why: "the review rejected it" },
		kind: "blockers",
		summary: "address 2 blockers and review once more",
		steps: ["apply branch", "address the blockers with the review's patch round:"],
		decisions: [{ id: "d1", kind: "decision", text: "Approve this item", approvable: true }],
		clicks: 2,
		left: 0,
		blocked: "limit",
		blocked_why: "given to an agent twice already",
		start: { enabled: true },
		nonce: "n-1",
	});
	const started: { confirm: string; note: string; override: boolean }[] = [];
	const approved: { confirm: string; item: string; who: string }[] = [];
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not decide");
			}}
			actions={{
				assignPreview: async () => plan,
				assignStart: async (input) => {
					started.push(input);
					return true;
				},
				assignApprove: async (input) => {
					approved.push(input);
					return plan;
				},
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Give to an agent" }));
	await page.screen.findByText("address 2 blockers and review once more");
	const startButton = await page.screen.findByRole("button", { name: "Start" });
	assert.ok(startButton.hasAttribute("disabled"));
	await page.user.click(page.screen.getByRole("checkbox"));
	assert.ok(!startButton.hasAttribute("disabled"));
	await page.user.type(page.screen.getByLabelText("A sentence for the agent (optional)"), "please");
	await page.user.click(startButton);
	assert.deepEqual(started, [{ confirm: "n-1", note: "please", override: true }]);

	// Reopen the plan and approve the item only a person may decide.
	await page.user.click(await page.screen.findByRole("button", { name: "Give to an agent" }));
	await page.screen.findByText("Approve this item");
	await page.user.type(page.screen.getByLabelText("Your name (for the approval)"), "Ann");
	const approveButton = await page.screen.findByRole("button", { name: "I approve this, continue" });
	await page.user.click(approveButton);
	assert.deepEqual(approved, [{ confirm: "n-1", item: "d1", who: "Ann" }]);
});

it("previews an integration and starts it with the preview's confirmation", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({ layer: "demo", id: "b2b2c3d4", adw: "fix", status: "handed-over", bucket: "needs-you" }),
	};
	const started: { confirm: string; modelSet: string }[] = [];
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not decide");
			}}
			actions={{
				integratePreview: async () =>
					projectIntegratePreview({
						eligible: true,
						run: "b2b2c3d4",
						branch: "agent/b2b2c3d4",
						tip: "1234567",
						target: "main",
						target_head: "89abcde",
						conflicts: ["a.py"],
						steps: ["prepare", "resolve", "ship"],
						start: { enabled: true },
						tiers: ["base"],
						nonce: "i-1",
					}),
				integrateStart: async (input) => {
					started.push(input);
					return true;
				},
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Resolve with an agent" }));
	await page.screen.findByText(/Conflicted files: a\.py/);
	await page.user.click(await page.screen.findByRole("button", { name: "Start the integration" }));
	assert.deepEqual(started, [{ confirm: "i-1", modelSet: "" }]);
});

it("shows a run's detail and approves a proof-plan stop that waits for an approver", async () => {
	const page = await componentPage();
	const detail = projectRunDetail({
		summary: {
			layer: "demo",
			id: "c2b2c3d4",
			adw: "fix",
			status: "failed",
			bucket: "needs-you",
			title: "Fix the parser",
			reason: "the vocabulary change needs an approver",
			failed_step: "prove",
			steps: [{ name: "prove", kind: "check", status: "failed" }],
		},
		steps_detail: { prove: { status: "failed", detail: "needs approver" } },
		review: { mode: "auto", success: false, summary: "Not yet.", rounds: [{}] },
		proof_plan: {
			table: "parsed",
			rows: [],
			stopped: { at: "prove", party: "approver", reason: "needs an approver", approvals: ["vocabulary"] },
		},
	});
	let approved = 0;
	page.render(
		<RunDetailDialog
			layer="demo"
			runId="c2b2c3d4"
			load={async () => detail}
			approveStop={async () => {
				approved += 1;
				return "resumed — approvals recorded";
			}}
			onClose={() => {}}
		/>,
	);
	await page.screen.findByText("Fix the parser");
	await page.screen.findByText(/who can clear it: approver/);
	await page.user.click(await page.screen.findByRole("button", { name: "Approve vocabulary" }));
	await page.screen.findByText(/Approved: resumed — approvals recorded/);
	assert.equal(approved, 1);
});

it("asks the stand-in about a needs-you run without a suggestion", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({ layer: "demo", id: "a3b2c3d4", adw: "fix", status: "failed", bucket: "needs-you" }),
	};
	let asked = 0;
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not decide");
			}}
			actions={{
				askStandin: async () => {
					asked += 1;
					return 1;
				},
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Ask the stand-in" }));
	await page.screen.findByRole("button", { name: "Stand-in asked" });
	assert.equal(asked, 1);
});

it("does not mark a zero-queued stand-in request as asked", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({ layer: "demo", id: "a4b2c3d4", adw: "fix", status: "failed", bucket: "needs-you" }),
	};
	let asked = 0;
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not decide");
			}}
			actions={{
				askStandin: async () => {
					asked += 1;
					return 0;
				},
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Ask the stand-in" }));
	await new Promise((resolve) => setTimeout(resolve, 50));
	await page.screen.findByRole("button", { name: "Ask the stand-in" });
	assert.equal(asked, 1);
});

it("prefills the person's name for an approval", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "b3b2c3d4",
			approval: { kind: "proof", items: [{ id: "one", text: "Review the plan", paths: [] }] },
		}),
	};
	const sent: [string, string, string][] = [];
	page.render(
		<Decision
			row={row}
			writable={true}
			defaultWho="Per"
			onChoose={(choice, who, note) => sent.push([choice, who, note])}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Approve & resume all items" }));
	const confirm = await page.screen.findByRole("button", { name: "Confirm" });
	assert.ok(!confirm.hasAttribute("disabled"));
	await page.user.click(confirm);
	assert.deepEqual(sent, [["approve", "Per", ""]]);
});

it("changes a layer's stand-in mode, pause and Automatic assign", async () => {
	const page = await componentPage();
	const layer: Layer = {
		...projectLayer({
			key: "flask",
			name: "flask",
			dir: "flask.al",
			description: "A flask app",
			adws: ["zte"],
			standin: { available: true, writable: true, mode: "suggest", paused: false, why: "", loop: "on" },
			assign_auto: {
				available: true,
				on: false,
				writable: true,
				loop: "off: the stand-in's mode is suggest, not auto",
				why: "",
			},
			runs: 2,
			running: 0,
			needs_you: 1,
			waiting_approval: 0,
			start: { enabled: true, why: "" },
		}),
		revision: "rev-1",
	};
	const changes: string[] = [];
	page.render(
		<LayersPanel
			layers={[layer]}
			review={true}
			pending={false}
			onMode={(target, mode) => changes.push(`${target.revision}:mode:${mode}`)}
			onPause={(target, paused) => changes.push(`${target.revision}:pause:${paused}`)}
			onAuto={(target, on) => changes.push(`${target.revision}:auto:${on}`)}
		/>,
	);
	fireEvent.change(await page.screen.findByLabelText("Stand-in mode for flask"), { target: { value: "auto" } });
	await page.user.click(await page.screen.findByRole("button", { name: "Pause stand-in" }));
	await page.user.click(await page.screen.findByRole("button", { name: "Turn Automatic on" }));
	assert.deepEqual(changes, ["rev-1:mode:auto", "rev-1:pause:true", "rev-1:auto:true"]);
});

it("offers Undo only on a stand-in settlement in the run list", async () => {
	const page = await componentPage();
	let undone = 0;
	const run = projectSummary({
		layer: "demo",
		id: "e1b2c3d4",
		status: "settled",
		bucket: "settled",
		settlement: { as: "abandoned", via: "stand-in" },
	});
	page.render(
		<RunCard
			run={run}
			onDetail={() => {}}
			onUndo={() => {
				undone += 1;
			}}
		/>,
	);
	await page.user.click(await page.screen.findByRole("button", { name: "Undo settlement" }));
	assert.equal(undone, 1);
});

it("closes the run detail dialog on Escape", async () => {
	const page = await componentPage();
	let closed = 0;
	page.render(
		<RunDetailDialog
			layer="demo"
			runId="a1b2c3d4"
			load={async () =>
				projectRunDetail({
					summary: { layer: "demo", id: "a1b2c3d4", status: "failed", bucket: "needs-you" },
					steps_detail: {},
					review: {},
					proof_plan: {},
				})
			}
			onClose={() => {
				closed += 1;
			}}
		/>,
	);
	await page.screen.findByRole("dialog");
	await page.user.keyboard("{Escape}");
	assert.equal(closed, 1);
});

it("shows nested agents, fallback step activity and review findings", async () => {
	const page = await componentPage();
	page.render(
		<RunDetailDialog
			layer="backtesting"
			runId="687750fd"
			load={async () =>
				projectRunDetail({
					summary: {
						layer: "backtesting",
						id: "687750fd",
						adw: "zte",
						status: "running",
						bucket: "running",
						current: { step: "review", kind: "review", action: "implement-1: running until" },
						steps: [{ name: "review", kind: "review", status: "running" }],
					},
					steps_detail: { review: { status: "running", detail: "" } },
					agents: [
						{
							dir: "implement-1",
							step: "review",
							role: "patch",
							status: "running",
							action: "running until",
							start: 1,
							end: null,
							turns: 3,
							tokens: { in: 10, out: 5 },
							cost: 0.04,
							model: "fake-model",
						},
					],
					review: {
						mode: "auto",
						success: false,
						summary: "Not ready to ship.",
						rounds: [
							{
								round: 1,
								success: false,
								reviewers: [
									{
										dir: "review-1",
										success: false,
										summary: "Found blockers.",
										issues: [
											{
												severity: "blocker",
												description: "The unmet demand is wrong.",
												resolution: "Count only usable stock.",
											},
										],
									},
								],
							},
						],
					},
					proof_plan: {},
				})
			}
			onClose={() => {}}
		/>,
	);
	await page.screen.findAllByText(/implement-1/);
	await page.screen.findAllByText(/running until/);
	await page.screen.findByText("The unmet demand is wrong.");
	await page.screen.findByText("→ Count only usable stock.");
});

it("shows no decision buttons when read only", async () => {
	const page = await componentPage();
	const row: Row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "d1b2c3d4",
			approval: { kind: "proof", items: [{ id: "one", text: "Review the plan", paths: [] }] },
		}),
	};
	page.render(
		<Decision
			row={row}
			writable={false}
			onChoose={() => {
				throw new Error("must not be called while read only");
			}}
		/>,
	);
	await page.screen.findByText("Review the plan");
	assert.equal(page.screen.queryByRole("button", { name: /Approve/ }), null);
});

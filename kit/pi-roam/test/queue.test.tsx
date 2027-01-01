import assert from "node:assert/strict";
import { it } from "node:test";
import type { Static } from "@earendil-works/pi-roam/v1";
import { componentPage } from "@earendil-works/pi-roam/v1/testing/component";
import { DashboardKind, DashboardView, type QueueOut } from "../contract.ts";
import { projectSummary } from "../project.ts";
import { Decision } from "../web.tsx";

type Row = Static<typeof QueueOut>["runs"][number];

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

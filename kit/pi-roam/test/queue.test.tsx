import assert from "node:assert/strict";
import { it } from "node:test";
import { componentPage } from "@earendil-works/pi-roam/v1/testing/component";
import { DashboardKind, DashboardView } from "../contract.ts";
import { projectSummary } from "../project.ts";
import { Decision } from "../web.tsx";

it("opens an unconnected dashboard without an input form", async () => {
	const page = await componentPage({ as: "editor" });
	const id = await page.make(DashboardKind, { name: "Work" });
	page.show(id, DashboardView);
	const refresh = await page.screen.findByRole("button", { name: "Refresh" });
	await page.user.click(refresh);
	await page.screen.findByText(/Ask the host operator/);
});

it("requires a name and explicit confirmation to approve a proposal", async () => {
	const page = await componentPage();
	const row = {
		revision: "rev",
		run: projectSummary({
			layer: "demo",
			id: "a1b2c3d4",
			approval: { kind: "proof", items: [{ id: "one", text: "Review the plan" }] },
		}),
	};
	const sent: string[][] = [];
	page.render(<Decision row={row} writable={true} submit={(...args) => sent.push(args)} />);
	await page.user.click(await page.screen.findByRole("button", { name: /Approve all/ }));
	const confirm = await page.screen.findByRole("button", { name: "Confirm" });
	assert.ok(confirm.hasAttribute("disabled"));
	await page.user.type(page.screen.getByLabelText("Your name"), "Ann");
	assert.equal(sent.length, 0);
	await page.user.click(confirm);
	assert.deepEqual(sent, [["approve", "Ann", ""]]);
});

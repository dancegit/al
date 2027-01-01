// A person can create an empty thing, but only the host operator can connect that specific thing.
import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { type DashboardClientConfig, readPassword } from "./client.ts";
import { rawArray, rawObject, text } from "./project.ts";

export type Settings = DashboardClientConfig & {
	readonly review?: boolean;
	readonly agentReview?: boolean;
	readonly launch?: readonly { layer: string; workflow: string }[];
	readonly restart?: readonly { layer: string; workflow: string }[];
};

function pairs(value: unknown): { layer: string; workflow: string }[] {
	return rawArray(value)
		.map(rawObject)
		.map((r) => ({ layer: text(r.layer), workflow: text(r.workflow) }));
}

export async function settings(id: string, dir = join(homedir(), ".config", "al", "pi-roam")): Promise<Settings> {
	if (!/^[a-zA-Z0-9_-]+$/.test(id)) throw new Error("Invalid dashboard id");
	try {
		const cfg = rawObject(JSON.parse(await readFile(join(dir, `${id}.json`), "utf8")));
		if (
			!text(cfg.url) ||
			Object.keys(cfg).some(
				(k) => !["url", "passwordFile", "tokenFile", "review", "agentReview", "launch", "restart"].includes(k),
			)
		)
			throw new Error();
		for (const key of ["passwordFile", "tokenFile"]) if (key in cfg && !text(cfg[key])) throw new Error();
		return {
			url: text(cfg.url),
			passwordFile: text(cfg.passwordFile),
			token: cfg.tokenFile ? await readPassword(text(cfg.tokenFile)) : undefined,
			review: cfg.review === true,
			agentReview: cfg.agentReview === true,
			launch: pairs(cfg.launch),
			restart: pairs(cfg.restart),
		};
	} catch {
		throw new Error(`Ask the host operator to check ~/.config/al/pi-roam/${id}.json and its credentials`);
	}
}

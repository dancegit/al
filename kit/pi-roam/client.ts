// The al work dashboard's HTTP API from the server facet. Login with the password in a file (read on each login,
// never kept), the `al_dashboard_session` cookie kept in memory through the caller's session store, or a Bearer token.
// Every write carries the headers the dashboard requires (`Origin` of the configured URL, `X-AL-Dashboard: 1`,
// `Content-Type: application/json`), and a request refused with 401 logs in again once when a password file is
// configured. Nothing here runs shell commands or touches the dashboard's files: every state change goes through the
// dashboard's own guarded endpoints.

import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

/** The cookie the dashboard sets on a password login. */
export const SESSION_COOKIE = "al_dashboard_session";

/** The header every dashboard write must carry (a plain HTML form cannot send it). */
export const WRITE_HEADER = "X-AL-Dashboard";

/** How long one request may wait, by default: the layer's launcher may take up to a minute to start a run. */
export const DEFAULT_TIMEOUT_MS = 120_000;

/** A JSON object as the dashboard's API exchanges it. */
export type JsonObject = Record<string, unknown>;

/** A dashboard's connection settings, as one thing holds them. */
export type DashboardClientConfig = {
	/** The dashboard's base URL, such as `http://127.0.0.1:8770`. */
	readonly url: string;
	/** A password file on the server's machine (`~` for the home directory); absent when no login is configured. */
	readonly passwordFile?: string;
	/** A dashboard token (`--token`), sent as `Authorization: Bearer`; absent when no token is configured. */
	readonly token?: string;
	/** How long one request may wait, in milliseconds. */
	readonly timeoutMs?: number;
};

/** Where the in-memory session cookie lives (the server facet's host-lifetime object, per dashboard thing). */
export type DashboardSession = {
	/** The remembered `al_dashboard_session` value, or `""` when there is none. */
	readonly cookie: () => Promise<string>;
	/** Remembers the cookie a login answered. */
	readonly remember: (cookie: string) => Promise<void>;
	/** Forgets the cookie (a login refused it). */
	readonly forget: () => Promise<void>;
};

/** A refusal of the dashboard's API: its HTTP status and its JSON answer (`error`, `reason`, `confirm`, …). */
export class DashboardError extends Error {
	readonly status: number;
	readonly body: JsonObject;

	constructor(status: number, body: JsonObject) {
		const detail = typeof body.error === "string" && body.error !== "" ? body.error : `HTTP ${status}`;
		super(detail);
		this.name = "DashboardError";
		this.status = status;
		this.body = body;
	}
}

/** `file` with a leading `~` or `~/` expanded to `home` (the server's home directory). */
export function expandHome(file: string, home: string = homedir()): string {
	if (file === "~") return home;
	if (file.startsWith("~/")) return join(home, file.slice(2));
	return file;
}

/** Reads a dashboard password file: UTF-8 text, one line (a trailing newline removed), never logged. */
export async function readPassword(file: string): Promise<string> {
	let text: string;
	try {
		text = await readFile(expandHome(file), "utf8");
	} catch (error) {
		const code = (error as NodeJS.ErrnoException).code ?? "error";
		throw new Error(`al layers: cannot read the dashboard password file (${code})`);
	}
	if (text.endsWith("\r\n")) text = text.slice(0, -2);
	else if (text.endsWith("\n")) text = text.slice(0, -1);
	if (text === "") throw new Error(`al layers: the dashboard password file is empty`);
	if ([...text].some((char) => char < " " || char === "\x7f")) {
		throw new Error(`al layers: the dashboard password file must hold one line without control characters`);
	}
	return text;
}

/** The `Origin` of `url` (scheme, host and port). */
export function dashboardOrigin(url: string): string {
	return new URL(url).origin;
}

/** `url` without trailing slashes and query or fragment: the base every API path is appended to. */
function baseOf(url: string): string {
	const parsed = new URL(url);
	const path = parsed.pathname.replace(/\/+$/, "");
	return `${parsed.origin}${path === "/" ? "" : path}`;
}

function parseObject(text: string): JsonObject {
	let value: unknown;
	try {
		value = JSON.parse(text);
	} catch {
		throw new Error("al layers: expected a JSON dashboard response");
	}
	if (!value || typeof value !== "object" || Array.isArray(value))
		throw new Error("al layers: invalid dashboard response");
	return value as JsonObject;
}

/** The `al_dashboard_session` value of a response's `Set-Cookie` headers, or `""`. */
function sessionCookieOf(response: Response): string {
	const headers = response.headers as Headers & { getSetCookie?: () => string[] };
	const cookies =
		typeof headers.getSetCookie === "function" ? headers.getSetCookie() : [headers.get("set-cookie") ?? ""];
	for (const header of cookies) {
		// One header can carry several cookies separated by commas before the next `name=`; an Expires date has no `=`.
		for (const chunk of header.split(/,(?=\s*[A-Za-z0-9_-]+=)/)) {
			const [pair] = chunk.split(";");
			const index = pair.indexOf("=");
			if (index > 0 && pair.slice(0, index).trim() === SESSION_COOKIE) return pair.slice(index + 1).trim();
		}
	}
	return "";
}

/** A client of one dashboard's HTTP API; the session cookie is read and remembered through `session`. */
export class DashboardClient {
	readonly #base: string;
	readonly #origin: string;
	readonly #passwordFile?: string;
	readonly #token?: string;
	readonly #timeoutMs: number;
	readonly #session: DashboardSession;

	constructor(config: DashboardClientConfig, session: DashboardSession) {
		let origin: string;
		try {
			const parsed = new URL(config.url);
			if (
				parsed.username ||
				parsed.password ||
				parsed.search ||
				parsed.hash ||
				(parsed.protocol !== "https:" &&
					!(parsed.protocol === "http:" && ["127.0.0.1", "[::1]"].includes(parsed.hostname)))
			)
				throw new Error();
			origin = dashboardOrigin(config.url);
			this.#base = baseOf(config.url);
		} catch {
			throw new Error("al layers: expected HTTPS or loopback HTTP without URL credentials, query or fragment");
		}
		if (config.token && !/^[!-~]+$/.test(config.token)) throw new Error("Invalid dashboard bearer token");
		this.#origin = origin;
		this.#passwordFile = config.passwordFile === "" ? undefined : config.passwordFile;
		this.#token = config.token === "" ? undefined : config.token;
		this.#timeoutMs = config.timeoutMs ?? DEFAULT_TIMEOUT_MS;
		this.#session = session;
	}

	/** `GET /api/snapshot`: every watched layer and run. */
	snapshot(): Promise<JsonObject> {
		return this.#request("GET", "/api/snapshot");
	}

	/** `GET /api/startable?layer=K`: what a layer can run, its workflows and commands. */
	startable(layer: string): Promise<JsonObject> {
		return this.#request("GET", `/api/startable?layer=${encodeURIComponent(layer)}`);
	}

	/** `GET /api/run?layer=K&run=ID`: one run with its graph, steps, outcome and review. */
	run(layer: string, run: string): Promise<JsonObject> {
		const query = `layer=${encodeURIComponent(layer)}&run=${encodeURIComponent(run)}`;
		return this.#request("GET", `/api/run?${query}`);
	}

	/** `POST /api/start`: starts a workflow or command, or starts a failed run again (`{again}`). */
	start(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/start", body);
	}

	/** `POST /api/decision`: a person's answer to the stand-in's suggestion. */
	decision(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/decision", body);
	}

	/** `POST /api/approve-resume`: approves what a run waits for and resumes it. */
	approveResume(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/approve-resume", body);
	}

	/** `POST /api/approve-ship`: records a ship approval and merges or ships the run. */
	approveShip(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/approve-ship", body);
	}

	/** `POST /api/approve`: the approvals of a run stopped for a decision only a person may take. */
	approve(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/approve", body);
	}

	/** `GET /api/settle/evidence?layer=K&run=ID&kind=landed|replaced`: evidence for a settlement. */
	settleEvidence(layer: string, run: string, kind: string): Promise<JsonObject> {
		const query = `layer=${encodeURIComponent(layer)}&run=${encodeURIComponent(run)}&kind=${encodeURIComponent(kind)}`;
		return this.#request("GET", `/api/settle/evidence?${query}`);
	}

	/** `POST /api/settle`: records a person's settlement of a finished run. */
	settle(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/settle", body);
	}

	/** `POST /api/settle {undo: true}`: takes back the last settlement of a run. */
	undoSettle(layer: string, run: string): Promise<JsonObject> {
		return this.#request("POST", "/api/settle", { layer, run, undo: true });
	}

	/** `POST /api/standin`: asks the stand-in about a failed, died, handed-over or waiting run. */
	standin(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/standin", body);
	}

	/** `POST /api/decider`: a layer's local stand-in setting. */
	decider(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/decider", body);
	}

	/** `GET /api/assign/preview?layer=K&run=ID`: what giving the run to an agent would do. */
	assignPreview(layer: string, run: string): Promise<JsonObject> {
		const query = `layer=${encodeURIComponent(layer)}&run=${encodeURIComponent(run)}`;
		return this.#request("GET", `/api/assign/preview?${query}`);
	}

	/** `GET /api/assign/bulk?layer=K`: every Needs you run of a layer and the bulk assign plan. */
	assignBulkPreview(layer: string): Promise<JsonObject> {
		return this.#request("GET", `/api/assign/bulk?layer=${encodeURIComponent(layer)}`, undefined, false, 310_000);
	}

	/** `POST /api/assign`: gives a run to an agent, approves one decision of its plan, or switches Automatic. */
	assign(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/assign", body, false, body.action === "bulk" ? 310_000 : this.#timeoutMs);
	}

	/** `GET /api/integrate/preview?layer=K&run=ID`: what integrating the run would do. */
	integratePreview(layer: string, run: string): Promise<JsonObject> {
		const query = `layer=${encodeURIComponent(layer)}&run=${encodeURIComponent(run)}`;
		return this.#request("GET", `/api/integrate/preview?${query}`);
	}

	/** `POST /api/integrate`: starts or approves an integration. */
	integrate(body: JsonObject): Promise<JsonObject> {
		return this.#request("POST", "/api/integrate", body);
	}

	async #request(
		method: "GET" | "POST",
		path: string,
		body?: JsonObject,
		retried = false,
		timeoutMs = this.#timeoutMs,
	): Promise<JsonObject> {
		const headers: Record<string, string> = { Accept: "application/json" };
		if (this.#token !== undefined) headers.Authorization = `Bearer ${this.#token}`;
		if (this.#passwordFile !== undefined) {
			const cookie = await this.#session.cookie();
			if (cookie !== "") headers.Cookie = `${SESSION_COOKIE}=${cookie}`;
		}
		let payload: string | undefined;
		if (method === "POST") {
			headers.Origin = this.#origin;
			headers[WRITE_HEADER] = "1";
			headers["Content-Type"] = "application/json";
			payload = JSON.stringify(body ?? {});
		}
		let response: Response;
		try {
			response = await fetch(`${this.#base}${path}`, {
				method,
				headers,
				...(payload === undefined ? {} : { body: payload }),
				redirect: "error",
				signal: AbortSignal.timeout(timeoutMs),
			});
		} catch (error) {
			if (error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError")) {
				throw new Error(
					"al layers: the al dashboard did not answer in time; the action may still be running. Check the runs before retrying.",
				);
			}
			throw new Error(`al layers: cannot reach the al dashboard at ${this.#origin}`);
		}
		const parsed = parseObject(await response.text());
		if (response.status === 401 && !retried) {
			const why = typeof parsed.error === "string" ? parsed.error : "";
			// A refused token is not something a password login can fix; a missing or expired session is.
			if (this.#passwordFile !== undefined && why !== "token required") {
				await this.#login();
				return this.#request(method, path, body, true, timeoutMs);
			}
		}
		if (!response.ok) throw new DashboardError(response.status, parsed);
		const answered =
			path === "/api/standin"
				? typeof parsed.queued === "number"
				: path === "/api/assign" && body?.action === "auto"
					? parsed.ok === true
					: path === "/api/decider"
						? parsed.ok === true && typeof parsed.standin === "object" && parsed.standin !== null
						: typeof parsed.status === "string" && parsed.status !== "";
		if (
			(method === "POST" && !answered) ||
			(path === "/api/snapshot" && (!Array.isArray(parsed.runs) || !Array.isArray(parsed.layers))) ||
			(path.startsWith("/api/run?") && !parsed.summary)
		)
			throw new Error("al layers: incomplete dashboard response; check the run before retrying");
		return parsed;
	}

	/** `POST /api/login {"password"}` with the password file's one line, keeping the session cookie in `session`. */
	async #login(): Promise<void> {
		if (this.#passwordFile === undefined) {
			throw new Error("al layers: the dashboard asked for a login but no password file is configured");
		}
		const password = await readPassword(this.#passwordFile);
		const headers: Record<string, string> = {
			Accept: "application/json",
			Origin: this.#origin,
			[WRITE_HEADER]: "1",
			"Content-Type": "application/json",
		};
		if (this.#token !== undefined) headers.Authorization = `Bearer ${this.#token}`;
		let response: Response;
		try {
			response = await fetch(`${this.#base}/api/login`, {
				method: "POST",
				headers,
				body: JSON.stringify({ password }),
				redirect: "error",
				signal: AbortSignal.timeout(this.#timeoutMs),
			});
		} catch {
			throw new Error(`al layers: cannot reach the al dashboard at ${this.#origin}`);
		}
		await response.body?.cancel();
		if (!response.ok) {
			await this.#session.forget();
			throw new DashboardError(response.status, { error: "dashboard login refused" });
		}
		const cookie = sessionCookieOf(response);
		if (cookie === "") {
			await this.#session.forget();
			throw new Error("al layers: the al dashboard accepted the password but answered no session cookie");
		}
		await this.#session.remember(cookie);
	}
}

// A hermetic fake of the al work dashboard's HTTP API: it mirrors the dashboard's auth (Bearer token, password login
// with the `al_dashboard_session` cookie), its Host/Origin/X-AL-Dashboard/Content-Type write guard, and the handful of
// endpoints the plugin calls, recording every request. Tests run it on 127.0.0.1 with a random port; nothing here
// touches the real dashboard.

import { createServer, type IncomingHttpHeaders, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { SESSION_COOKIE, WRITE_HEADER } from "../client.ts";

/** One request the fake dashboard received, as the plugin sent it. */
export type RecordedRequest = {
	readonly method: string;
	readonly path: string;
	readonly query: Record<string, string>;
	readonly headers: IncomingHttpHeaders;
	readonly body?: Record<string, unknown>;
};

/** A canned answer a test sets for one path. */
export type FakeReply = {
	readonly status: number;
	readonly body: Record<string, unknown>;
	readonly headers?: Record<string, string>;
};

/** A handler that answers one request (a test overrides a POST route with it). */
export type FakeHandler = (body: Record<string, unknown>, request: RecordedRequest) => FakeReply;

/** The fake dashboard's mutable state and recorded traffic. */
export class FakeDashboard {
	readonly requests: RecordedRequest[] = [];
	/** The token every request must carry as `Authorization: Bearer` (undefined: no token). */
	token: string | undefined;
	/** The password a login must carry (undefined: no password configured). */
	password: string | undefined;
	/** How many logins were attempted. */
	loginAttempts = 0;
	/** The session id the fake answers with the cookie, when `sessionValid`. */
	sessionId = "session-1";
	/** Whether that session is still accepted (set false to simulate an expired session or a dashboard restart). */
	sessionValid = true;
	/** `GET /api/snapshot`'s answer. */
	snapshot: Record<string, unknown> = { version: "1", now: 0, layers: [], runs: [] };
	/** `GET /api/startable?layer=K`'s answers by layer key. */
	startable: Record<string, Record<string, unknown>> = {};
	/** `GET /api/run?layer=K&run=ID`'s answers by `K/ID`. */
	runDetail: Record<string, Record<string, unknown>> = {};
	/** `GET /api/assign/preview?layer=K&run=ID`'s answers by `K/ID`. */
	assignPreview: Record<string, Record<string, unknown>> = {};
	/** `GET /api/assign/bulk?layer=K`'s answers by layer key. */
	assignBulk: Record<string, Record<string, unknown>> = {};
	/** `GET /api/integrate/preview?layer=K&run=ID`'s answers by `K/ID`. */
	integratePreview: Record<string, Record<string, unknown>> = {};
	/** `GET /api/settle/evidence?layer=K&run=ID&kind=X`'s answers by `K/ID/kind`. */
	evidence: Record<string, Record<string, unknown>> = {};
	/** Per-path replies for POST routes (or GET paths), overriding the defaults. */
	replies: Record<string, FakeHandler> = {};
	url = "";
	#server: Server | undefined;

	async start(): Promise<void> {
		const server = createServer((request, response) => {
			const chunks: Buffer[] = [];
			request.on("data", (chunk: Buffer) => chunks.push(chunk));
			request.on("end", () => {
				const text = Buffer.concat(chunks).toString("utf8");
				const parsed = new URL(request.url ?? "/", "http://127.0.0.1");
				const headers = request.headers;
				let body: Record<string, unknown> | undefined;
				if (text.trim() !== "") {
					try {
						const value: unknown = JSON.parse(text);
						body =
							typeof value === "object" && value !== null && !Array.isArray(value)
								? (value as Record<string, unknown>)
								: { value };
					} catch {
						body = { raw: text };
					}
				}
				const recorded: RecordedRequest = {
					method: request.method ?? "GET",
					path: parsed.pathname,
					query: Object.fromEntries(parsed.searchParams.entries()),
					headers,
					...(body === undefined ? {} : { body }),
				};
				this.requests.push(recorded);
				const reply = this.#handle(recorded);
				response.writeHead(reply.status, {
					"Content-Type": "application/json; charset=utf-8",
					...reply.headers,
				});
				response.end(JSON.stringify(reply.body));
			});
		});
		this.#server = server;
		await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
		const address = server.address() as AddressInfo;
		this.url = `http://127.0.0.1:${address.port}`;
	}

	async close(): Promise<void> {
		const server = this.#server;
		if (server === undefined) return;
		this.#server = undefined;
		server.closeAllConnections();
		await new Promise<void>((resolve, reject) =>
			server.close((error) => (error === undefined ? resolve() : reject(error))),
		);
	}

	/** The last request to `path` (with `method`, when given). */
	last(path: string, method?: string): RecordedRequest | undefined {
		return [...this.requests]
			.reverse()
			.find((entry) => entry.path === path && (method === undefined || entry.method === method));
	}

	#handle(request: RecordedRequest): FakeReply {
		const origin = `http://${request.headers.host ?? ""}`;
		// The guards, in the dashboard's order.
		if (request.path === "/api/login" && request.method === "POST") {
			return this.#login(request, origin);
		}
		if (this.token !== undefined && request.headers.authorization !== `Bearer ${this.token}`) {
			return { status: 401, body: { error: "token required" } };
		}
		if (this.password !== undefined) {
			const cookie = cookieOf(request.headers.cookie);
			if (!this.sessionValid || cookie !== this.sessionId) {
				return { status: 401, body: { error: "login required" } };
			}
		}
		if (request.method === "POST") {
			const refused = writeGuard(request, origin);
			if (refused !== undefined) return refused;
		}
		const override = this.replies[request.path];
		if (override !== undefined) return override(request.body ?? {}, request);
		return this.#route(request);
	}

	#login(request: RecordedRequest, origin: string): FakeReply {
		this.loginAttempts += 1;
		if (this.password === undefined) return { status: 404, body: { error: "not found" } };
		if (this.token !== undefined && request.headers.authorization !== `Bearer ${this.token}`) {
			return { status: 401, body: { error: "token required" } };
		}
		const refused = writeGuard(request, origin);
		if (refused !== undefined) return refused;
		if (request.body?.password !== this.password) return { status: 401, body: { error: "wrong password" } };
		this.sessionValid = true;
		return {
			status: 200,
			body: { ok: true },
			headers: {
				"Set-Cookie": `${SESSION_COOKIE}=${this.sessionId}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200`,
			},
		};
	}

	#route(request: RecordedRequest): FakeReply {
		if (request.method === "GET") {
			if (request.path === "/api/snapshot") return { status: 200, body: this.snapshot };
			if (request.path === "/api/startable") {
				const layer = request.query.layer ?? "";
				const answer = this.startable[layer];
				return answer === undefined
					? { status: 404, body: { error: "unknown layer" } }
					: { status: 200, body: answer };
			}
			if (request.path === "/api/run") {
				const answer = this.runDetail[`${request.query.layer ?? ""}/${request.query.run ?? ""}`];
				return answer === undefined
					? { status: 404, body: { error: "no such run" } }
					: { status: 200, body: answer };
			}
			if (request.path === "/api/assign/bulk") {
				const layer = request.query.layer ?? "";
				return {
					status: 200,
					body: this.assignBulk[layer] ?? {
						layer,
						plans: [],
						startable: 0,
						start: { enabled: true, why: "" },
						runs: [],
					},
				};
			}
			if (request.path === "/api/assign/preview") {
				const key = `${request.query.layer ?? ""}/${request.query.run ?? ""}`;
				const answer = this.assignPreview[key];
				return answer === undefined
					? { status: 404, body: { error: "no such run" } }
					: { status: 200, body: answer };
			}
			if (request.path === "/api/integrate/preview") {
				const key = `${request.query.layer ?? ""}/${request.query.run ?? ""}`;
				const answer = this.integratePreview[key];
				return answer === undefined
					? { status: 404, body: { error: "no such run" } }
					: { status: 200, body: answer };
			}
			if (request.path === "/api/settle/evidence") {
				const key = `${request.query.layer ?? ""}/${request.query.run ?? ""}/${request.query.kind ?? ""}`;
				const answer = this.evidence[key] ?? {
					layer: request.query.layer ?? "",
					run: request.query.run ?? "",
					kind: request.query.kind ?? "",
					found: false,
					as: "landed",
					by: "",
					note: "",
					evidence: ["tip is not on main"],
					why: "tip is not on main",
				};
				return { status: 200, body: answer };
			}
			return { status: 404, body: { error: "not found" } };
		}
		if (request.method === "POST") {
			const body = request.body ?? {};
			if (request.path === "/api/start") {
				const runId = "aaaaaaaa";
				return {
					status: 202,
					body: {
						status: "started",
						run_id: runId,
						url: `#/run/${String(body.layer ?? "")}/${runId}`,
						queued: "",
						existing: false,
						issue: null,
					},
				};
			}
			if (request.path === "/api/decision") {
				return { status: 200, body: { status: "answered", message: "answer recorded" } };
			}
			if (request.path === "/api/approve-resume") {
				const run = String(body.run ?? "");
				return {
					status: 202,
					body: {
						status: "resumed",
						message: "resumed",
						run_id: run,
						url: `#/run/${String(body.layer ?? "")}/${run}`,
					},
				};
			}
			if (request.path === "/api/approve-ship") {
				const run = String(body.run ?? "");
				return {
					status: 200,
					body: {
						status: "merged",
						message: "merged into main",
						run_id: run,
						url: `#/run/${String(body.layer ?? "")}/${run}`,
					},
				};
			}
			if (request.path === "/api/approve") {
				const run = String(body.run ?? "");
				return {
					status: 202,
					body: {
						status: "resumed",
						message: "approvals recorded",
						url: `#/run/${String(body.layer ?? "")}/${run}`,
					},
				};
			}
			if (request.path === "/api/standin") {
				return { status: 202, body: { queued: 1 } };
			}
			if (request.path === "/api/decider") {
				return {
					status: 200,
					body: {
						ok: true,
						standin: {
							available: true,
							writable: true,
							mode: String(body.mode ?? "suggest"),
							paused: body.paused === true,
							why: "",
						},
					},
				};
			}
			if (request.path === "/api/settle") {
				if (body.undo === true) {
					return { status: 200, body: { status: "undone", record: { as: "abandoned", via: "stand-in" } } };
				}
				return {
					status: 200,
					body: {
						status: "settled",
						record: {
							as: String(body.as ?? ""),
							by: String(body.by ?? ""),
							note: String(body.note ?? ""),
							who: String(body.who ?? ""),
							at: "2027-01-01T00:00:00Z",
							via: "dashboard",
						},
						worktree: "",
						scratch: null,
					},
				};
			}
			if (request.path === "/api/assign") {
				const run = String(body.run ?? "");
				if (body.action === "approve") {
					const answer = this.assignPreview[`${String(body.layer ?? "")}/${run}`];
					return answer === undefined
						? { status: 404, body: { error: "no such run" } }
						: { status: 200, body: answer };
				}
				if (body.action === "bulk") {
					return {
						status: 202,
						body: {
							status: "started",
							results: [
								{
									run: "b1b2c3d4",
									kind: "resume",
									status: "started",
									run_id: "bbbbbbbb",
									why: "",
									url: "#/run/flask/bbbbbbbb",
								},
							],
							started: 1,
						},
					};
				}
				if (body.action === "auto") {
					return {
						status: 200,
						body: {
							ok: true,
							assign_auto: {
								available: true,
								on: body.on === true,
								writable: true,
								loop: body.on === true ? "off: the stand-in's mode is suggest, not auto" : "on",
								why: "",
							},
						},
					};
				}
				return {
					status: 202,
					body: {
						status: "started",
						kind: "resume",
						run,
						run_id: "bbbbbbbb",
						attempt: 2,
						url: `#/run/${String(body.layer ?? "")}/bbbbbbbb`,
					},
				};
			}
			if (request.path === "/api/integrate") {
				const run = String(body.run ?? "");
				return {
					status: 202,
					body: {
						status: "started",
						run_id: "cccccccc",
						original: run,
						url: `#/run/${String(body.layer ?? "")}/cccccccc`,
						resumed: false,
					},
				};
			}
			return { status: 405, body: { error: "read-only" } };
		}
		return { status: 405, body: { error: "read-only" } };
	}
}

/** The cookie value `name` from a Cookie header, or `""`. */
function cookieOf(header: string | undefined): string {
	for (const part of (header ?? "").split(";")) {
		const [name, ...rest] = part.trim().split("=");
		if (name === SESSION_COOKIE) return rest.join("=");
	}
	return "";
}

/** The dashboard's write guard: Origin naming the Host, X-AL-Dashboard: 1, JSON content type. */
function writeGuard(request: RecordedRequest, origin: string): FakeReply | undefined {
	if (request.headers.origin !== origin) return { status: 403, body: { error: "cross-origin request refused" } };
	if (request.headers[WRITE_HEADER.toLowerCase()] !== "1") {
		return { status: 403, body: { error: `missing ${WRITE_HEADER} header` } };
	}
	if (!String(request.headers["content-type"] ?? "").startsWith("application/json")) {
		return { status: 415, body: { error: "application/json only" } };
	}
	return undefined;
}

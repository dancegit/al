// Server-only client. Never create a channel from dashboard data, the network, environment or a
// session ID. An isolated host must provision a separate authenticated inherited stream per RPC
// from a trusted invocation witness. Ordinary Pi workers share a session: they have NO such stream.
import { createHash, type KeyObject, randomBytes, verify } from "node:crypto";
import type { Duplex } from "node:stream";
import type { Authority, Scope } from "./delegation.ts";

type Caller = { readonly principal?: { kind: string; person?: string; signIn?: string; session?: string } | null };
export interface BrokerHost<C> extends Omit<Authority<C>, "open"> {
	readonly verificationKey: KeyObject; // operator-pinned broker Ed25519 public key, not from the stream
	// Must independently bind this invocation to the signed-in person or singleton watcher.
	// Never issue a stream to a shared-session caller or mint a credential from ctx.principal.
	claim(context: C, signal: AbortSignal): Promise<Duplex | undefined>;
}
function requireValid(value: unknown): asserts value {
	if (!value) throw new Error("Unavailable broker");
}
const protocol = "al-standin-v3";
const limit = 32768;
const timeout = 5000;
function canonical(value: unknown, depth = 0): string {
	requireValid(depth <= 10);
	if (value === null || typeof value === "boolean" || typeof value === "string" || Number.isSafeInteger(value)) {
		return JSON.stringify(value);
	}
	if (Array.isArray(value)) return `[${value.map((v) => canonical(v, depth + 1)).join(",")}]`;
	requireValid(value && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype);
	return `{${Object.keys(value)
		.sort()
		.map((k) => {
			requireValid(/^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(k));
			return `${JSON.stringify(k)}:${canonical((value as Record<string, unknown>)[k], depth + 1)}`;
		})
		.join(",")}}`;
}
const digest = (s: string) => createHash("sha256").update(s).digest("hex");

// One response per frame. A challenge precedes each payload (including CAS). The broker must
// independently authenticate the channel, authorize actor+scope, consume this challenge once,
// validate the payload digest, recheck policy under lock and sign the result. No automatic retry.
async function frame(stream: Duplex, data: string): Promise<Record<string, unknown>> {
	requireValid(Buffer.byteLength(data) < limit);
	stream.write(data + "\n");
	const parts: Buffer[] = [];
	let bytes = 0;
	const iterator = stream.iterator({ destroyOnReturn: false });
	for await (const chunk of iterator) {
		requireValid(Buffer.isBuffer(chunk) && chunk.length);
		bytes += chunk.length;
		requireValid(bytes <= limit);
		parts.push(chunk);
		const end = chunk.indexOf(10);
		if (end < 0) continue;
		requireValid(end === chunk.length - 1);
		const raw = Buffer.concat(parts).subarray(0, -1);
		const parsed = JSON.parse(raw.toString("utf8"));
		requireValid(parsed && typeof parsed === "object" && !Array.isArray(parsed));
		requireValid(Buffer.from(canonical(parsed)).equals(raw)); // duplicate keys, aliases, bad UTF-8
		return parsed;
	}
	throw new Error("Broker closed");
}

export function signedAuthority<C extends Caller>(host: BrokerHost<C>): Authority<C> {
	const key = host.verificationKey;
	requireValid(key.type === "public" && key.asymmetricKeyType === "ed25519");
	const scopes = Object.freeze(host.scopes.map((s) => Object.freeze({ ...s })));
	const { dashboard, operator, watcher } = host;
	return Object.freeze({
		dashboard,
		operator,
		watcher,
		scopes,
		async open(ctx: C, scope: Readonly<Scope>) {
			const p = ctx.principal;
			const person = p?.kind === "person" && p.signIn && `person:${p.person}` === operator;
			requireValid(person || (p?.kind === "worker" && `worker:${p.session}` === watcher));
			requireValid(scopes.some((s) => canonical(s) === canonical(scope)));
			const subject = person ? operator : watcher;
			const signInDigest = person && p?.signIn ? digest(p.signIn) : null;
			const call = async (method: string, route: Scope, payload: unknown) => {
				requireValid(canonical(route) === canonical(scope));
				const nonce = randomBytes(32).toString("hex");
				const body = canonical({ method, nonce, payload, protocol, scope });
				const requestDigest = digest(body);
				const start = Date.now();
				const abort = new AbortController();
				let stream: Duplex | undefined;
				let timer: ReturnType<typeof setTimeout> | undefined;
				const deadline = new Promise<never>((_, reject) => {
					timer = setTimeout(() => reject(new Error("Broker deadline")), timeout);
				});
				function verifyFrame(reply: Record<string, unknown>, phase: string) {
					const { signature, ...message } = reply;
					requireValid(typeof signature === "string" && /^[a-f0-9]{128}$/.test(signature));
					requireValid(verify(null, Buffer.from(canonical(message)), key, Buffer.from(signature, "hex")));
					const now = Date.now();
					const expires = message.expires;
					requireValid(typeof expires === "number" && now >= start && now < expires && expires <= start + timeout);
					const expected = {
						protocol,
						nonce,
						phase,
						scope,
						subject,
						signInDigest,
						isolated: true,
						singleton: true,
						expires,
						requestDigest,
						result: phase === "ready" ? null : message.result,
					};
					requireValid(canonical(message) === canonical(expected));
					return message.result;
				}
				async function run() {
					const channel = await host.claim(ctx, abort.signal);
					requireValid(channel);
					if (abort.signal.aborted) {
						channel.destroy();
						throw new Error("Expired");
					}
					stream = channel;
					const hello = canonical({ protocol, nonce, scope, requestDigest });
					verifyFrame(await frame(channel, hello), "ready");
					requireValid(!abort.signal.aborted);
					return verifyFrame(await frame(channel, body), "result");
				}
				try {
					return await Promise.race([run(), deadline]);
				} finally {
					clearTimeout(timer);
					abort.abort();
					stream?.destroy();
				}
			};
			return {
				subject,
				scope,
				isolated: true as const,
				singleton: true as const,
				readPolicy: (s: Scope) => call("readPolicy", s, null),
				setPolicy: (s: Scope, change: import("./delegation.ts").Change) => {
					requireValid(person);
					return call("setPolicy", s, change);
				},
				requestAction: (s: Scope, request: import("./delegation.ts").Request) => {
					requireValid(!person);
					return call("requestAction", s, request);
				},
				async mergeReadiness(s: Scope) {
					const result = await call("mergeReadiness", s, null);
					const ready = { standingPermission: true, reviewedLayerException: true, atomicRemoteHeadAndBase: true };
					requireValid(canonical(result) === canonical(ready));
					return ready;
				},
			};
		},
	});
}

import { expect, test } from "@playwright/test";
import { type ChildProcess, spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import {
	cpSync,
	mkdirSync,
	mkdtempSync,
	realpathSync,
	rmSync,
	symlinkSync,
} from "node:fs";
import {
	type IncomingHttpHeaders,
	type IncomingMessage,
	request as httpRequest,
} from "node:http";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Story 181-multi-host-auth: the built server behind a proxy that several addresses reach. No browser is used: the
// tests send the Host and x-forwarded-proto headers the proxy would send, and submit forms as a page without
// JavaScript does.
//
// The app is built from a copy of the frontend, because node-server.e2e.ts, which Playwright may run at the same time
// in another worker, builds in the frontend itself.

const FRONTEND = fileURLToPath(new URL("..", import.meta.url));

const ORIGINS = [
	"http://localhost",
	"http://192.168.1.20",
	"https://lang3s.example.com",
] as const;
const UNLISTED = "http://evil.example.com";
const JWT_ISSUER = "https://issuer.lang3s.test";

/** The settings of an install behind a proxy, reachable at each of ORIGINS. */
const BEHIND_PROXY = {
	ALLOWED_ORIGINS: ORIGINS.join(","),
	PROTOCOL_HEADER: "x-forwarded-proto",
	JWT_ISSUER,
};

const ADMIN = { email: "admin@example.com", password: "admin-password-123" };
const ADMIN_PASSPHRASE = `passphrase-${randomBytes(16).toString("hex")}`;

type Env = Record<string, string>;
type Reply = { status: number; headers: IncomingHttpHeaders; body: string };
type RequestOptions = { method?: string; headers?: Env; body?: string };

let root: string;
let app: string;
let running: { child: ChildProcess; exit: Promise<unknown> }[] = [];

function run(args: string[], cwd: string, env: Env) {
	let output = "";
	const child = spawn(process.execPath, args, {
		cwd,
		env,
		stdio: ["ignore", "pipe", "pipe"],
	});
	child.stdout.on("data", (chunk) => (output += chunk));
	child.stderr.on("data", (chunk) => (output += chunk));
	// "close" comes after the last output, unlike "exit".
	const exit = once(child, "close").then(([code]) => code as number | null);
	running.push({ child, exit });
	return { exit, output: () => output };
}

async function freePort(): Promise<number> {
	const server = createServer().listen(0, "127.0.0.1");
	await once(server, "listening");
	const address = server.address();
	server.close();
	await once(server, "close");
	if (address === null || typeof address === "string") {
		throw new Error("no free port");
	}
	return address.port;
}

type Server = {
	exit: Promise<number | null>;
	output: () => string;
	/** Sends a request for `origin` as the proxy forwards it. `fetch` cannot set the Host header. */
	open: (
		origin: string,
		route: string,
		options?: RequestOptions,
	) => Promise<IncomingMessage>;
	send: (
		origin: string,
		route: string,
		options?: RequestOptions,
	) => Promise<Reply>;
	/** True once the server answers, false if it exits instead. */
	started: () => Promise<boolean>;
};

/** Starts `node build` with a clean environment and a new auth database. */
async function serve(settings: Env): Promise<Server> {
	const port = await freePort();
	const { exit, output } = run(["build"], app, {
		NODE_ENV: "production",
		HOST: "127.0.0.1",
		PORT: String(port),
		PUBLIC_BACKEND_URL: "/api/py",
		REDIS_HOST: "redis.invalid",
		AUTH_DATABASE_URL: path.join(mkdtempSync(`${root}/data-`), "auth.db"),
		BETTER_AUTH_SECRET: randomBytes(32).toString("hex"),
		ADMIN_PASSPHRASE,
		...settings,
	});

	const open: Server["open"] = async (origin, route, options = {}) => {
		const { host, protocol } = new URL(origin);
		const request = httpRequest({
			host: "127.0.0.1",
			port,
			path: route,
			method: options.method ?? "GET",
			headers: {
				host,
				"x-forwarded-proto": protocol.slice(0, -1),
				...options.headers,
			},
			signal: AbortSignal.timeout(20_000),
		});
		request.end(options.body);
		const [response] = await once(request, "response");
		return response as IncomingMessage;
	};
	const send: Server["send"] = async (origin, route, options) => {
		const response = await open(origin, route, options);
		let body = "";
		response.setEncoding("utf8");
		for await (const chunk of response) body += chunk;
		return {
			status: response.statusCode ?? 0,
			headers: response.headers,
			body,
		};
	};
	return {
		exit,
		output,
		open,
		send,
		async started() {
			let exited = false;
			void exit.then(() => (exited = true));
			while (!exited) {
				try {
					await send(ORIGINS[0], "/api/auth/ok");
					return true;
				} catch {
					await sleep(50);
				}
			}
			return false;
		},
	};
}

/** The submission of a remote form on `page`, taken from the page's HTML as a browser without JavaScript would. */
async function formRequest(
	server: Server,
	origin: string,
	page: string,
	values: Env,
): Promise<{ route: string; options: RequestOptions; module: string }> {
	const { body: html } = await server.send(origin, page);
	const id = /action="\?\/remote=([^"/]+\/[^"/]+)"/.exec(html)?.[1];
	expect(id, `no remote form on ${page}: ${server.output()}`).toBeDefined();
	return {
		...remoteForm(origin, page, id!, values),
		module: id!.split("/")[0],
	};
}

function remoteForm(
	origin: string,
	page: string,
	id: string,
	values: Env,
	headers: Env = {},
) {
	const fields = Object.entries(values).map(([name, value]) => [
		`${name}/${id}`,
		value,
	]);
	return {
		route: `${page}?/remote=${id}`,
		options: {
			method: "POST",
			headers: {
				origin,
				accept: "text/html",
				"content-type": "application/x-www-form-urlencoded",
				...headers,
			},
			body: new URLSearchParams(fields).toString(),
		},
	};
}

function sessionCookie(reply: Reply): string | undefined {
	return reply.headers["set-cookie"]?.find((cookie) =>
		cookie.includes("session_token="),
	);
}

/** Starts a server and installs its admin at the first origin. */
async function serveInstalled(settings: Env): Promise<Server> {
	const server = await serve(settings);
	expect(await server.started(), server.output()).toBe(true);
	const { route, options } = await formRequest(
		server,
		ORIGINS[0],
		"/install",
		{ name: "Admin", ...ADMIN, passphrase: ADMIN_PASSPHRASE },
	);
	const installed = await server.send(ORIGINS[0], route, options);
	expect(installed.status, server.output()).toBe(303);
	return server;
}

/** Signs in with the form on /auth. */
async function signIn(server: Server, origin: string) {
	const form = await formRequest(server, origin, "/auth", ADMIN);
	const reply = await server.send(origin, form.route, form.options);
	expect(reply.status, server.output()).toBe(303);
	expect(reply.headers.location).toBe("/");
	const setCookie = sessionCookie(reply);
	expect(setCookie).toBeDefined();
	return {
		setCookie: setCookie!,
		cookie: setCookie!.split(";")[0],
		/** The id prefix of the remote functions in the module of the login form. */
		module: form.module,
	};
}

async function stopAll(): Promise<void> {
	const stopped = running;
	running = [];
	for (const { child } of stopped) child.kill("SIGKILL");
	await Promise.all(stopped.map(({ exit }) => exit));
}

test.beforeAll(async () => {
	test.setTimeout(240_000);
	root = realpathSync(mkdtempSync(path.join(tmpdir(), "lang3s-multi-host-")));
	app = path.join(root, "frontend");
	for (const name of [
		"src",
		"static",
		"package.json",
		"tsconfig.json",
		"vite.config.ts",
	]) {
		cpSync(path.join(FRONTEND, name), path.join(app, name), {
			recursive: true,
		});
	}
	symlinkSync(
		path.join(FRONTEND, "node_modules"),
		path.join(app, "node_modules"),
	);
	// LANG3S_ENV_DIR keeps Vite away from any .env.
	const envDir = path.join(root, "empty");
	mkdirSync(envDir);
	const { exit, output } = run(
		["node_modules/vite/bin/vite.js", "build"],
		app,
		{
			PATH: process.env.PATH ?? "",
			HOME: process.env.HOME ?? "",
			LANG3S_ENV_DIR: envDir,
		},
	);
	expect(await exit, output()).toBe(0);
});

test.beforeEach(() => {
	test.setTimeout(60_000);
});

test.afterEach(stopAll);

test.afterAll(async () => {
	await stopAll();
	rmSync(root, { recursive: true, force: true });
});

for (const origin of ORIGINS) {
	test(`sign-in, a form and sign-out work at ${origin} (criteria 1, 3)`, async () => {
		const server = await serveInstalled(BEHIND_PROXY);

		const { setCookie, cookie, module } = await signIn(server, origin);

		const secure = origin.startsWith("https:");
		expect(/;\s*Secure/i.test(setCookie)).toBe(secure);
		expect(cookie.startsWith("__Secure-")).toBe(secure);
		const home = await server.send(origin, "/", { headers: { cookie } });
		expect(home.status, server.output()).toBe(200);

		const form = remoteForm(
			origin,
			"/profile",
			`${module}/createApiKey`,
			{ name: "multi-host" },
			{ cookie },
		);
		const submitted = await server.send(origin, form.route, form.options);
		expect(submitted.status, server.output()).toBe(200);
		const keys = await server.send(origin, "/api/auth/api-key/list", {
			headers: { cookie },
		});
		expect(keys.body).toContain('"name":"multi-host"');

		// The command behind the "Log out" button, sent as SvelteKit's client sends it.
		const signedOut = await server.send(
			origin,
			`/_app/remote/${module}/logout`,
			{
				method: "POST",
				headers: { cookie, origin, "content-type": "application/json" },
				body: JSON.stringify({ payload: "", refreshes: [] }),
			},
		);
		expect(signedOut.status, signedOut.body).toBe(200);
		expect(sessionCookie(signedOut)).toMatch(/max-age=0/i);
		// Even a client that kept the cookie is signed out.
		const after = await server.send(origin, "/", { headers: { cookie } });
		expect(after.status).toBe(302);
		expect(after.headers.location).toBe("/auth");
	});
}

for (const [label, host, origin] of [
	["an unlisted address", UNLISTED, UNLISTED],
	["another site's page", ORIGINS[0], UNLISTED],
	["a page at another listed address", ORIGINS[0], ORIGINS[2]],
]) {
	test(`refuses a sign-in from ${label} and sets no cookie (criterion 2)`, async () => {
		const server = await serveInstalled(BEHIND_PROXY);
		const form = await formRequest(server, ORIGINS[0], "/auth", ADMIN);
		const headers = { ...form.options.headers, origin };

		const viaForm = await server.send(host, form.route, {
			...form.options,
			headers,
		});
		const viaApi = await server.send(host, "/api/auth/sign-in/email", {
			method: "POST",
			headers: { origin, "content-type": "application/json" },
			body: JSON.stringify(ADMIN),
		});

		for (const reply of [viaForm, viaApi]) {
			expect(reply.status, reply.body).toBe(403);
			expect(reply.headers["set-cookie"]).toBeUndefined();
		}
	});
}

test("JWTs have the same issuer and audience at every origin (criterion 4)", async () => {
	const server = await serveInstalled(BEHIND_PROXY);

	for (const origin of ORIGINS) {
		const { cookie } = await signIn(server, origin);
		const reply = await server.send(origin, "/api/auth/token", {
			headers: { cookie },
		});
		expect(reply.status, server.output()).toBe(200);
		const { token } = JSON.parse(reply.body) as { token: string };
		const claims = JSON.parse(
			Buffer.from(token.split(".")[1], "base64url").toString("utf8"),
		);
		expect(claims, origin).toMatchObject({
			iss: JWT_ISSUER,
			aud: JWT_ISSUER,
		});
	}
});

test("the backend reads the keys and checks API keys at an internal address (criterion 4)", async () => {
	const server = await serveInstalled(BEHIND_PROXY);
	const { cookie } = await signIn(server, ORIGINS[0]);
	const created = await server.send(ORIGINS[0], "/api/auth/api-key/create", {
		method: "POST",
		headers: {
			cookie,
			origin: ORIGINS[0],
			"content-type": "application/json",
		},
		body: JSON.stringify({ name: "backend" }),
	});
	const { key } = JSON.parse(created.body) as { key: string };
	const internal = "http://lang3s_frontend:3000";

	const jwks = await server.send(internal, "/api/auth/jwks");
	const verified = await server.send(internal, "/api/verify", {
		headers: { "lang3s-api-key": key },
	});

	expect(jwks.status, server.output()).toBe(200);
	expect(JSON.parse(jwks.body)).toHaveProperty("keys");
	expect(JSON.parse(verified.body)).toMatchObject({ valid: true });
});

test("wrong API keys are answered and limited per client address (story 187, criterion 6)", async () => {
	const systemKey = randomBytes(32).toString("hex");
	// A server of its own, so its limit is not shared with other tests.
	const server = await serve({
		...BEHIND_PROXY,
		ADDRESS_HEADER: "x-real-ip",
		SYSTEM_KEY: systemKey,
	});
	expect(await server.started(), server.output()).toBe(true);
	const verify = async (headers: Env) => {
		const reply = await server.send(ORIGINS[0], "/api/verify", {
			headers: { "lang3s-api-key": "wrong-key", ...headers },
		});
		return `${reply.status} ${reply.body}`;
	};
	const viaProxy = (client: string) => verify({ "x-real-ip": client });
	const viaBackend = (client: string) =>
		verify({
			"x-real-ip": "172.30.0.5",
			"x-lang3s-system-key": systemKey,
			"x-lang3s-client-ip": client,
		});

	const replies = await Promise.all(
		Array.from({ length: 100 }, () => viaProxy("203.0.113.1")),
	);

	expect([...new Set(replies)]).toEqual(['200 {"valid":false}']);
	for (const send of [viaProxy, viaBackend]) {
		expect(await send("203.0.113.1")).toBe('429 {"valid":false}');
		expect(await send("203.0.113.2")).toBe('200 {"valid":false}');
	}
});

test("live updates open at an origin that is not the first (criterion 7)", async () => {
	const server = await serveInstalled(BEHIND_PROXY);
	const { cookie } = await signIn(server, ORIGINS[2]);

	const stream = await server.open(ORIGINS[2], "/api/stream", {
		headers: { cookie },
	});

	expect(stream.statusCode, server.output()).toBe(200);
	expect(stream.headers["content-type"]).toContain("text/event-stream");
	const [chunk] = await once(stream, "data");
	expect(String(chunk)).toContain("connection:status");
	stream.destroy();
});

for (const [label, settings, named] of [
	[
		"ALLOWED_ORIGINS and ORIGIN",
		{ ...BEHIND_PROXY, ORIGIN: ORIGINS[0] },
		/\bORIGIN\b/,
	],
	[
		"ALLOWED_ORIGINS without PROTOCOL_HEADER",
		{ ALLOWED_ORIGINS: BEHIND_PROXY.ALLOWED_ORIGINS },
		/PROTOCOL_HEADER/,
	],
	[
		"an ALLOWED_ORIGINS entry that is not an origin",
		{ ...BEHIND_PROXY, ALLOWED_ORIGINS: "lang3s.example.com" },
		/ALLOWED_ORIGINS/,
	],
	["neither ALLOWED_ORIGINS nor ORIGIN", {}, /\bORIGIN\b/],
] as [string, Env, RegExp][]) {
	test(`does not start with ${label} (criteria 1, 6)`, async () => {
		const server = await serve(settings);

		expect(await server.started()).toBe(false);

		expect(await server.exit).toBeGreaterThan(0);
		expect(server.output()).toMatch(named);
	});
}

test("without a configured proxy, forwarded headers change nothing (criteria 3, 6)", async () => {
	const server = await serveInstalled({ ORIGIN: ORIGINS[0] });
	const form = await formRequest(server, ORIGINS[0], "/auth", ADMIN);

	const reply = await server.send(ORIGINS[0], form.route, {
		...form.options,
		headers: {
			...form.options.headers,
			"x-forwarded-proto": "https",
			"x-forwarded-host": "evil.example.com",
		},
	});

	expect(reply.status, server.output()).toBe(303);
	expect(sessionCookie(reply)).toMatch(/^better-auth\.session_token=/);
	expect(sessionCookie(reply)).not.toMatch(/;\s*Secure/i);
});

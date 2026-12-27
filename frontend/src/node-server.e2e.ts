import { expect, test } from "@playwright/test";
import Database from "better-sqlite3";
import { type ChildProcess, spawn } from "node:child_process";
import { createHash, createHmac, randomBytes } from "node:crypto";
import { once } from "node:events";
import {
	cpSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Story 180-frontend-node-server: the built server, run with plain `node` as an operator would. No browser is used.
//
// Two builds are needed: one with no settings at all (criterion 5), which every server test runs, and one with marker
// secrets, to see that they are not written into the output (criterion 4). Neither can stand in for the other.
//
// These tests assume that /run/secrets does not exist on this machine. Reading from it is covered by unit tests.

const FRONTEND = fileURLToPath(new URL("..", import.meta.url));
const BUILD = path.join(FRONTEND, "build");
const BUILD_TIMEOUT = 240_000;

const SECRETS = {
	BETTER_AUTH_SECRET: `marker-auth-${randomBytes(16).toString("hex")}`,
	ADMIN_PASSPHRASE: `marker-passphrase-${randomBytes(16).toString("hex")}`,
	SYSTEM_KEY: `marker-system-${randomBytes(16).toString("hex")}`,
};

type Env = Record<string, string>;
type Exit = { code: number | null; signal: NodeJS.Signals | null };
type Running = {
	child: ChildProcess;
	output: () => string;
	exit: Promise<Exit>;
};

/** Everything the suite writes outside `build/`. */
let root: string;
/** The build with a node_modules that holds only the packages in `dependencies`. */
let app: string;
let dir: string;
let running: Running[] = [];

function run(args: string[], cwd: string, env: Env): Running {
	let output = "";
	const child = spawn(process.execPath, args, {
		cwd,
		env,
		stdio: ["ignore", "pipe", "pipe"],
	});
	child.stdout.on("data", (chunk) => (output += chunk));
	child.stderr.on("data", (chunk) => (output += chunk));
	// "close" comes after the last output, unlike "exit".
	const exit = once(child, "close").then(([code, signal]) => ({
		code,
		signal,
	}));
	const result = { child, output: () => output, exit };
	running.push(result);
	return result;
}

/** `vite build` with only the given settings: LANG3S_ENV_DIR keeps Vite away from the repo's .env. */
async function build(settings: Env = {}): Promise<string> {
	const envDir = path.join(root, "empty");
	mkdirSync(envDir, { recursive: true });
	rmSync(BUILD, { recursive: true, force: true });
	const { exit, output } = run(
		["node_modules/vite/bin/vite.js", "build"],
		FRONTEND,
		{
			PATH: process.env.PATH ?? "",
			HOME: process.env.HOME ?? "",
			LANG3S_ENV_DIR: envDir,
			...settings,
		},
	);
	const { code } = await exit;
	expect(code, output()).toBe(0);
	return output();
}

/** Copies the build next to production dependencies only, so an import of a development dependency fails. */
function installApp(): void {
	app = path.join(root, "app");
	cpSync(BUILD, path.join(app, "build"), { recursive: true });
	const manifest = path.join(FRONTEND, "package.json");
	cpSync(manifest, path.join(app, "package.json"));
	const { dependencies } = JSON.parse(readFileSync(manifest, "utf8")) as {
		dependencies: Env;
	};
	for (const name of Object.keys(dependencies)) {
		const link = path.join(app, "node_modules", name);
		mkdirSync(path.dirname(link), { recursive: true });
		symlinkSync(path.join(FRONTEND, "node_modules", name), link);
	}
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

type Server = Running & {
	get: (route: string, headers?: Env) => Promise<Response>;
	/** The first response of the server, or undefined if it exits without giving one. */
	firstResponse: () => Promise<Response | undefined>;
	/** Sends SIGTERM and waits, for at most 10 seconds, until the process is gone. */
	terminate: () => Promise<Exit | "still running">;
};

/** Starts `node build` with a clean environment. A setting given as undefined is left out. */
async function serve(
	settings: Record<string, string | undefined> = {},
): Promise<Server> {
	const port = await freePort();
	const env: Record<string, string | undefined> = {
		NODE_ENV: "production",
		HOST: "127.0.0.1",
		PORT: String(port),
		ORIGIN: `http://localhost:${port}`,
		PUBLIC_BACKEND_URL: "http://backend.invalid",
		REDIS_HOST: "redis.invalid",
		AUTH_DATABASE_URL: path.join(dir, "auth.db"),
		...SECRETS,
		...settings,
	};
	const server = run(
		["build"],
		app,
		Object.fromEntries(
			Object.entries(env).filter(
				(entry): entry is [string, string] => entry[1] !== undefined,
			),
		),
	);
	const get = (route: string, headers: Env = {}) =>
		fetch(`http://127.0.0.1:${port}${route}`, {
			headers,
			redirect: "manual",
			signal: AbortSignal.timeout(20_000),
		});
	return {
		...server,
		get,
		async firstResponse() {
			let exited = false;
			void server.exit.then(() => (exited = true));
			while (!exited) {
				try {
					return await get("/");
				} catch {
					await sleep(50);
				}
			}
			return undefined;
		},
		async terminate() {
			server.child.kill("SIGTERM");
			return Promise.race([
				server.exit,
				sleep(10_000, "still running" as const, { ref: false }),
			]);
		},
	};
}

function withDb<T>(use: (db: Database.Database) => T): T {
	const db = new Database(path.join(dir, "auth.db"));
	try {
		return use(db);
	} finally {
		db.close();
	}
}

// better-auth refuses keys shorter than the ones it issues (64 characters).
const API_KEY = `lang3s-api-key-${randomBytes(32).toString("hex")}`;
const SESSION_TOKEN = "node-server-session-token";
const COOKIE = `better-auth.session_token=${encodeURIComponent(
	`${SESSION_TOKEN}.${createHmac("sha256", SECRETS.BETTER_AUTH_SECRET)
		.update(SESSION_TOKEN)
		.digest("base64")}`,
)}`;

/** Adds a user with a session (see COOKIE) and an API key (see API_KEY) to the migrated database. */
function seedUser(): void {
	const now = new Date().toISOString();
	const tomorrow = new Date(Date.now() + 86_400_000).toISOString();
	const keyHash = createHash("sha256").update(API_KEY).digest("base64url");
	withDb((db) => {
		db.prepare(
			"INSERT INTO user (id, name, email, emailVerified, createdAt, updatedAt, role) VALUES ('u1', 'Ada', 'ada@example.com', 1, ?, ?, 'admin')",
		).run(now, now);
		db.prepare(
			"INSERT INTO session (id, expiresAt, token, createdAt, updatedAt, userId) VALUES ('s1', ?, ?, ?, ?, 'u1')",
		).run(tomorrow, SESSION_TOKEN, now, now);
		db.prepare(
			"INSERT INTO apikey (id, configId, name, referenceId, key, enabled, rateLimitEnabled, requestCount, createdAt, updatedAt) VALUES ('k1', 'default', 'ci', 'u1', ?, 1, 0, 0, ?, ?)",
		).run(keyHash, now, now);
	});
}

function expectNoSecrets(text: string, where: string): void {
	for (const [name, value] of Object.entries(SECRETS)) {
		expect(text.includes(value), `${name} is in ${where}`).toBe(false);
	}
}

/** Kills whatever a test left running, and returns all the output. */
async function stopAll(): Promise<string> {
	const stopped = running;
	running = [];
	for (const { child } of stopped) child.kill("SIGKILL");
	await Promise.all(stopped.map(({ exit }) => exit));
	return stopped.map(({ output }) => output()).join("\n");
}

test.beforeAll(async () => {
	test.setTimeout(BUILD_TIMEOUT);
	root = mkdtempSync(path.join(tmpdir(), "lang3s-node-server-"));
	await build();
	installApp();
	running = [];
});

test.beforeEach(() => {
	test.setTimeout(60_000);
	dir = mkdtempSync(path.join(root, "data-"));
});

test.afterEach(async () => {
	expectNoSecrets(await stopAll(), "the output of a server or build");
});

test.afterAll(async () => {
	await stopAll();
	rmSync(root, { recursive: true, force: true });
});

test("starts with production dependencies on a new auth database (criteria 1, 5, 6)", async () => {
	const server = await serve();

	const response = await server.firstResponse();

	// The redirect needs the user table, so the database was ready before the first request.
	expect(response?.status, server.output()).toBe(302);
	expect(response?.headers.get("location")).toBe("/install");
	const install = await server.get("/install");
	expect(install.status, server.output()).toBe(200);
	expect(await install.text()).toContain("<html");
});

test("migrates an older auth database and keeps its user, session and API key (criterion 6)", async () => {
	const first = await serve();
	expect((await first.firstResponse())?.status, first.output()).toBe(302);
	expect(await first.terminate()).toEqual({ code: 0, signal: null });
	seedUser();
	withDb((db) =>
		db.exec("DROP TABLE jwks; ALTER TABLE user DROP COLUMN banReason;"),
	);

	const second = await serve();
	expect((await second.firstResponse())?.status, second.output()).toBe(302);

	const session = await second.get("/api/auth/get-session", {
		cookie: COOKIE,
	});
	expect(await session.json()).toMatchObject({
		session: { id: "s1" },
		user: { id: "u1", email: "ada@example.com", banReason: null },
	});
	const verified = await second.get("/api/verify", {
		"lang3s-api-key": API_KEY,
	});
	expect(await verified.json()).toMatchObject({
		valid: true,
		id: "u1",
		role: "admin",
	});
	// Issuing a token writes a key to the re-created jwks table.
	const token = await second.get("/api/auth/token", { cookie: COOKIE });
	expect(token.status, second.output()).toBe(200);
});

test("exits with an error when BETTER_AUTH_SECRET is missing (criterion 3)", async () => {
	const server = await serve({ BETTER_AUTH_SECRET: undefined });

	expect(await server.firstResponse()).toBeUndefined();

	expect((await server.exit).code).toBeGreaterThan(0);
	expect(server.output()).toContain("BETTER_AUTH_SECRET");
	expect(server.output()).toContain("/run/secrets");
});

test("exits without serving when the auth database cannot be migrated (criterion 7)", async () => {
	writeFileSync(path.join(dir, "auth.db"), "not a database ".repeat(100));
	const server = await serve();

	expect(await server.firstResponse()).toBeUndefined();

	expect((await server.exit).code).toBeGreaterThan(0);
	expect(server.output()).toMatch(/auth database/i);
});

test("SIGTERM ends an open /api/stream and exits within 10 seconds (criterion 8)", async () => {
	const server = await serve();
	expect((await server.firstResponse())?.status, server.output()).toBe(302);
	seedUser();
	const stream = await server.get("/api/stream", { cookie: COOKIE });
	expect(stream.status, server.output()).toBe(200);
	const reader = stream.body!.getReader();
	const { value } = await reader.read();
	expect(new TextDecoder().decode(value)).toContain("connection:status");
	// Heartbeats may still arrive, so read until the stream ends.
	const ended = (async () => {
		while (!(await reader.read()).done);
		return true;
	})();

	expect(await server.terminate()).toEqual({ code: 0, signal: null });
	expect(await ended).toBe(true);
});

test("a build with secrets in its environment does not contain them (criterion 4)", async () => {
	test.setTimeout(BUILD_TIMEOUT);
	expectNoSecrets(await build(SECRETS), "the build log");

	const files = readdirSync(BUILD, { recursive: true, withFileTypes: true })
		.filter((entry) => entry.isFile())
		.map((entry) => path.join(entry.parentPath, entry.name));
	expect(files.length).toBeGreaterThan(0);
	for (const file of files) {
		expectNoSecrets(readFileSync(file, "latin1"), file);
	}
});

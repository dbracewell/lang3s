import Database from "better-sqlite3";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import {
	afterEach,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";

// Story 180-frontend-node-server, criteria 6 and 7: `migrateAuthDatabase` creates or migrates the database of the
// real `auth` options, keeps existing rows, and rejects when the database cannot be migrated.

const env = vi.hoisted(() => ({ file: "" }));

vi.mock("$app/env/private", () => ({
	get AUTH_DATABASE_URL() {
		return env.file;
	},
	BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
	ORIGIN: "http://localhost:5173",
	ALLOWED_ORIGINS: undefined,
	JWT_ISSUER: undefined,
	ADDRESS_HEADER: undefined,
}));

vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

const TABLES = ["account", "apikey", "jwks", "session", "user", "verification"];

let dir: string;

/** Runs the migration as a newly started server would, on its own database connection. */
async function migrate(): Promise<void> {
	vi.resetModules();
	const { db } = await import("#lib/server/auth.ts");
	try {
		const { migrateAuthDatabase } =
			await import("#lib/server/auth-migrate.ts");
		await migrateAuthDatabase();
	} finally {
		db.close();
	}
}

function withDb<T>(run: (db: Database.Database) => T): T {
	const db = new Database(env.file);
	try {
		return run(db);
	} finally {
		db.close();
	}
}

const tables = () =>
	withDb((db) =>
		db
			.prepare(
				"SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name",
			)
			.pluck()
			.all(),
	);

const rows = () =>
	withDb((db) =>
		["user", "session", "apikey"].map((table) =>
			db.prepare(`SELECT * FROM "${table}"`).all(),
		),
	);

// The first import loads better-auth and better-sqlite3, which can take over 5s on a busy machine.
beforeAll(async () => {
	env.file = ":memory:";
	await import("#lib/server/auth.ts");
}, 60_000);

beforeEach(() => {
	dir = mkdtempSync(path.join(tmpdir(), "lang3s-auth-migrate-"));
	env.file = path.join(dir, "auth.db");
});

afterEach(() => {
	rmSync(dir, { recursive: true, force: true });
});

describe("migrateAuthDatabase", () => {
	it("creates every table in a new database", async () => {
		await migrate();
		expect(tables()).toEqual(TABLES);
	});

	it("adds what an older database lacks and keeps its users, sessions and API keys", async () => {
		await migrate();
		withDb((db) => {
			const now = new Date().toISOString();
			db.prepare(
				"INSERT INTO user (id, name, email, emailVerified, createdAt, updatedAt, role) VALUES ('u1', 'Ada', 'ada@example.com', 1, ?, ?, 'admin')",
			).run(now, now);
			db.prepare(
				"INSERT INTO session (id, expiresAt, token, createdAt, updatedAt, userId) VALUES ('s1', ?, 'token', ?, ?, 'u1')",
			).run(now, now, now);
			db.prepare(
				"INSERT INTO apikey (id, configId, name, referenceId, key, enabled, createdAt, updatedAt) VALUES ('k1', 'default', 'ci', 'u1', 'hash', 1, ?, ?)",
			).run(now, now);
			db.exec("DROP TABLE jwks; ALTER TABLE user DROP COLUMN banReason;");
		});
		const [users, sessions, apiKeys] = rows();
		expect([users, sessions, apiKeys].map((r) => r.length)).toEqual([
			1, 1, 1,
		]);

		await migrate();

		expect(tables()).toEqual(TABLES);
		expect(rows()).toEqual([
			[{ ...(users[0] as object), banReason: null }],
			sessions,
			apiKeys,
		]);
	});

	it("rejects when the file is not a database", async () => {
		writeFileSync(env.file, "not a database ".repeat(100));
		await expect(migrate()).rejects.toThrow("file is not a database");
	});
});

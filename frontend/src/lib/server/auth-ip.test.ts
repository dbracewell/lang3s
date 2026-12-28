import { rmSync } from "node:fs";
import {
	afterAll,
	afterEach,
	beforeAll,
	describe,
	expect,
	it,
	vi,
} from "vitest";

// Story 044-rate-limit-client-keying, criterion 4: better-auth's own client IP detection (`advanced.ipAddress`)
// trusts the same proxy header SvelteKit's adapter-node uses for `getClientAddress()` (`ADDRESS_HEADER`), and
// with no `ADDRESS_HEADER` it trusts no header at all, rather than better-auth's default `x-forwarded-for`, which
// any client can set.
//
// `auth.ts` reads `ADDRESS_HEADER` when it is first imported, so each test sets the env value, resets the module
// registry and imports a fresh copy.

const env = vi.hoisted(() => ({
	ADDRESS_HEADER: undefined as string | undefined,
	/** Every temporary directory the env mock created, removed in `afterAll`. */
	tempDirs: [] as string[],
	/** The SQLite handle of each freshly imported `auth.ts`, closed in `afterEach`. */
	dbs: [] as { close(): void }[],
}));

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-auth-ip-"));
	env.tempDirs.push(dir);
	return {
		AUTH_DATABASE_URL: join(dir, "auth.db"),
		BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
		ORIGIN: "http://localhost:5173",
		ALLOWED_ORIGINS: undefined,
		JWT_ISSUER: undefined,
		ADMIN_PASSPHRASE: "correct-horse-battery-staple",
		SYSTEM_KEY: "",
		get ADDRESS_HEADER() {
			return env.ADDRESS_HEADER;
		},
	};
});

vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

type IpAddressOptions = {
	ipAddressHeaders?: unknown;
	disableIpTracking?: unknown;
};

async function ipAddressOptions(
	addressHeader: string | undefined,
): Promise<IpAddressOptions | undefined> {
	env.ADDRESS_HEADER = addressHeader;
	vi.resetModules();
	const { auth, db } = await import("#lib/server/auth.ts");
	env.dbs.push(db);
	const advanced = auth.options.advanced as
		{ ipAddress?: IpAddressOptions } | undefined;
	return advanced?.ipAddress;
}

// The first import loads better-auth and better-sqlite3, which can take over 5s on a busy machine, so it runs here
// and not inside a test's time limit.
beforeAll(() => ipAddressOptions(undefined), 60_000);

afterEach(() => {
	env.ADDRESS_HEADER = undefined;
	for (const db of env.dbs.splice(0)) db.close();
});

afterAll(() => {
	for (const dir of env.tempDirs.splice(0)) {
		rmSync(dir, { recursive: true, force: true });
	}
});

describe("criterion 4: better-auth trusts only the configured proxy header", () => {
	it("trusts no IP header when ADDRESS_HEADER is unset", async () => {
		const ipAddress = await ipAddressOptions(undefined);
		// An explicit empty list: leaving it out would fall back to better-auth's default ["x-forwarded-for"].
		expect(ipAddress?.ipAddressHeaders).toEqual([]);
	});

	it("trusts no IP header when ADDRESS_HEADER is empty", async () => {
		const ipAddress = await ipAddressOptions("");
		expect(ipAddress?.ipAddressHeaders).toEqual([]);
	});

	it("trusts no IP header when ADDRESS_HEADER is whitespace only", async () => {
		const ipAddress = await ipAddressOptions("   ");
		expect(ipAddress?.ipAddressHeaders).toEqual([]);
	});

	it("never trusts a raw x-forwarded-for by default", async () => {
		const ipAddress = await ipAddressOptions(undefined);
		expect(Array.isArray(ipAddress?.ipAddressHeaders)).toBe(true);
		expect(ipAddress?.ipAddressHeaders).not.toContain("x-forwarded-for");
	});

	it("trusts exactly the ADDRESS_HEADER header when it is set", async () => {
		const ipAddress = await ipAddressOptions("x-forwarded-for");
		expect(ipAddress?.ipAddressHeaders).toEqual(["x-forwarded-for"]);
	});

	it("uses another configured proxy header, such as cf-connecting-ip", async () => {
		const ipAddress = await ipAddressOptions("cf-connecting-ip");
		expect(ipAddress?.ipAddressHeaders).toEqual(["cf-connecting-ip"]);
	});

	it("lowercases ADDRESS_HEADER, matching how adapter-node reads it", async () => {
		const ipAddress = await ipAddressOptions("X-Real-IP");
		expect(ipAddress?.ipAddressHeaders).toEqual(["x-real-ip"]);
	});

	it("trims a padded ADDRESS_HEADER before lowercasing it", async () => {
		const ipAddress = await ipAddressOptions(" X-Real-IP ");
		expect(ipAddress?.ipAddressHeaders).toEqual(["x-real-ip"]);
	});

	it.each([undefined, "", "x-forwarded-for"])(
		"keeps IP tracking on (ADDRESS_HEADER=%s)",
		async (addressHeader) => {
			const ipAddress = await ipAddressOptions(addressHeader);
			expect(ipAddress?.disableIpTracking).not.toBe(true);
		},
	);
});

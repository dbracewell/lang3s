import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import {
	afterAll,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";

const state = vi.hoisted(() => ({
	dev: false,
	building: false,
	secretsDir: "",
}));

vi.mock("$app/env", () => ({
	get dev() {
		return state.dev;
	},
	get building() {
		return state.building;
	},
}));

// The real `secretValue`, reading a temporary directory instead of /run/secrets.
vi.mock("./file-secrets.ts", async (importOriginal) => {
	const actual = await importOriginal<{
		secretValue: (
			name: string,
			value: string | undefined,
			dir?: string,
		) => string | undefined;
	}>();
	return {
		...actual,
		secretValue: (name: string, value: string | undefined) =>
			actual.secretValue(name, value, state.secretsDir),
	};
});

type Result = { value?: unknown; issues?: readonly { message: string }[] };
type Schema = {
	"~standard": { validate: (value: string | undefined) => Result };
};

const MODES = {
	production: { dev: false, building: false },
	dev: { dev: true, building: false },
	building: { dev: false, building: true },
};
type Mode = keyof typeof MODES;

/** Validates one variable as SvelteKit does: with no schema, an unset variable is an issue. */
async function validate(
	name: string,
	input: string | undefined,
	mode: Mode = "production",
): Promise<Result> {
	Object.assign(state, MODES[mode]);
	vi.resetModules();
	const { variables } = await import("./env.ts");
	const config = (
		variables as unknown as Record<string, { schema?: Schema }>
	)[name];
	if (config.schema) return config.schema["~standard"].validate(input);
	return input === undefined
		? { issues: [{ message: "Value is missing." }] }
		: { value: input };
}

beforeAll(() => {
	state.secretsDir = mkdtempSync(path.join(tmpdir(), "lang3s-env-"));
});

beforeEach(() => {
	Object.assign(state, MODES.production);
	// ORIGIN is optional when this is set, so an inherited value must not reach the tests.
	vi.stubEnv("ALLOWED_ORIGINS", undefined);
});

afterAll(() => {
	vi.unstubAllEnvs();
	rmSync(state.secretsDir, { recursive: true, force: true });
});

describe("src/env.ts runtime schema validation", () => {
	it.each([
		["REDIS_HOST", undefined, "localhost"],
		["REDIS_HOST", "", "localhost"],
		["REDIS_HOST", "redis.prod", "redis.prod"],
		["EVENTS_CHANNEL", undefined, "lang3s-events"],
		["EVENTS_CHANNEL", "", "lang3s-events"],
		["EVENTS_CHANNEL", "custom-events", "custom-events"],
		["ADDRESS_HEADER", undefined, undefined],
		["ADDRESS_HEADER", "x-real-ip", "x-real-ip"],
		["ALLOWED_ORIGINS", undefined, undefined],
		["ALLOWED_ORIGINS", "http://localhost", "http://localhost"],
		["JWT_ISSUER", undefined, undefined],
		["JWT_ISSUER", "lang3s", "lang3s"],
	])("%s set to %j is %j", async (name, input, value) => {
		expect(await validate(name, input)).toEqual({ value });
	});

	// Story 180-frontend-node-server, criterion 2.
	describe.each(["BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY"])(
		"%s with a secret file",
		(name) => {
			beforeAll(() => {
				writeFileSync(
					path.join(state.secretsDir, name),
					`file-${name}\n`,
				);
			});
			afterAll(() => {
				rmSync(path.join(state.secretsDir, name));
			});

			it.each([
				["the file when unset", undefined, `file-${name}`],
				["the file when empty", "", `file-${name}`],
				["the environment when set", "from-env", "from-env"],
			])("uses %s", async (_label, input, value) => {
				expect(await validate(name, input)).toEqual({ value });
			});
		},
	);

	// Story 180, criterion 3.
	it.each([undefined, ""])(
		"rejects BETTER_AUTH_SECRET %j in production, naming it and /run/secrets",
		async (input) => {
			const { issues } = await validate("BETTER_AUTH_SECRET", input);
			expect(issues).toHaveLength(1);
			expect(issues![0].message).toContain("BETTER_AUTH_SECRET");
			expect(issues![0].message).toContain("/run/secrets");
		},
	);

	// Story 180, criterion 5: only BETTER_AUTH_SECRET is required, and only in production.
	it.each<[string, Mode]>([
		["BETTER_AUTH_SECRET", "dev"],
		["BETTER_AUTH_SECRET", "building"],
		["ADMIN_PASSPHRASE", "production"],
		["ADMIN_PASSPHRASE", "building"],
		["SYSTEM_KEY", "production"],
		["SYSTEM_KEY", "building"],
	])("accepts a missing %s in %s", async (name, mode) => {
		expect((await validate(name, undefined, mode)).issues).toBeUndefined();
	});

	// Story 181-multi-host-auth, criterion 1.
	it("accepts a missing ORIGIN when ALLOWED_ORIGINS is set", async () => {
		vi.stubEnv("ALLOWED_ORIGINS", "http://localhost");
		expect((await validate("ORIGIN", undefined)).issues).toBeUndefined();
	});

	describe.each(["AUTH_DATABASE_URL", "ORIGIN", "PUBLIC_BACKEND_URL"])(
		"%s",
		(name) => {
			it.each<[Mode, boolean]>([
				["production", true],
				["dev", true],
				["building", false],
			])("when missing in %s: rejected is %s", async (mode, rejected) => {
				const { issues } = await validate(name, undefined, mode);
				expect((issues ?? []).length > 0).toBe(rejected);
			});

			it("keeps its value", async () => {
				expect(await validate(name, "some-value")).toEqual({
					value: "some-value",
				});
			});
		},
	);
});

import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { describe, expect, it } from "vitest";
import { variables } from "./env.ts";

// Story 003-frontend-env-example: .env.example must document every variable
// that src/env.ts requires.
// Story 006-unified-env-file, criterion 1: the file now lives at the repo root
// (shared with the backend), so it also assigns the backend's DATABASE_URL,
// AUTH_URL, and CORS_ALLOWED_ORIGINS, and frontend/.env.example is deleted.

// Story 017-mutate-gate-edge-cases, criterion 1: inside Stryker's sandbox (frontend/.stryker-tmp/sandbox-*/),
// "../.." from this file is frontend/.stryker-tmp/, not the repo root. scripts/mutate.sh exports the absolute
// repo root as LANG3S_ENV_DIR before it runs Stryker, so prefer it when set and non-empty.
const REPO_ROOT_URL = process.env.LANG3S_ENV_DIR
	? pathToFileURL(path.resolve(process.env.LANG3S_ENV_DIR) + path.sep)
	: new URL("../..", import.meta.url);
const ENV_EXAMPLE_URL = new URL(".env.example", REPO_ROOT_URL);
const OLD_FRONTEND_ENV_EXAMPLE_URL = new URL(
	"../.env.example",
	import.meta.url,
);

/** Backend settings the root file assigns in addition to the env.ts variables. */
const BACKEND_KEYS = ["DATABASE_URL", "AUTH_URL", "CORS_ALLOWED_ORIGINS"];

const ASSIGNMENT = /^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$/;
const COMMENT = /^\s*#/;

type Assignment = {
	name: string;
	value: string;
	line: number;
	/** Text of the contiguous `#` comment lines directly above, top to bottom. */
	comments: string[];
};

function parseEnvExample(text: string): Assignment[] {
	const lines = text.split(/\r?\n/);
	const assignments: Assignment[] = [];
	lines.forEach((raw, index) => {
		const match = ASSIGNMENT.exec(raw);
		if (!match) return;
		const comments: string[] = [];
		for (let i = index - 1; i >= 0 && COMMENT.test(lines[i]); i--) {
			comments.unshift(lines[i].replace(COMMENT, "").trim());
		}
		assignments.push({
			name: match[1],
			value: match[2].trim(),
			line: index + 1,
			comments,
		});
	});
	return assignments;
}

/** Returns one human-readable problem per missing, extra, or duplicated key. */
function keyProblems(expected: string[], assignments: Assignment[]): string[] {
	const counts = new Map<string, number>();
	for (const { name } of assignments) {
		counts.set(name, (counts.get(name) ?? 0) + 1);
	}
	const problems: string[] = [];
	for (const key of expected) {
		if (!counts.has(key)) problems.push(`missing key: ${key}`);
	}
	for (const [name, count] of counts) {
		if (!expected.includes(name)) problems.push(`extra key: ${name}`);
		if (count > 1)
			problems.push(`duplicate key: ${name} (assigned ${count} times)`);
	}
	return problems;
}

function readEnvExample(): Assignment[] {
	return parseEnvExample(readFileSync(ENV_EXAMPLE_URL, "utf8"));
}

function find(assignments: Assignment[], name: string): Assignment {
	const found = assignments.find((a) => a.name === name);
	expect(found, `${name} is not assigned in .env.example`).toBeDefined();
	return found as Assignment;
}

const FRONTEND_KEYS = Object.keys(variables);
const EXPECTED_KEYS = [...FRONTEND_KEYS, ...BACKEND_KEYS];

describe("env-example checker (criterion 5: names each missing, extra, and duplicate key)", () => {
	it("reports each missing key by name", () => {
		const parsed = parseEnvExample("# a\nA=1\n");
		expect(keyProblems(["A", "B", "C"], parsed)).toEqual([
			"missing key: B",
			"missing key: C",
		]);
	});

	it("reports each extra key by name", () => {
		const parsed = parseEnvExample("A=1\nX=2\nY=3\n");
		expect(keyProblems(["A"], parsed)).toEqual([
			"extra key: X",
			"extra key: Y",
		]);
	});

	it("reports each key assigned more than once", () => {
		const parsed = parseEnvExample("A=1\nB=2\nA=3\n");
		expect(keyProblems(["A", "B"], parsed)).toEqual([
			"duplicate key: A (assigned 2 times)",
		]);
	});

	it("reports nothing when the file matches exactly", () => {
		const parsed = parseEnvExample("# a\nA=1\n# b\nB=\n");
		expect(keyProblems(["A", "B"], parsed)).toEqual([]);
	});

	it("ignores commented-out assignments and blank lines", () => {
		const parsed = parseEnvExample("# A=1\n\n#B=2\nC=3\n");
		expect(parsed.map((a) => a.name)).toEqual(["C"]);
	});

	it("collects only the contiguous comment lines directly above an assignment", () => {
		const parsed = parseEnvExample("# far\n\n# one\n# two\nA=1\nB=2\n");
		expect(parsed[0].comments).toEqual(["one", "two"]);
		expect(parsed[1].comments).toEqual([]);
	});
});

describe("root .env.example (story 006, criterion 1)", () => {
	it("story 006 criterion 1: exists at the repo root", () => {
		expect(existsSync(ENV_EXAMPLE_URL)).toBe(true);
	});

	it("story 006 criterion 1: frontend/.env.example has been deleted", () => {
		expect(existsSync(OLD_FRONTEND_ENV_EXAMPLE_URL)).toBe(false);
	});

	it("story 006 criterion 1: has exactly one NAME= line per key of `variables` plus DATABASE_URL, AUTH_URL, and CORS_ALLOWED_ORIGINS, and no others", () => {
		// Guard: the story names PUBLIC_BACKEND_URL as one of the env.ts keys.
		expect(FRONTEND_KEYS).toContain("PUBLIC_BACKEND_URL");
		const problems = keyProblems(EXPECTED_KEYS, readEnvExample());
		expect(problems, problems.join("; ")).toEqual([]);
	});

	it.each(BACKEND_KEYS)(
		"story 006 criterion 1: assigns the backend's %s",
		(name) => {
			const names = readEnvExample().map((a) => a.name);
			expect(names).toContain(name);
		},
	);

	it("criterion 1: assigns PUBLIC_BACKEND_URL", () => {
		const names = readEnvExample().map((a) => a.name);
		expect(names).toContain("PUBLIC_BACKEND_URL");
	});

	it("criterion 2: every assignment is directly preceded by a non-empty # comment", () => {
		const undocumented = readEnvExample()
			.filter((a) => !a.comments.some((c) => c.length > 0))
			.map((a) => `${a.name} (line ${a.line})`);
		expect(
			undocumented,
			`assignments with no comment directly above: ${undocumented.join(", ")}`,
		).toEqual([]);
	});

	it.each([
		["AUTH_DATABASE_URL", "local.db"],
		["ORIGIN", "http://localhost:5173"],
		["PUBLIC_BACKEND_URL", "http://localhost:23000"],
		["REDIS_HOST", "localhost"],
		["EVENTS_CHANNEL", "lang3s-events"],
	])(
		"criterion 3: non-secret %s has local-development value %s",
		(name, value) => {
			expect(find(readEnvExample(), name).value).toBe(value);
		},
	);

	it("validates REDIS_HOST and EVENTS_CHANNEL default fallbacks and explicit values", () => {
		const validate = (
			name: "REDIS_HOST" | "EVENTS_CHANNEL",
			input: string | undefined,
		) => {
			const schema = variables[name].schema;
			expect(schema).toBeDefined();
			return schema!["~standard"].validate(input);
		};

		expect(validate("REDIS_HOST", undefined)).toEqual({
			value: "localhost",
		});
		expect(validate("REDIS_HOST", "")).toEqual({ value: "localhost" });
		expect(validate("REDIS_HOST", "redis.prod")).toEqual({
			value: "redis.prod",
		});

		expect(validate("EVENTS_CHANNEL", undefined)).toEqual({
			value: "lang3s-events",
		});
		expect(validate("EVENTS_CHANNEL", "")).toEqual({
			value: "lang3s-events",
		});
		expect(validate("EVENTS_CHANNEL", "custom-events")).toEqual({
			value: "custom-events",
		});
	});

	it.each(["BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE"])(
		'criterion 4: secret %s is empty (NAME="")',
		(name) => {
			expect(find(readEnvExample(), name).value).toBe('""');
		},
	);

	it.each(["BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE"])(
		"criterion 4: the comment directly above %s says to generate it with `openssl rand -hex 32`",
		(name) => {
			const { comments } = find(readEnvExample(), name);
			expect(comments.join("\n")).toContain("openssl rand -hex 32");
		},
	);
});

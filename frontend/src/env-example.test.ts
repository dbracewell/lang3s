import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { variables } from "./env.ts";

// Story 003-frontend-env-example: frontend/.env.example must document every
// variable that src/env.ts requires.

const ENV_EXAMPLE_URL = new URL("../.env.example", import.meta.url);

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

const EXPECTED_KEYS = Object.keys(variables);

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

describe("frontend/.env.example", () => {
	it("criterion 1/5: has exactly one NAME= line per key of `variables`, and no others", () => {
		// Guard: the story names PUBLIC_BACKEND_URL as one of the env.ts keys.
		expect(EXPECTED_KEYS).toContain("PUBLIC_BACKEND_URL");
		const problems = keyProblems(EXPECTED_KEYS, readEnvExample());
		expect(problems, problems.join("; ")).toEqual([]);
	});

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
	])(
		"criterion 3: non-secret %s has local-development value %s",
		(name, value) => {
			expect(find(readEnvExample(), name).value).toBe(value);
		},
	);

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

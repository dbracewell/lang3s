import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { variables } from "./env.ts";

// Story 004-stream-system-key, criterion 3: src/env.ts declares a private SYSTEM_KEY that
// must equal the backend's SYSTEM_KEY, .env.example and README.md document it, and
// ADMIN_PASSPHRASE is described as unlocking /install only.

type EnvVar = { description?: string; public?: boolean };

const vars = variables as unknown as Record<string, EnvVar>;

// "must equal (or match) the backend's SYSTEM_KEY", in any reasonable word order.
const MUST_EQUAL_BACKEND =
	/^(?=[\s\S]*\bmust (?:equal|match)\b)(?=[\s\S]*\bbackend)(?=[\s\S]*SYSTEM_KEY)/i;
// Wording that would tie ADMIN_PASSPHRASE to /api/stream or system publishing.
const STREAM_WORDING =
	/\/api\/stream|\bstream\b|system[- ]?(key|publisher|event)|x-lang3s-system-key/i;

const ASSIGNMENT = /^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$/;
const COMMENT = /^\s*#/;

function envExample(): Map<string, { value: string; comments: string }> {
	const text = readFileSync(
		new URL("../.env.example", import.meta.url),
		"utf8",
	);
	const lines = text.split(/\r?\n/);
	const out = new Map<string, { value: string; comments: string }>();
	lines.forEach((raw, index) => {
		const match = ASSIGNMENT.exec(raw);
		if (!match) return;
		const comments: string[] = [];
		for (let i = index - 1; i >= 0 && COMMENT.test(lines[i]); i--) {
			comments.unshift(lines[i].replace(COMMENT, "").trim());
		}
		out.set(match[1], {
			value: match[2].trim(),
			comments: comments.join("\n"),
		});
	});
	return out;
}

function readmeConfigRows(): Map<string, string> {
	const text = readFileSync(new URL("../README.md", import.meta.url), "utf8");
	const section =
		text.split(/^## Configuration\s*$/m)[1]?.split(/^## /m)[0] ?? "";
	const rows = new Map<string, string>();
	for (const line of section.split(/\r?\n/)) {
		const match = /^\|\s*`([A-Z_][A-Z0-9_]*)`\s*\|(.*)\|\s*$/.exec(line);
		if (match) rows.set(match[1], match[2].trim());
	}
	return rows;
}

describe("src/env.ts (criterion 3)", () => {
	it("criterion 3: declares SYSTEM_KEY", () => {
		expect(Object.keys(vars)).toContain("SYSTEM_KEY");
	});

	it("criterion 3: SYSTEM_KEY is private (not public)", () => {
		expect(vars.SYSTEM_KEY).toBeDefined();
		expect(vars.SYSTEM_KEY?.public ?? false).toBe(false);
	});

	it("criterion 3: SYSTEM_KEY's description says it must equal the backend's SYSTEM_KEY", () => {
		expect(vars.SYSTEM_KEY?.description ?? "").toMatch(MUST_EQUAL_BACKEND);
	});

	it("criterion 3: ADMIN_PASSPHRASE's description mentions /install", () => {
		expect(vars.ADMIN_PASSPHRASE?.description ?? "").toContain("/install");
	});

	it("criterion 3: ADMIN_PASSPHRASE's description mentions only /install, not /api/stream", () => {
		expect(vars.ADMIN_PASSPHRASE?.description ?? "").not.toMatch(
			STREAM_WORDING,
		);
	});
});

describe("frontend/.env.example (criterion 3)", () => {
	it('criterion 3: has SYSTEM_KEY=""', () => {
		expect(envExample().get("SYSTEM_KEY")?.value).toBe('""');
	});

	it("criterion 3: the comment above SYSTEM_KEY says it must equal the backend's SYSTEM_KEY", () => {
		expect(envExample().get("SYSTEM_KEY")?.comments ?? "").toMatch(
			MUST_EQUAL_BACKEND,
		);
	});

	it("criterion 3: the comment above SYSTEM_KEY says to generate it with `openssl rand -hex 32`", () => {
		expect(envExample().get("SYSTEM_KEY")?.comments ?? "").toContain(
			"openssl rand -hex 32",
		);
	});

	it("criterion 3: the comment above ADMIN_PASSPHRASE mentions /install and not /api/stream", () => {
		const comments = envExample().get("ADMIN_PASSPHRASE")?.comments ?? "";
		expect(comments).toContain("/install");
		expect(comments).not.toMatch(STREAM_WORDING);
	});
});

describe("frontend/README.md configuration table (criterion 3)", () => {
	it("criterion 3: lists exactly the variables declared in src/env.ts", () => {
		expect([...readmeConfigRows().keys()].sort()).toEqual(
			Object.keys(vars).sort(),
		);
	});

	it("criterion 3: the SYSTEM_KEY row says it must equal the backend's SYSTEM_KEY", () => {
		expect(readmeConfigRows().get("SYSTEM_KEY") ?? "").toMatch(
			MUST_EQUAL_BACKEND,
		);
	});

	it("criterion 3: the ADMIN_PASSPHRASE row mentions only /install, not /api/stream", () => {
		const row = readmeConfigRows().get("ADMIN_PASSPHRASE") ?? "";
		expect(row).toContain("/install");
		expect(row).not.toMatch(STREAM_WORDING);
	});
});

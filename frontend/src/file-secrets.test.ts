import {
	chmodSync,
	mkdirSync,
	mkdtempSync,
	rmSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { secretValue } from "./file-secrets.ts";

// Story 180-frontend-node-server, criteria 2 and 4: a setting that is unset or empty is read from the Docker secret
// file of the same name, like the backend's `_file_secret`. `dir` stands in for /run/secrets.

const NAME = "BETTER_AUTH_SECRET";
const FILE_SECRET = "file-secret-0123456789";

let dir: string;

beforeEach(() => {
	dir = mkdtempSync(path.join(tmpdir(), "lang3s-file-secrets-"));
});

afterEach(() => {
	rmSync(dir, { recursive: true, force: true });
});

function thrownBy(run: () => unknown): Error {
	try {
		run();
	} catch (error) {
		expect(error).toBeInstanceOf(Error);
		return error as Error;
	}
	throw new Error("expected secretValue to throw");
}

describe("secretValue", () => {
	it("prefers a non-empty value over the file", () => {
		writeFileSync(path.join(dir, NAME), FILE_SECRET);
		expect(secretValue(NAME, "from-env", dir)).toBe("from-env");
	});

	it.each([
		["unset", undefined],
		["empty", ""],
	])("reads the file of the same name when the value is %s", (_l, value) => {
		writeFileSync(path.join(dir, NAME), FILE_SECRET);
		writeFileSync(path.join(dir, "SYSTEM_KEY"), "another-secret");
		expect(secretValue(NAME, value, dir)).toBe(FILE_SECRET);
	});

	it.each([
		["one \\n", "secret\n", "secret"],
		["one \\r\\n", "secret\r\n", "secret"],
		["only the last of two newlines", "secret\n\n", "secret\n"],
		["no other whitespace", " sec\nret \n", " sec\nret "],
	])("removes %s from the end of the file", (_label, content, expected) => {
		writeFileSync(path.join(dir, NAME), content);
		expect(secretValue(NAME, undefined, dir)).toBe(expected);
	});

	it.each([
		["is missing", undefined],
		["is empty", ""],
		["holds only a newline", "\n"],
	])("is undefined when the file %s", (_label, content) => {
		if (content !== undefined) writeFileSync(path.join(dir, NAME), content);
		expect(secretValue(NAME, "", dir)).toBeUndefined();
	});

	it("throws an error naming the setting and the path when the file is a directory", () => {
		const file = path.join(dir, NAME);
		mkdirSync(file);
		const { message } = thrownBy(() => secretValue(NAME, undefined, dir));
		expect(message).toContain(NAME);
		expect(message).toContain(file);
	});

	// Root can read any file, so the permission is not enforced for it.
	it.skipIf(process.getuid?.() === 0)(
		"throws an error without the secret when reading the file is not permitted",
		() => {
			const file = path.join(dir, NAME);
			writeFileSync(file, FILE_SECRET);
			chmodSync(file, 0o000);
			const { message } = thrownBy(() => secretValue(NAME, "", dir));
			expect(message).toContain(NAME);
			expect(message).toContain(file);
			expect(message).not.toContain(FILE_SECRET);
		},
	);
});

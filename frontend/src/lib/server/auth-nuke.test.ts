import { spawnSync } from "node:child_process";
import {
	mkdir,
	mkdtemp,
	readdir,
	rm,
	unlink,
	writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nukeAuthDatabase, runAuthNuke } from "#lib/server/auth-nuke.ts";

// `unlink` is wrapped (still calling the real one) so a test can make it reject with a non-Error value.
vi.mock("node:fs/promises", async (importOriginal) => {
	const actual = await importOriginal<typeof import("node:fs/promises")>();
	return { ...actual, unlink: vi.fn(actual.unlink) };
});

// Story 015-db-nuke, criterion 4: `pnpm --filter @lang3s/frontend auth:nuke --yes` deletes the auth SQLite
// database at AUTH_DATABASE_URL plus its `-wal` and `-shm` files, and exits 0 when some or all of them are
// already missing. Without `--yes` it deletes nothing and exits non-zero.
//
// Interface under test (`src/lib/server/auth-nuke.ts`, plain Node with only `node:` imports, so
// `node --env-file-if-exists=../.env src/lib/server/auth-nuke.ts` can run it directly):
//
// - `nukeAuthDatabase(file: string): Promise<void>` deletes `file`, `${file}-wal` and `${file}-shm`. A missing
//   file (ENOENT) is not an error; any other failure (for example one of the paths is a directory) rejects with
//   the original error, even when `unlink` rejects with a non-object such as `null` or a string.
// - `runAuthNuke(args: string[], env: Record<string, string | undefined>): Promise<number>` is the CLI. The only
//   accepted arguments are `--yes` and `--`, each in any position and possibly repeated. Without `--yes`, or with
//   any other argument (`--dry-run`, `--help`, `extra`, ...), it deletes nothing, writes one `console.error`
//   message that mentions `--yes`, and returns 1. With `--yes` but an unset, empty or whitespace-only
//   `env.AUTH_DATABASE_URL` it deletes nothing, writes one `console.error` message that names AUTH_DATABASE_URL,
//   and returns 1. Otherwise it calls `nukeAuthDatabase` with the trimmed value and returns 0, or, if that
//   rejects, writes one `console.error` message (with the error code, such as EISDIR or EPERM, when there is
//   one, and never the file path) and returns 1.
// - Run directly with node, the module calls `runAuthNuke(process.argv.slice(2), process.env)` and exits with
//   its result. Importing it (as this test does) runs nothing.
//
// Every case runs in a fresh temporary directory under os.tmpdir().

const FRONTEND_DIR = fileURLToPath(new URL("../../..", import.meta.url));
const MODULE = path.join("src", "lib", "server", "auth-nuke.ts");
const SIBLINGS = ["other.db", "auth.db.bak", "auth.db-journal", "keep.txt"];

let dir: string;
let dbFile: string;

async function touch(...files: string[]): Promise<void> {
	await Promise.all(files.map((file) => writeFile(file, "data")));
}

async function listing(): Promise<string[]> {
	return (await readdir(dir)).sort();
}

function companions(file: string): string[] {
	return [file, `${file}-wal`, `${file}-shm`];
}

beforeEach(async () => {
	dir = await mkdtemp(path.join(tmpdir(), "lang3s-auth-nuke-"));
	dbFile = path.join(dir, "auth.db");
});

afterEach(async () => {
	vi.restoreAllMocks();
	vi.mocked(unlink).mockReset();
	await rm(dir, { recursive: true, force: true });
});

describe("nukeAuthDatabase", () => {
	it("deletes the database and its -wal and -shm files", async () => {
		await touch(...companions(dbFile));
		await expect(nukeAuthDatabase(dbFile)).resolves.toBeUndefined();
		expect(await listing()).toEqual([]);
	});

	it.each([
		["the database", ["auth.db"]],
		["the -wal file", ["auth.db-wal"]],
		["the -shm file", ["auth.db-shm"]],
		["the database and -wal file", ["auth.db", "auth.db-wal"]],
		["the database and -shm file", ["auth.db", "auth.db-shm"]],
		["the -wal and -shm files", ["auth.db-wal", "auth.db-shm"]],
	])(
		"deletes whatever exists when only %s is present",
		async (_, present) => {
			await touch(...present.map((name) => path.join(dir, name)));
			await expect(nukeAuthDatabase(dbFile)).resolves.toBeUndefined();
			expect(await listing()).toEqual([]);
		},
	);

	it("resolves when none of the files exist", async () => {
		await expect(nukeAuthDatabase(dbFile)).resolves.toBeUndefined();
		expect(await listing()).toEqual([]);
	});

	it("leaves unrelated files in the same directory alone", async () => {
		await touch(
			...companions(dbFile),
			...SIBLINGS.map((name) => path.join(dir, name)),
		);
		await nukeAuthDatabase(dbFile);
		expect(await listing()).toEqual([...SIBLINGS].sort());
	});

	it("rejects, and removes nothing, when the path is a directory", async () => {
		await mkdir(dbFile);
		await writeFile(path.join(dbFile, "inside.txt"), "data");
		await expect(nukeAuthDatabase(dbFile)).rejects.toThrow();
		expect(await readdir(dbFile)).toEqual(["inside.txt"]);
	});

	it.each([["-wal"], ["-shm"]])(
		"rejects, and leaves the directory intact, when the %s path is a directory",
		async (suffix) => {
			const target = `${dbFile}${suffix}`;
			await mkdir(target);
			await writeFile(path.join(target, "inside.txt"), "data");
			await expect(nukeAuthDatabase(dbFile)).rejects.toThrow();
			expect(await readdir(target)).toEqual(["inside.txt"]);
		},
	);

	it.each([
		["null", null],
		["a string", "boom"],
		["undefined", undefined],
		["a number", 42],
	])(
		"rejects with the original value when unlink rejects with %s",
		async (_, value) => {
			vi.mocked(unlink).mockRejectedValueOnce(value);
			await expect(nukeAuthDatabase(dbFile)).rejects.toBe(value);
		},
	);

	it("still deletes the -wal and -shm files when the database itself is missing", async () => {
		await touch(`${dbFile}-wal`, `${dbFile}-shm`);
		await nukeAuthDatabase(dbFile);
		expect(await listing()).toEqual([]);
	});
});

describe("runAuthNuke", () => {
	it("deletes all three files and returns 0 with --yes", async () => {
		const error = vi.spyOn(console, "error").mockImplementation(() => {});
		await touch(...companions(dbFile));
		await expect(
			runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(0);
		expect(await listing()).toEqual([]);
		expect(error).not.toHaveBeenCalled();
	});

	it("returns 0 with --yes when some of the files are already missing", async () => {
		await touch(dbFile);
		await expect(
			runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(0);
		expect(await listing()).toEqual([]);
	});

	it("returns 0 with --yes when all of the files are already missing", async () => {
		await expect(
			runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(0);
		expect(await listing()).toEqual([]);
	});

	it("leaves unrelated files alone with --yes", async () => {
		await touch(
			...companions(dbFile),
			...SIBLINGS.map((name) => path.join(dir, name)),
		);
		await expect(
			runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(0);
		expect(await listing()).toEqual([...SIBLINGS].sort());
	});

	it.each([
		["no arguments", []],
		["-y", ["-y"]],
		["yes", ["yes"]],
		["--yes=true", ["--yes=true"]],
		["--force", ["--force"]],
	])(
		"deletes nothing, says to pass --yes and returns 1 with %s",
		async (_, args) => {
			const error = vi
				.spyOn(console, "error")
				.mockImplementation(() => {});
			await touch(...companions(dbFile));
			await expect(
				runAuthNuke(args, { AUTH_DATABASE_URL: dbFile }),
			).resolves.toBe(1);
			expect(await listing()).toEqual(
				["auth.db", "auth.db-shm", "auth.db-wal"].sort(),
			);
			expect(error).toHaveBeenCalledTimes(1);
			expect(String(error.mock.calls[0]?.[0])).toContain("--yes");
		},
	);

	it.each([
		["-- --yes", ["--", "--yes"]],
		["--yes --", ["--yes", "--"]],
		["--yes --yes", ["--yes", "--yes"]],
		["-- --yes --", ["--", "--yes", "--"]],
	])("accepts %s", async (_, args) => {
		const error = vi.spyOn(console, "error").mockImplementation(() => {});
		await touch(...companions(dbFile));
		await expect(
			runAuthNuke(args, { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(0);
		expect(await listing()).toEqual([]);
		expect(error).not.toHaveBeenCalled();
	});

	it.each([
		["--yes --dry-run", ["--yes", "--dry-run"]],
		["--yes --help", ["--yes", "--help"]],
		["--dry-run --yes", ["--dry-run", "--yes"]],
		["--yes extra", ["--yes", "extra"]],
		["-- --yes -y", ["--", "--yes", "-y"]],
		["--yes with an empty argument", ["--yes", ""]],
	])(
		"refuses, deletes nothing and says to pass --yes with %s",
		async (_, args) => {
			const error = vi
				.spyOn(console, "error")
				.mockImplementation(() => {});
			await touch(...companions(dbFile));
			await expect(
				runAuthNuke(args, { AUTH_DATABASE_URL: dbFile }),
			).resolves.toBe(1);
			expect(await listing()).toEqual(
				["auth.db", "auth.db-shm", "auth.db-wal"].sort(),
			);
			expect(error).toHaveBeenCalledTimes(1);
			expect(String(error.mock.calls[0]?.[0])).toContain("--yes");
		},
	);

	it.each([
		["unset", {}],
		["undefined", { AUTH_DATABASE_URL: undefined }],
		["empty", { AUTH_DATABASE_URL: "" }],
		["spaces only", { AUTH_DATABASE_URL: "   " }],
		["a tab only", { AUTH_DATABASE_URL: "\t" }],
		["whitespace and newlines only", { AUTH_DATABASE_URL: " \n\t " }],
	])(
		"deletes nothing, names AUTH_DATABASE_URL and returns 1 when it is %s",
		async (_, env: Record<string, string | undefined>) => {
			const error = vi
				.spyOn(console, "error")
				.mockImplementation(() => {});
			await touch(...companions(dbFile));
			await expect(runAuthNuke(["--yes"], env)).resolves.toBe(1);
			expect(await listing()).toEqual(
				["auth.db", "auth.db-shm", "auth.db-wal"].sort(),
			);
			expect(error).toHaveBeenCalledTimes(1);
			expect(String(error.mock.calls[0]?.[0])).toContain(
				"AUTH_DATABASE_URL",
			);
		},
	);

	it("returns 1 when the files cannot be deleted", async () => {
		const error = vi.spyOn(console, "error").mockImplementation(() => {});
		await mkdir(dbFile);
		await expect(
			runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(1);
		expect(await listing()).toEqual(["auth.db"]);
		expect(error).toHaveBeenCalledTimes(1);
		const message = error.mock.calls[0]?.map(String).join(" ") ?? "";
		expect(message).not.toContain(dir);
		expect(message).not.toContain(dbFile);
		expect(message).not.toContain("auth.db");
	});

	it("includes the error code, and no path, in the delete-failure message", async () => {
		const error = vi.spyOn(console, "error").mockImplementation(() => {});
		await mkdir(dbFile);
		await expect(
			runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
		).resolves.toBe(1);
		expect(error).toHaveBeenCalledTimes(1);
		const message = error.mock.calls[0]?.map(String).join(" ") ?? "";
		// unlink on a directory fails with EISDIR on Linux and EPERM on macOS.
		expect(message).toMatch(/\b(EISDIR|EPERM)\b/);
		expect(message).not.toContain(dir);
	});

	it.each([["-wal"], ["-shm"]])(
		"returns 1, with one error, when the %s path is a directory, and leaves it intact",
		async (suffix) => {
			const error = vi
				.spyOn(console, "error")
				.mockImplementation(() => {});
			const target = `${dbFile}${suffix}`;
			await mkdir(target);
			await writeFile(path.join(target, "inside.txt"), "data");
			await expect(
				runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
			).resolves.toBe(1);
			expect(await readdir(target)).toEqual(["inside.txt"]);
			expect(error).toHaveBeenCalledTimes(1);
			const message = error.mock.calls[0]?.map(String).join(" ") ?? "";
			expect(message).toMatch(/\b(EISDIR|EPERM)\b/);
			expect(message).not.toContain(dir);
		},
	);

	it.each([
		["leading and trailing spaces", (file: string) => `  ${file}  `],
		["a trailing newline", (file: string) => `${file}\n`],
		["surrounding tabs", (file: string) => `\t${file}\t`],
	])(
		"trims an AUTH_DATABASE_URL with %s and deletes the files",
		async (_, wrap) => {
			const error = vi
				.spyOn(console, "error")
				.mockImplementation(() => {});
			await touch(...companions(dbFile));
			await expect(
				runAuthNuke(["--yes"], { AUTH_DATABASE_URL: wrap(dbFile) }),
			).resolves.toBe(0);
			expect(await listing()).toEqual([]);
			expect(error).not.toHaveBeenCalled();
		},
	);

	it.each([
		["null", null],
		["a string", "boom"],
		["undefined", undefined],
	])(
		"returns 1 with one error when unlink rejects with %s",
		async (_, value) => {
			const error = vi
				.spyOn(console, "error")
				.mockImplementation(() => {});
			vi.mocked(unlink).mockRejectedValueOnce(value);
			await expect(
				runAuthNuke(["--yes"], { AUTH_DATABASE_URL: dbFile }),
			).resolves.toBe(1);
			expect(error).toHaveBeenCalledTimes(1);
		},
	);
});

describe("auth-nuke run directly with node", () => {
	function runCli(args: string[], env: Record<string, string>) {
		const { AUTH_DATABASE_URL: _, ...rest } = process.env;
		return spawnSync(process.execPath, [MODULE, ...args], {
			cwd: FRONTEND_DIR,
			env: { ...rest, ...env },
			encoding: "utf8",
			timeout: 30_000,
		});
	}

	it("deletes the files and exits 0 with --yes", async () => {
		await touch(...companions(dbFile));
		const result = runCli(["--yes"], { AUTH_DATABASE_URL: dbFile });
		expect(result.status, result.stderr).toBe(0);
		expect(await listing()).toEqual([]);
	});

	it("deletes nothing and exits non-zero without --yes", async () => {
		await touch(...companions(dbFile));
		const result = runCli([], { AUTH_DATABASE_URL: dbFile });
		expect(result.status).not.toBe(0);
		expect(result.status).not.toBeNull();
		expect(result.stderr).toContain("--yes");
		expect(await listing()).toEqual(
			["auth.db", "auth.db-shm", "auth.db-wal"].sort(),
		);
	});
});

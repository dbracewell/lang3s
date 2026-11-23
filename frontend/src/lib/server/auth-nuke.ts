// Deletes the better-auth SQLite database: `node src/lib/server/auth-nuke.ts --yes`.
// Plain Node (type stripping, `node:` imports only), so it runs without Vite or SvelteKit.
import { unlink } from "node:fs/promises";

/** The string `code` of a thrown value (for example "ENOENT"), or undefined when it has none. */
function errorCode(error: unknown): string | undefined {
	if (typeof error !== "object" || error === null) return undefined;
	const code: unknown = (error as { code?: unknown }).code;
	return typeof code === "string" ? code : undefined;
}

function isMissing(error: unknown): boolean {
	return errorCode(error) === "ENOENT";
}

/** Delete `file` and its `-wal` and `-shm` files. Missing files are fine; any other failure rejects. */
export async function nukeAuthDatabase(file: string): Promise<void> {
	for (const target of [file, `${file}-wal`, `${file}-shm`]) {
		try {
			await unlink(target);
		} catch (error) {
			if (!isMissing(error)) throw error;
		}
	}
}

/** The `auth:nuke` CLI. Returns the process exit code. */
export async function runAuthNuke(
	args: string[],
	env: Record<string, string | undefined>,
): Promise<number> {
	const valid = args.every((arg) => arg === "--yes" || arg === "--");
	if (!valid || !args.includes("--yes")) {
		console.error(
			"auth:nuke deletes the auth database and every user in it. Pass --yes to confirm.",
		);
		return 1;
	}
	const file = env.AUTH_DATABASE_URL?.trim();
	if (!file) {
		console.error("AUTH_DATABASE_URL is not set. Nothing was deleted.");
		return 1;
	}
	try {
		await nukeAuthDatabase(file);
	} catch (error) {
		const code = errorCode(error);
		console.error(
			`Could not delete the auth database${code ? ` (${code})` : ""}.`,
		);
		return 1;
	}
	return 0;
}

if (import.meta.main) {
	process.exitCode = await runAuthNuke(process.argv.slice(2), process.env);
}

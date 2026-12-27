import { readFileSync } from "node:fs";
import path from "node:path";

/** Where Docker and Compose mount secrets, one file per setting. */
export const SECRETS_DIR = "/run/secrets";

/**
 * `value` when it is not empty, else the content of the file `name` in `dir` without its trailing newline.
 * Undefined when there is no such file or it is empty. Any other read failure throws, without the content.
 */
export function secretValue(
	name: string,
	value: string | undefined,
	dir: string = SECRETS_DIR,
): string | undefined {
	if (value) return value;
	const file = path.join(dir, name);
	let content: string;
	try {
		content = readFileSync(file, "utf8");
	} catch (error) {
		const { code } = error as NodeJS.ErrnoException;
		if (code === "ENOENT") return undefined;
		throw new Error(`Could not read ${name} from ${file} (${code})`, {
			cause: error,
		});
	}
	return content.replace(/\r?\n$/, "") || undefined;
}

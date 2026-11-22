import path from "node:path";
import { fileURLToPath } from "node:url";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { variables } from "./env.ts";

// Story 006-unified-env-file, criterion 2: vite.config.ts sets SvelteKit's `env.dir` to the
// repo root, so `vite dev` loads the root .env, and no variable in env.ts sets `static: true`.
//
// SvelteKit's env-vars plugin calls `vite.loadEnv(mode, path.resolve(root, config.env.dir))`
// with `root` being the Vite root (the frontend folder). The test replaces `sveltekit()` with a
// spy, imports the real vite.config.ts, and resolves the `env.dir` it was given the same way.

const captured = vi.hoisted(() => ({ options: [] as unknown[] }));

vi.mock("@sveltejs/kit/vite", () => ({
	sveltekit: (options: unknown) => {
		captured.options.push(options);
		return [];
	},
}));

const FRONTEND_DIR = fileURLToPath(new URL("..", import.meta.url));
const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

type KitOptions = { env?: { dir?: unknown } };

describe("vite.config.ts env.dir (criterion 2)", () => {
	beforeAll(async () => {
		await import("../vite.config.ts");
	});

	it("criterion 2: passes options to the sveltekit() plugin exactly once", () => {
		expect(captured.options).toHaveLength(1);
	});

	it("criterion 2: sets env.dir in the sveltekit() options", () => {
		const options = captured.options[0] as KitOptions;
		expect(
			options.env?.dir,
			"sveltekit({ env: { dir } }) is not set",
		).toEqual(expect.any(String));
	});

	it("criterion 2: env.dir resolves (from the Vite root) to the repo root", () => {
		const options = captured.options[0] as KitOptions;
		const dir = options.env?.dir;
		expect(typeof dir).toBe("string");
		const resolved = path.resolve(FRONTEND_DIR, dir as string);
		expect(path.normalize(resolved + path.sep)).toBe(
			path.normalize(REPO_ROOT + path.sep),
		);
	});
});

describe("src/env.ts static variables (criterion 2)", () => {
	it("criterion 2: no variable sets `static: true`", () => {
		const vars = variables as unknown as Record<
			string,
			{ static?: boolean }
		>;
		expect(Object.keys(vars).length).toBeGreaterThan(0);
		const staticVars = Object.entries(vars)
			.filter(([, config]) => config.static === true)
			.map(([name]) => name);
		expect(staticVars).toEqual([]);
	});
});

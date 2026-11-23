import path from "node:path";
import { fileURLToPath } from "node:url";
import type { Plugin, PluginOption } from "vite";
import { beforeAll, describe, expect, it } from "vitest";
import viteConfig from "../vite.config.ts";
import { variables } from "./env.ts";

// Story 007-env-test-hardening, criterion 1 (hardening story 006, criterion 2): vite.config.ts sets
// SvelteKit's `env.dir` to the repo root, so `vite dev` loads the root .env.
//
// No mocks: the test imports the real vite.config.ts and walks its `plugins` (sveltekit() returns a
// Promise of a Plugin array, so the list is awaited and flattened). It then reads the validated config
// the way SvelteKit itself does in `extract_svelte_config` (used by the `svelte-kit sync` CLI and the
// postbuild analyse/prerender steps): from `api.options` on the `vite-plugin-sveltekit-setup` plugin.
// That object is the same one SvelteKit's env-vars plugin reads when it calls
// `vite.loadEnv(mode, path.resolve(root, config.env.dir))`, with `root` being the Vite root (frontend/).
// No Vite hooks run, so no dev server starts and nothing is written to disk.

const FRONTEND_DIR = fileURLToPath(new URL("..", import.meta.url));
// Story 017-mutate-gate-edge-cases, criterion 1: inside Stryker's sandbox (frontend/.stryker-tmp/sandbox-*/),
// "../.." from this file is frontend/.stryker-tmp/, not the repo root. scripts/mutate.sh exports the absolute
// repo root as LANG3S_ENV_DIR before it runs Stryker, so prefer it when set and non-empty. FRONTEND_DIR stays
// relative: in the sandbox, the sandbox root is the Vite root.
const REPO_ROOT = process.env.LANG3S_ENV_DIR
	? path.resolve(process.env.LANG3S_ENV_DIR)
	: fileURLToPath(new URL("../..", import.meta.url));

const SETUP_PLUGIN = "vite-plugin-sveltekit-setup";
const ENV_VARS_PLUGIN = "vite-plugin-sveltekit-env-vars";

type KitApi = { options?: { env?: { dir?: unknown } } };

async function flattenPlugins(option: PluginOption): Promise<Plugin[]> {
	const value = await option;
	if (!value) return [];
	if (Array.isArray(value)) {
		const nested = await Promise.all(
			value.map((item) => flattenPlugins(item)),
		);
		return nested.flat();
	}
	return [value as Plugin];
}

// The one SvelteKit setup plugin, or undefined if there is none. Throws on a duplicated
// sveltekit(), so the checks below can't pass by reading only the first copy.
function setupPlugin(list: Plugin[]): Plugin | undefined {
	const matches = list.filter((plugin) => plugin.name === SETUP_PLUGIN);
	if (matches.length > 1) {
		throw new Error(
			`expected exactly one ${SETUP_PLUGIN}, found ${matches.length} (is sveltekit() listed twice?)`,
		);
	}
	return matches[0];
}

// Where SvelteKit's env-vars plugin loads .env files from: env.dir resolved from the Vite root
// (`config.root` relative to frontend/, or frontend/ itself when unset).
function resolveEnvDir(config: { root?: string }, dir: string): string {
	const viteRoot = config.root
		? path.resolve(FRONTEND_DIR, config.root)
		: FRONTEND_DIR;
	return path.resolve(viteRoot, dir);
}

describe("env-dir helpers on inline samples", () => {
	const setup = { name: SETUP_PLUGIN } as Plugin;
	const other = { name: ENV_VARS_PLUGIN } as Plugin;

	it("finds the one setup plugin", () => {
		expect(setupPlugin([other, setup])).toBe(setup);
	});

	it("returns undefined when there is no setup plugin", () => {
		expect(setupPlugin([other])).toBeUndefined();
	});

	it("rejects a duplicated sveltekit() (two setup plugins)", () => {
		expect(() =>
			setupPlugin([setup, other, { name: SETUP_PLUGIN } as Plugin]),
		).toThrow(/exactly one/);
	});

	it("resolves env.dir from frontend/ when the Vite root is unset", () => {
		expect(resolveEnvDir({}, "..")).toBe(path.resolve(FRONTEND_DIR, ".."));
	});

	it("resolves env.dir from a configured Vite root", () => {
		expect(resolveEnvDir({ root: "src" }, "..")).toBe(
			path.resolve(FRONTEND_DIR, "src", ".."),
		);
	});

	it("resolves env.dir from an absolute Vite root", () => {
		expect(resolveEnvDir({ root: REPO_ROOT }, ".")).toBe(
			path.resolve(REPO_ROOT),
		);
	});
});

let plugins: Plugin[] = [];

describe("vite.config.ts env.dir through the real SvelteKit plugin (criterion 1)", () => {
	beforeAll(async () => {
		plugins = await flattenPlugins(viteConfig.plugins ?? []);
	});

	it("criterion 1: vite.config.ts's plugins include the real SvelteKit plugin", () => {
		const names = plugins.map((plugin) => plugin.name);
		expect(
			names,
			`no SvelteKit plugin (${SETUP_PLUGIN}) in vite.config.ts plugins; found: ${JSON.stringify(names)}`,
		).toContain(SETUP_PLUGIN);
		expect(
			names,
			`SvelteKit's env-vars plugin (${ENV_VARS_PLUGIN}) is missing from vite.config.ts plugins`,
		).toContain(ENV_VARS_PLUGIN);
	});

	it("criterion 1: vite.config.ts has exactly one SvelteKit setup plugin", () => {
		const names = plugins.map((plugin) => plugin.name);
		expect(
			names.filter((name) => name === SETUP_PLUGIN),
			`expected one ${SETUP_PLUGIN} (is sveltekit() listed twice?); found: ${JSON.stringify(names)}`,
		).toHaveLength(1);
	});

	it("criterion 1: SvelteKit's validated config has a string env.dir", () => {
		const plugin = setupPlugin(plugins);
		expect(
			plugin,
			`no SvelteKit plugin (${SETUP_PLUGIN}) in vite.config.ts plugins`,
		).toBeDefined();
		const api = plugin?.api as KitApi | undefined;
		expect(
			api?.options?.env?.dir,
			"SvelteKit's validated config has no env.dir",
		).toEqual(expect.any(String));
	});

	it("criterion 1: SvelteKit's env.dir resolves (from the Vite root) to the repo root", () => {
		const plugin = setupPlugin(plugins);
		expect(
			plugin,
			`no SvelteKit plugin (${SETUP_PLUGIN}) in vite.config.ts plugins`,
		).toBeDefined();
		const dir = (plugin?.api as KitApi | undefined)?.options?.env?.dir;
		expect(typeof dir).toBe("string");
		const resolved = resolveEnvDir(viteConfig, dir as string);
		expect(
			path.normalize(resolved + path.sep),
			`env.dir ${JSON.stringify(dir)} resolves to ${resolved}, not the repo root`,
		).toBe(path.normalize(REPO_ROOT + path.sep));
	});
});

describe("src/env.ts static variables (criterion 1 guard)", () => {
	it("criterion 1: no variable sets `static: true`", () => {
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

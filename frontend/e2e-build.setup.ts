import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const FRONTEND = fileURLToPath(new URL(".", import.meta.url));
const BUILD = path.join(FRONTEND, "build");

/**
 * Runs a single `vite build` shared by all Playwright E2E tests.
 * Marker secrets are passed in the build environment (with no runtime settings) so `node-server.e2e.ts`
 * can verify that build-time secrets are never written into the build output or build log.
 */
export default async function globalSetup(): Promise<void> {
	const secrets = {
		BETTER_AUTH_SECRET: `marker-auth-${randomBytes(16).toString("hex")}`,
		ADMIN_PASSPHRASE: `marker-passphrase-${randomBytes(16).toString("hex")}`,
		SYSTEM_KEY: `marker-system-${randomBytes(16).toString("hex")}`,
	};

	const root = mkdtempSync(path.join(tmpdir(), "lang3s-e2e-build-"));
	const envDir = path.join(root, "empty");
	mkdirSync(envDir, { recursive: true });
	rmSync(BUILD, { recursive: true, force: true });

	let output = "";
	try {
		const child = spawn(
			process.execPath,
			["node_modules/vite/bin/vite.js", "build"],
			{
				cwd: FRONTEND,
				env: {
					PATH: process.env.PATH ?? "",
					HOME: process.env.HOME ?? "",
					LANG3S_ENV_DIR: envDir,
					...secrets,
				},
				stdio: ["ignore", "pipe", "pipe"],
			},
		);
		child.stdout.on("data", (chunk) => (output += chunk));
		child.stderr.on("data", (chunk) => (output += chunk));
		const [code] = (await once(child, "close")) as [number | null];
		if (code !== 0) {
			throw new Error(`vite build failed with code ${code}:\n${output}`);
		}
	} finally {
		rmSync(root, { recursive: true, force: true });
	}

	process.env.E2E_BUILD_SECRETS = JSON.stringify(secrets);
	process.env.E2E_BUILD_LOG = output;
}

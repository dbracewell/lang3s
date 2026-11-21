// Mutation testing for the frontend. The story gate runs it through scripts/mutate.sh, which
// passes --mutate with only the files the story changed. Run it on everything with
// `pnpm --filter @lang3s/frontend test:mutation`.

/** @type {import('@stryker-mutator/api/core').PartialStrykerOptions} */
export default {
	// pnpm's strict node_modules hides plugins from Stryker's default glob, so list them.
	plugins: ["@stryker-mutator/vitest-runner"],
	testRunner: "vitest",
	vitest: { configFile: "vite.config.ts", related: true },
	mutate: [
		"src/**/*.ts",
		"!src/**/*.{test,spec}.ts",
		"!src/**/*.e2e.ts",
		"!src/**/*.d.ts",
		"!src/lib/clients/**",
		"!src/lib/components/ui/**",
	],
	reporters: ["clear-text", "progress", "html"],
	htmlReporter: { fileName: "reports/mutation/index.html" },
	// Exit non-zero when the mutation score falls below `break`.
	thresholds: { high: 80, low: 70, break: 70 },
	incremental: false,
	// Keep agent tooling (symlinked skills), reports, and the local database out of the sandbox.
	ignorePatterns: [
		".claude",
		".agents",
		"reports",
		"local.db",
		"build",
		".svelte-kit/output",
	],
	tempDirName: ".stryker-tmp",
	cleanTempDir: "always",
};

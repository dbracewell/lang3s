// Import boundaries for the frontend. Run with `pnpm --filter @lang3s/frontend check-deps`.

// SvelteKit virtual modules resolve at build time, not on disk.
const VIRTUAL = ["^\\$(app|env|service-worker)(/|$)", "(^|/)\\$types$"];

// Files that only run on the server, where importing src/lib/server is allowed.
const SERVER_ONLY = [
	"^src/lib/server/",
	"^src/hooks\\.server\\.ts$",
	"\\.remote\\.ts$",
	"\\+(page|layout)\\.server\\.ts$",
	"\\+server\\.ts$",
];

/** @type {import('dependency-cruiser').IConfiguration} */
module.exports = {
	forbidden: [
		{
			name: "not-to-unresolvable",
			severity: "error",
			comment:
				"Every import must resolve to a file or an installed package.",
			from: {},
			// svelte/elements ships only types (no runtime file); svelte-check covers it.
			to: {
				couldNotResolve: true,
				pathNot: [...VIRTUAL, "^svelte/elements$"],
			},
		},
		{
			name: "no-undeclared-dependency",
			severity: "error",
			comment:
				"Every imported package must be listed in frontend/package.json.",
			from: {},
			to: { dependencyTypes: ["npm-no-pkg", "npm-unknown"] },
		},
		{
			name: "no-server-code-in-client",
			severity: "error",
			comment:
				"src/lib/server holds secrets and database access. Only server-only files may import it.",
			from: { pathNot: SERVER_ONLY },
			// Type-only imports (for example in app.d.ts) are erased at build time.
			to: { path: "^src/lib/server/", dependencyTypesNot: ["type-only"] },
		},
		{
			name: "lib-not-to-routes",
			severity: "error",
			comment: "src/lib is shared code and must not depend on routes.",
			from: { path: "^src/lib/" },
			to: { path: "^src/routes/" },
		},
		{
			name: "ui-primitives-stay-generic",
			severity: "error",
			comment:
				"shadcn-svelte primitives may only use other primitives, utils, and hooks.",
			from: { path: "^src/lib/components/ui/" },
			to: {
				path: "^src/",
				pathNot: [
					"^src/lib/components/ui/",
					"^src/lib/utils\\.ts$",
					"^src/lib/hooks/",
				],
			},
		},
		{
			name: "features-are-independent",
			severity: "error",
			comment:
				"A feature may import the shared features (common, auth) but not another feature.",
			from: { path: "^src/lib/features/([^/]+)/" },
			to: {
				path: "^src/lib/features/([^/]+)/",
				pathNot: [
					"^src/lib/features/$1/",
					"^src/lib/features/(common|auth)/",
				],
			},
		},
	],
	options: {
		doNotFollow: { path: ["node_modules"] },
		exclude: {
			path: ["^\\.svelte-kit/", "^build/", "^src/lib/clients/core/"],
		},
		tsConfig: { fileName: "tsconfig.json" },
		tsPreCompilationDeps: true,
		combinedDependencies: true,
		enhancedResolveOptions: {
			exportsFields: ["exports"],
			conditionNames: ["svelte", "import", "require", "node", "default"],
			extensions: [".ts", ".js", ".svelte", ".svelte.ts", ".json"],
		},
		reporterOptions: { text: { highlightFocused: true } },
	},
};

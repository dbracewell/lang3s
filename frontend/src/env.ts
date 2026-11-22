import { defineEnvVars } from "@sveltejs/kit/env";

export const variables = defineEnvVars({
	AUTH_DATABASE_URL: {
		description:
			"Path to the better-auth SQLite database file, e.g. `local.db`. Named apart from the backend's Postgres `DATABASE_URL` so the two never collide.",
	},
	ORIGIN: {
		description: "The app origin (base URL), e.g. `http://localhost:5173`.",
	},
	BETTER_AUTH_SECRET: {
		description:
			"Secret used to sign tokens. For production use 32 characters generated with high entropy. See [Better Auth installation](https://www.better-auth.com/docs/installation).",
	},
	ADMIN_PASSPHRASE: {
		description:
			"Passphrase required on the /install page to authorize creating the initial admin account.",
	},
	SYSTEM_KEY: {
		description:
			"Key backend jobs send in the `x-lang3s-system-key` header to publish events on `/api/stream`. Must equal the backend's `SYSTEM_KEY`. When empty or unset, all system publishers are rejected.",
		// Optional: an unset key falls back to "", which fails closed in /api/stream.
		schema: (value: string | undefined) => value ?? "",
	},
	PUBLIC_BACKEND_URL: {
		description: "The base URL of the backend API.",
		public: true,
	},
});

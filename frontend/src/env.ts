import { defineEnvVars } from "@sveltejs/kit/env";
import { building, dev } from "$app/env";
import { SECRETS_DIR, secretValue } from "./file-secrets.ts";

/** A setting that must be present, except while building: the build needs no settings. */
function required(name: string) {
	return (value: string | undefined): string => {
		if (value === undefined && !building) {
			throw new Error(`${name} is not set`);
		}
		return value ?? "";
	};
}

/** A secret read from the environment, or else from its file in /run/secrets. */
function optionalSecret(name: string) {
	return (value: string | undefined) => secretValue(name, value);
}

export const variables = defineEnvVars({
	AUTH_DATABASE_URL: {
		description:
			"Path to the better-auth SQLite database file, e.g. `local.db`. Named apart from the backend's Postgres `DATABASE_URL` so the two never collide.",
		schema: required("AUTH_DATABASE_URL"),
	},
	ORIGIN: {
		description:
			"The app origin (base URL), e.g. `http://localhost:5173`. Required unless `ALLOWED_ORIGINS` is set; in production, set only one of the two.",
		// A schema sees only its own value, so the other setting comes from the environment.
		schema: (value) =>
			process.env.ALLOWED_ORIGINS
				? (value ?? "")
				: required("ORIGIN")(value),
	},
	ALLOWED_ORIGINS: {
		description:
			"Comma-separated origins the app is reached at behind a proxy, e.g. `http://localhost,https://lang3s.example.com`. Replaces `ORIGIN` and needs `PROTOCOL_HEADER`. Requests that change data at any other origin are refused.",
		schema: (value) => value,
	},
	PROTOCOL_HEADER: {
		description:
			"Header the reverse proxy sets to the scheme of the request, e.g. `x-forwarded-proto`. Read by adapter-node; the app only checks that it is set when `ALLOWED_ORIGINS` is. The proxy must overwrite any value the client sent.",
		schema: (value) => value,
	},
	JWT_ISSUER: {
		description:
			"Issuer and audience of the JWTs, whichever origin the user signed in at. Must equal the backend's `JWT_ISSUER`. When empty or unset, it is the first of `ALLOWED_ORIGINS`, or else `ORIGIN`.",
		schema: (value) => value,
	},
	BETTER_AUTH_SECRET: {
		description:
			"Secret used to sign tokens. For production use 32 characters generated with high entropy. See [Better Auth installation](https://www.better-auth.com/docs/installation). Required in production. When empty or unset, it is read from `/run/secrets/BETTER_AUTH_SECRET`.",
		schema: (value) => {
			const secret = secretValue("BETTER_AUTH_SECRET", value);
			if (!secret && !dev && !building) {
				throw new Error(
					`BETTER_AUTH_SECRET is not set. Set it in the environment or in the file ${SECRETS_DIR}/BETTER_AUTH_SECRET.`,
				);
			}
			return secret;
		},
	},
	ADMIN_PASSPHRASE: {
		description:
			"Passphrase required on the /install page to authorize creating the initial admin account. When empty or unset, it is read from `/run/secrets/ADMIN_PASSPHRASE`; with neither, /install stays locked.",
		schema: optionalSecret("ADMIN_PASSPHRASE"),
	},
	SYSTEM_KEY: {
		description:
			"Key the backend sends in the `x-lang3s-system-key` header to `/api/verify` with the caller's IP in `x-lang3s-client-ip`, so the 100-per-minute limit counts each client. Must equal the backend's `SYSTEM_KEY`. When empty or unset, it is read from `/run/secrets/SYSTEM_KEY`; with neither, `/api/verify` ignores `x-lang3s-client-ip`, limiting by the backend's own address.",
		schema: optionalSecret("SYSTEM_KEY"),
	},
	REDIS_HOST: {
		description:
			"Hostname or IP address of the Redis server for event pub/sub. Matches the backend's `REDIS_HOST` (defaults to `localhost`).",
		schema: (value) => value || "localhost",
	},
	EVENTS_CHANNEL: {
		description:
			"Redis pub/sub channel for backend-to-frontend live events. Matches the backend's `EVENTS_CHANNEL` (defaults to `lang3s-events`).",
		schema: (value) => value || "lang3s-events",
	},
	ADDRESS_HEADER: {
		description:
			"Header a trusted reverse proxy sets to the client IP, e.g. `x-real-ip`. Must match adapter-node's `ADDRESS_HEADER`, which drives `getClientAddress()`; better-auth's own client IP detection trusts the same header. When empty or unset, better-auth trusts no IP header.",
		schema: (value) => value,
	},
	PUBLIC_BACKEND_URL: {
		description: "The base URL of the backend API.",
		schema: required("PUBLIC_BACKEND_URL"),
		public: true,
	},
});

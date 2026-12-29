import { auth, hasUsers, isAllowedOrigin } from "#lib/server/auth.ts";
import { migrateAuthDatabase } from "#lib/server/auth-migrate.ts";
import { checkOriginSettings } from "#lib/server/origins.ts";
import { registerShutdown } from "#lib/server/shutdown.ts";
import { building, dev } from "$app/env";
import { ALLOWED_ORIGINS, ORIGIN, PROTOCOL_HEADER } from "$app/env/private";
import { redirect } from "@sveltejs/kit";
import type {
	Handle,
	HandleServerError,
	ServerInit,
} from "@sveltejs/kit/hooks";
import { svelteKitHandler } from "better-auth/svelte-kit";

/**
 * Prepares the production server. adapter-node awaits this before it accepts requests, so a server with
 * contradictory origin settings, or whose auth database cannot be migrated, exits without serving any.
 */
export const init: ServerInit = async () => {
	if (dev || building) return;
	try {
		checkOriginSettings({
			allowedOrigins: ALLOWED_ORIGINS,
			origin: ORIGIN,
			protocolHeader: PROTOCOL_HEADER,
		});
	} catch (error) {
		console.error(
			`Invalid settings: ${error instanceof Error ? error.message : "unknown error"}`,
		);
		process.exit(1);
	}
	try {
		await migrateAuthDatabase();
	} catch (error) {
		console.error(
			`Could not migrate the auth database: ${error instanceof Error ? error.message : "unknown error"}`,
		);
		process.exit(1);
	}
	registerShutdown();
};

const PUBLIC_PATHS = [
	"/auth",
	"/api/auth",
	"/api/stream",
	"/api/verify",
	"/demo",
];
const EXEMPT_PATHS = ["/api/auth", "/api/stream", "/api/verify", "/demo"];

function matchesPath(pathname: string, paths: string[]): boolean {
	return paths.some(
		(path) => pathname === path || pathname.startsWith(`${path}/`),
	);
}

const SAFE_METHODS = ["GET", "HEAD", "OPTIONS"];

const handleBetterAuth: Handle = async ({ event, resolve }) => {
	const { pathname, origin } = event.url;

	// Reads stay possible at other addresses, as the backend fetches the JWKS at an internal one.
	if (
		ALLOWED_ORIGINS &&
		!building &&
		!SAFE_METHODS.includes(event.request.method) &&
		!isAllowedOrigin(origin)
	) {
		return new Response("Forbidden", { status: 403 });
	}

	// `getSession` throws on a wrong API key. /api/verify checks the key itself, so that it can answer and count the
	// request.
	const session =
		pathname === "/api/verify"
			? null
			: await auth.api.getSession({ headers: event.request.headers });

	if (session) {
		event.locals.session = session.session;
		event.locals.user = session.user;
	}

	if (!building && !matchesPath(pathname, EXEMPT_PATHS)) {
		if (!hasUsers()) {
			if (!matchesPath(pathname, ["/install"])) {
				redirect(302, "/install");
			}
		} else if (session) {
			if (matchesPath(pathname, ["/auth", "/install"])) {
				redirect(302, "/");
			}
		} else if (!matchesPath(pathname, PUBLIC_PATHS)) {
			redirect(302, "/auth");
		}
	}

	// `svelteKitHandler` answers these only at the base URL, not at the internal address the backend uses.
	if (!building && matchesPath(pathname, ["/api/auth"])) {
		return auth.handler(event.request);
	}

	return svelteKitHandler({ event, resolve, auth, building });
};

export const handle: Handle = handleBetterAuth;

export const handleError: HandleServerError = ({ error }) => {
	console.error("[Server Error]", error);
	if (dev && error instanceof Error) {
		return {
			message: error.message,
			stack: error.stack,
		};
	}
	// Never leak internal error details (SQL, stack-derived text, etc.) in production.
	return { message: "Unexpected Error" };
};

import { auth, hasUsers } from "#lib/server/auth.ts";
import { building, dev } from "$app/env";
import { redirect } from "@sveltejs/kit";
import type { Handle, HandleServerError } from "@sveltejs/kit/hooks";
import { svelteKitHandler } from "better-auth/svelte-kit";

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

const handleBetterAuth: Handle = async ({ event, resolve }) => {
	const { pathname } = event.url;

	const session = await auth.api.getSession({
		headers: event.request.headers,
	});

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

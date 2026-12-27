import {
	ac,
	type Permission,
	resolveRole,
	RoleObjects,
} from "#lib/features/auth/permissions.ts";
import {
	loginEmailLimiter,
	loginIpLimiter,
	RATE_LIMIT_MESSAGE,
} from "#lib/server/rate-limit.ts";
import { roleHasPermissions } from "#lib/server/role-permissions.ts";
import { building } from "$app/env";
import {
	ADDRESS_HEADER,
	AUTH_DATABASE_URL,
	BETTER_AUTH_SECRET,
	ORIGIN,
} from "$app/env/private";
import { getRequestEvent } from "$app/server";
import { apiKey } from "@better-auth/api-key";
import { betterAuth } from "better-auth";
import { APIError, createAuthMiddleware, isAPIError } from "better-auth/api";
import { admin as adminPlugin, jwt } from "better-auth/plugins";
import { sveltekitCookies } from "better-auth/svelte-kit";
import Database from "better-sqlite3";

if (!building && !AUTH_DATABASE_URL) {
	throw new Error("AUTH_DATABASE_URL is not set");
}

// `vite build` loads this module to analyse the routes, with no settings and without serving requests. While
// `building`, the database is in memory and the base URL and secret below are placeholders, as better-auth
// refuses to start without a secret.
export const db = new Database(building ? ":memory:" : AUTH_DATABASE_URL);

export function hasUsers(): boolean {
	const row = db.prepare("SELECT 1 FROM user LIMIT 1").get();
	return row !== undefined;
}

export const getPermissionsForRole = (
	userRole: string | null | undefined,
): Record<string, readonly string[]> => {
	return RoleObjects[resolveRole(userRole)].statements;
};

/** api-key plugin routes that change keys, and the permission each one requires. */
const apiKeyRoutePermissions = new Map<string | undefined, Permission>([
	["/api-key/create", "apiKey:create"],
	["/api-key/update", "apiKey:update"],
	["/api-key/delete", "apiKey:delete"],
]);

const SIGN_IN_PATH = "/sign-in/email";

/** The longest email that gets its own `loginEmailLimiter` key (RFC 5321 path limit). */
const MAX_EMAIL_KEY_LENGTH = 320;

/** The `loginEmailLimiter` key for a sign-in body: its trimmed, lowercased email, if that is 1 to 320 chars. */
function emailLimitKey(body: unknown): string | undefined {
	const email = (body as { email?: unknown } | undefined)?.email;
	if (typeof email !== "string") return undefined;
	const normalized = email.trim().toLowerCase();
	if (!normalized || normalized.length > MAX_EMAIL_KEY_LENGTH) {
		return undefined;
	}
	return `email:${normalized}`;
}

/**
 * The `loginIpLimiter` key for the current SvelteKit request. Only a missing request event (a script or test)
 * skips it; inside a request `getClientAddress()` errors propagate, so a sign-in with an unknown IP fails closed.
 */
function ipLimitKey(): string | undefined {
	let event: ReturnType<typeof getRequestEvent> | undefined;
	try {
		event = getRequestEvent();
	} catch {
		return undefined;
	}
	if (!event) return undefined;
	return `ip:${event.getClientAddress()}`;
}

/**
 * Reserves one sign-in attempt on the email and IP limiters, all-or-nothing. Returns a `release` that frees
 * both reservations, or `null` when either key is limited (nothing is then reserved).
 */
function acquireSignIn(body: unknown): (() => void) | null {
	const emailKey = emailLimitKey(body);
	const ipKey = ipLimitKey();
	const releaseEmail = loginEmailLimiter.tryAcquire(
		emailKey ? [emailKey] : [],
	);
	if (!releaseEmail) return null;
	const releaseIp = loginIpLimiter.tryAcquire(ipKey ? [ipKey] : []);
	if (!releaseIp) {
		releaseEmail();
		return null;
	}
	return () => {
		releaseEmail();
		releaseIp();
	};
}

/**
 * Sign-in reservations waiting for the after hook, keyed by the request's `ctx.context`. better-auth's
 * `dispatchAuthEndpoint` builds a fresh context object per call and passes that same object to the before and
 * after hooks (only a before hook returning a `context` change, as the api-key plugin does for a request with
 * an api key, replaces it; that reservation is then not found and is kept). A reservation whose after hook
 * never runs is dropped with its context, and its hits age out.
 */
const signInReservations = new WeakMap<object, () => void>();

/**
 * The client IP header better-auth trusts: the same `ADDRESS_HEADER` adapter-node uses for `getClientAddress()`,
 * lowercased as adapter-node reads it. With none set, an explicit empty list stops better-auth falling back to its
 * default `x-forwarded-for`, which any client can set.
 */
const addressHeader = ADDRESS_HEADER?.trim().toLowerCase();
const ipAddressHeaders = addressHeader ? [addressHeader] : [];

export const auth = betterAuth({
	baseURL: building ? "http://localhost" : ORIGIN,
	secret: building
		? "placeholder-used-only-while-building"
		: BETTER_AUTH_SECRET,
	database: db,
	user: {
		additionalFields: {
			role: {
				type: "string",
				input: false,
				required: false,
				defaultValue: "user",
			},
		},
	},
	// better-auth's own limiter (on in production, 3 per 10s per IP for sign-in) would refuse sign-ins before
	// the story 025 limit above, with another message, so it is off for that path.
	rateLimit: {
		customRules: { [SIGN_IN_PATH]: false },
	},
	advanced: {
		ipAddress: { ipAddressHeaders },
	},
	emailAndPassword: {
		enabled: true,
		disableSignUp: true,
		minPasswordLength: 8,
		maxPasswordLength: 128,
	},
	hooks: {
		// Refuses api-key create, update and delete for roles without the matching permission, using the same
		// `roleHasPermissions` as `requirePermission` in `auth.remote.ts`. Top-level hooks run before plugin hooks,
		// so the session is resolved through `auth.api.getSession`, which also runs the api-key plugin's hook and
		// so covers sessions authenticated by the `lang3s-api-key` header. With no session the plugin responds.
		//
		// Also refuses email sign-ins once the email or client IP has 5 failed attempts in a minute (story 025).
		// Top-level hooks run for `auth.api.signInEmail` as well as the HTTP handler, so both paths are limited.
		// Each attempt reserves its hits here, before the password check, so parallel attempts cannot all pass.
		before: createAuthMiddleware(async (ctx): Promise<void> => {
			if (ctx.path === SIGN_IN_PATH) {
				const release = acquireSignIn(ctx.body);
				if (!release) {
					throw new APIError("TOO_MANY_REQUESTS", {
						message: RATE_LIMIT_MESSAGE,
					});
				}
				signInReservations.set(ctx.context, release);
				return;
			}
			const permission = apiKeyRoutePermissions.get(ctx.path);
			if (!permission || !ctx.headers) return;
			const session = await auth.api.getSession({
				headers: ctx.headers,
				query: { disableCookieCache: true, disableRefresh: true },
			});
			if (!session) return;
			const role = session.user.role;
			if (!roleHasPermissions({ role, permissions: [permission] })) {
				throw new APIError("FORBIDDEN", { message: "Forbidden" });
			}
		}),
		// The before hook reserved a hit on the email and IP; a successful sign-in gives it back, a failed one
		// (its `APIError` is in `ctx.context.returned`) keeps it. A sign-in refused by the before hook never
		// reaches this hook.
		after: createAuthMiddleware(async (ctx): Promise<void> => {
			if (ctx.path !== SIGN_IN_PATH) return;
			const release = signInReservations.get(ctx.context);
			signInReservations.delete(ctx.context);
			if (!isAPIError(ctx.context.returned)) release?.();
		}),
	},
	plugins: [
		jwt({
			jwt: {
				definePayload: ({ user }) => {
					return {
						id: user.id,
						role: user.role,
						permissions: getPermissionsForRole(user.role),
					};
				},
			},
			jwks: {
				rotationInterval: 60 * 60 * 24 * 30,
				gracePeriod: 60 * 60 * 24 * 2,
				keyPairConfig: {
					alg: "RS256",
				},
			},
		}),
		apiKey({
			requireName: true,
			minimumNameLength: 1,
			maximumNameLength: 64,
			enableSessionForAPIKeys: true,
			apiKeyHeaders: ["lang3s-api-key"],
			defaultPrefix: "lang3s-api-key-",
			rateLimit: {
				enabled: false,
				timeWindow: 1000 * 60,
				maxRequests: 100,
			},
		}),
		adminPlugin({
			ac: ac,
			roles: RoleObjects,
			defaultRole: "user",
			adminRoles: ["admin"],
		}),
		sveltekitCookies(getRequestEvent), // make sure this is the last plugin in the array
	],
});

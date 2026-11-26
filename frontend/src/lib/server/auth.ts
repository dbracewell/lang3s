import {
	ac,
	admin,
	analyst,
	dataLoader,
	modeller,
	type Permission,
	user,
} from "#lib/features/auth/permissions.ts";
import { roleHasPermissions } from "#lib/server/role-permissions.ts";
import {
	AUTH_DATABASE_URL,
	BETTER_AUTH_SECRET,
	ORIGIN,
} from "$app/env/private";
import { getRequestEvent } from "$app/server";
import { apiKey } from "@better-auth/api-key";
import { betterAuth } from "better-auth";
import { APIError, createAuthMiddleware } from "better-auth/api";
import { admin as adminPlugin, jwt } from "better-auth/plugins";
import { sveltekitCookies } from "better-auth/svelte-kit";
import Database from "better-sqlite3";
if (!AUTH_DATABASE_URL) throw new Error("AUTH_DATABASE_URL is not set");

export const db = new Database(AUTH_DATABASE_URL);

export function hasUsers(): boolean {
	const row = db.prepare("SELECT 1 FROM user LIMIT 1").get();
	return row !== undefined;
}

export const getPermissionsForRole = (
	userRole: string | null | undefined,
): Record<string, readonly string[]> => {
	const role = userRole ?? "user";
	if (role === "admin") {
		return admin.statements;
	} else if (role === "modeller") {
		return modeller.statements;
	} else if (role === "analyst") {
		return analyst.statements;
	} else if (role === "dataLoader") {
		return dataLoader.statements;
	}
	return user.statements;
};

/** api-key plugin routes that change keys, and the permission each one requires. */
const apiKeyRoutePermissions = new Map<string | undefined, Permission>([
	["/api-key/create", "apiKey:create"],
	["/api-key/update", "apiKey:update"],
	["/api-key/delete", "apiKey:delete"],
]);

export const auth = betterAuth({
	baseURL: ORIGIN,
	secret: BETTER_AUTH_SECRET,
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
		before: createAuthMiddleware(async (ctx): Promise<void> => {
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
			roles: {
				admin: admin,
				user: user,
				analyst: analyst,
				modeller: modeller,
				dataLoader: dataLoader,
			},
			defaultRole: "user",
			adminRoles: ["admin"],
		}),
		sveltekitCookies(getRequestEvent), // make sure this is the last plugin in the array
	],
});

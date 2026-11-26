import {
	ac,
	admin,
	analyst,
	dataLoader,
	modeller,
	user,
} from "#lib/features/auth/permissions.ts";
import {
	AUTH_DATABASE_URL,
	BETTER_AUTH_SECRET,
	ORIGIN,
} from "$app/env/private";
import { getRequestEvent } from "$app/server";
import { apiKey } from "@better-auth/api-key";
import { betterAuth } from "better-auth";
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

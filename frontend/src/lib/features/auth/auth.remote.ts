import { auth } from "#lib/server/auth.ts";
import { installAdmin } from "#lib/server/install.ts";
import { installLimiter, RATE_LIMIT_MESSAGE } from "#lib/server/rate-limit.ts";
import { roleHasPermissions } from "#lib/server/role-permissions.ts";
import { ORIGIN } from "$app/env/private";
import { command, form, getRequestEvent, query } from "$app/server";
import { error, invalid, redirect } from "@sveltejs/kit";
import { APIError } from "better-auth";
import { z } from "zod";

import {
	type Permission,
	type UserRole,
} from "#lib/features/auth/permissions.ts";
import {
	createUserSchema,
	installSchema,
	sortDirectionSchema,
	userLoginSchema,
	userSortBySchema,
} from "#lib/features/auth/schemas.ts";
import type { CurrentUser } from "#lib/features/auth/user-context.ts";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";

function requireUser() {
	const event = getRequestEvent();
	if (!event.locals.user || !event.locals.session) {
		error(401, "Unauthorized");
	}
	const currentUser = event.locals.user as CurrentUser;
	return {
		user: currentUser,
		session: event.locals.session,
		headers: event.request.headers,
	};
}

/** Like `requireUser`, but also fails with 403 unless the user's role grants `permission`. */
function requirePermission(permission: Permission) {
	const ctx = requireUser();
	if (
		!roleHasPermissions({ role: ctx.user.role, permissions: [permission] })
	) {
		error(403, "Forbidden");
	}
	return ctx;
}

/**
 * A fixed, client-safe message for a better-auth `APIError`. The error's own message may carry internal details,
 * so it is never used: `byCode` maps known `body.code` values to fixed messages, and anything else gets `fallback`.
 */
function apiErrorMessage(
	err: APIError,
	fallback: string,
	byCode: Record<string, string> = {},
): string {
	if (err.statusCode === 429) return RATE_LIMIT_MESSAGE;
	return (
		new Map<string | undefined, string>(Object.entries(byCode)).get(
			err.body?.code,
		) ?? fallback
	);
}

export const logout = command(async () => {
	const { headers } = requireUser();
	await auth.api.signOut({ headers, body: { callbackURL: ORIGIN } });
});

export const login = form(userLoginSchema, async ({ email, password }) => {
	try {
		await auth.api.signInEmail({
			body: {
				email,
				password,
				callbackURL: ORIGIN,
			},
		});
	} catch (err) {
		if (err instanceof APIError) {
			invalid(
				apiErrorMessage(err, "Sign-in failed", {
					INVALID_EMAIL_OR_PASSWORD: "Invalid email or password",
				}),
			);
		}
		throw err;
	}

	redirect(303, "/");
});

export const install = form(installSchema, async (input, issue) => {
	// Reserve an attempt before checking the passphrase, so parallel attempts cannot all pass. Only a wrong
	// passphrase keeps the reservation; any other outcome, including a thrown error, gives it back.
	const release = installLimiter.tryAcquire([
		`ip:${getRequestEvent().getClientAddress()}`,
	]);
	if (!release) invalid(RATE_LIMIT_MESSAGE);
	let wrongPassphrase = false;
	try {
		const result = await installAdmin(input);
		if (!result.ok) {
			wrongPassphrase = result.field === "passphrase";
			if (wrongPassphrase) invalid(issue.passphrase(result.message));
			invalid(result.message);
		}
	} finally {
		if (!wrongPassphrase) release();
	}
	redirect(303, "/");
});

export const getApiKeys = query(
	z.object({ offset: z.number().optional() }),
	async ({ offset = 0 }) => {
		const { headers } = requireUser();
		const keys = await auth.api.listApiKeys({
			headers,
			query: { offset, limit: PAGE_SIZE },
		});
		return {
			total: keys.total,
			keys: keys.apiKeys.map((k) => ({
				id: k.id,
				name: k.name,
				createdAt: k.createdAt,
			})),
		};
	},
);

export const deleteApiKey = form(
	z.object({ id: z.string().min(1) }),
	async ({ id }) => {
		const { headers } = requirePermission("apiKey:delete");
		try {
			const key = await auth.api.deleteApiKey({
				headers,
				body: { keyId: id },
			});
			return {
				success: key.success,
			};
		} catch (err) {
			if (err instanceof APIError) {
				invalid(apiErrorMessage(err, "Could not delete API key"));
			}
			throw err;
		}
	},
);

export const createApiKey = form(
	z.object({ name: z.string().min(1).max(64) }),
	async ({ name }) => {
		const { headers } = requirePermission("apiKey:create");
		try {
			const key = await auth.api.createApiKey({
				headers,
				body: { name },
			});
			return {
				id: key.id,
				name: key.name,
				createdAt: key.createdAt,
				key: key.key,
			};
		} catch (err) {
			if (err instanceof APIError) {
				invalid(apiErrorMessage(err, "Could not create API key"));
			}
			throw err;
		}
	},
);

export const listUsers = query(
	z.object({
		offset: z.number().optional(),
		sortBy: userSortBySchema.optional(),
		sortDirection: sortDirectionSchema.optional(),
	}),
	async ({ offset = 0, sortBy = "createdAt", sortDirection = "desc" }) => {
		const { headers } = requirePermission("user:list");
		const users = await auth.api.listUsers({
			headers,
			query: { offset, limit: PAGE_SIZE, sortBy, sortDirection },
		});
		return {
			total: users.total,
			users: users.users.map((u) => ({
				id: u.id,
				name: u.name,
				email: u.email,
				emailVerified: u.emailVerified,
				image: u.image ?? null,
				role: u.role as UserRole,
				createdAt: u.createdAt,
				updatedAt: u.updatedAt,
			})),
		};
	},
);

export const createUser = form(
	createUserSchema,
	async ({ email, password, name, role }) => {
		const { headers } = requirePermission("user:create");
		try {
			const result = await auth.api.createUser({
				headers,
				body: {
					email,
					password,
					name,
					role,
				},
			});
			return {
				success: true,
				userId: result.user.id,
			};
		} catch (err) {
			if (err instanceof APIError) {
				invalid(apiErrorMessage(err, "Could not create user"));
			}
			throw err;
		}
	},
);

export const deleteUser = form(
	z.object({ id: z.string().min(1) }),
	async ({ id }) => {
		const { headers, user } = requirePermission("user:delete");
		if (id === user.id) {
			error(403, "You cannot delete your own account");
		}
		try {
			const result = await auth.api.removeUser({
				headers,
				body: { userId: id },
			});
			return {
				success: result.success,
			};
		} catch (err) {
			if (err instanceof APIError) {
				invalid(apiErrorMessage(err, "Could not delete user"));
			}
			throw err;
		}
	},
);

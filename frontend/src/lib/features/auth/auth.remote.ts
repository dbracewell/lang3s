import { auth, db, hasUsers } from "#lib/server/auth.ts";
import { RolePermissions } from "#lib/server/role-permissions.ts";
import { ADMIN_PASSPHRASE, ORIGIN } from "$app/env/private";
import { command, form, getRequestEvent, query } from "$app/server";
import { invalid, redirect } from "@sveltejs/kit";
import { APIError } from "better-auth";
import { timingSafeEqual } from "node:crypto";
import { z } from "zod";

import type { UserRole } from "#lib/features/auth/permissions.ts";
import type { CurrentUser } from "#lib/features/auth/user-context.ts";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import { error } from "@sveltejs/kit";

let installLock: Promise<void> = Promise.resolve();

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

async function withInstallLock<T>(fn: () => Promise<T>): Promise<T> {
	const previous = installLock;
	let release!: () => void;
	installLock = new Promise<void>((resolve) => {
		release = resolve;
	});
	await previous;
	try {
		return await fn();
	} finally {
		release();
	}
}

function verifyPassphrase(input: string, expected: string): boolean {
	if (!expected) return false;
	const a = Buffer.from(input);
	const b = Buffer.from(expected);
	if (a.length !== b.length) return false;
	return timingSafeEqual(a, b);
}

export const logout = command(async () => {
	const { headers } = requireUser();
	await auth.api.signOut({ headers, body: { callbackURL: ORIGIN } });
});

export const login = form(
	z.object({ email: z.email(), password: z.string().min(8).max(16) }),
	async ({ email, password }) => {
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
				invalid(err.message);
			}
			throw err;
		}

		redirect(303, "/");
	},
);

export const install = form(
	z.object({
		email: z.email(),
		password: z.string().min(8).max(16),
		name: z.string().min(1),
		passphrase: z.string().min(1),
	}),
	async ({ email, password, name, passphrase }, issue) => {
		if (!verifyPassphrase(passphrase, ADMIN_PASSPHRASE)) {
			invalid(issue.passphrase("Invalid admin passphrase"));
		}

		await withInstallLock(async () => {
			if (hasUsers()) {
				invalid("Already installed");
			}

			try {
				const result = await auth.api.signUpEmail({
					body: {
						email,
						password,
						name,
						callbackURL: ORIGIN,
					},
				});

				db.prepare("UPDATE user SET role = 'admin' WHERE id = ?").run(
					result.user.id,
				);
			} catch (err) {
				if (err instanceof APIError) {
					invalid(err.message);
				}
				throw err;
			}
		});

		redirect(303, "/");
	},
);

export const roleHasPermissions = query(
	z.object({
		role: z.enum(["admin", "user", "analyst", "modeller", "dataLoader"]),
		permissions: z.array(z.string()),
		requireAll: z.boolean().optional(),
	}),
	async ({ role, permissions, requireAll = false }) => {
		// if (role === "admin" && RolePermissions[role]) return true;
		const pSet = new Set(permissions);
		const rSet = new Set(RolePermissions[role]);
		if (rSet.size === 0) return false;
		const intersection = pSet.intersection(rSet);
		if (requireAll) {
			return pSet.size === intersection.size;
		}
		return intersection.size > 0;
	},
);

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
		const { headers, user } = requireUser();
		if (
			!(await roleHasPermissions({
				role: user.role,
				permissions: ["apiKey:delete"],
			}))
		) {
			error(403, "Forbidden");
		}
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
				invalid(err.message);
			}
			throw err;
		}
	},
);

export const createApiKey = form(
	z.object({ name: z.string().min(1).max(64) }),
	async ({ name }) => {
		const { headers, user } = requireUser();
		if (
			!(await roleHasPermissions({
				role: user.role,
				permissions: ["apiKey:create"],
			}))
		) {
			error(403, "Forbidden");
		}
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
				invalid(err.message);
			}
			throw err;
		}
	},
);

export const listUsers = query(
	z.object({ offset: z.number().optional() }),
	async ({ offset = 0 }) => {
		const { headers, user } = requireUser();
		if (
			!(await roleHasPermissions({
				role: user.role,
				permissions: ["user:list"],
			}))
		) {
			error(403, "Forbidden");
		}
		const users = await auth.api.listUsers({
			headers,
			query: { offset, limit: PAGE_SIZE },
		});
		return {
			total: users.total,
			users: users.users.map((u) => ({
				id: u.id,
				name: u.name,
				email: u.email,
				emailVerified: u.emailVerified,
				image: u.image,
				role: u.role as UserRole,
				createdAt: u.createdAt,
				updatedAt: u.updatedAt,
			})) as CurrentUser[],
		};
	},
);

export const createUser = form(
	z.object({
		email: z.email(),
		password: z.string().min(8).max(16),
		name: z.string().min(1),
		role: z.enum(["admin", "user", "analyst", "modeller", "dataLoader"]),
	}),
	async ({ email, password, name, role }) => {
		const { headers, user } = requireUser();
		if (
			!(await roleHasPermissions({
				role: user.role,
				permissions: ["user:create"],
			}))
		) {
			error(403, "Forbidden");
		}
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
				invalid(err.message);
			}
			throw err;
		}
	},
);

export const deleteUser = form(
	z.object({ id: z.string().min(1) }),
	async ({ id }) => {
		const { headers, user } = requireUser();
		if (
			id === user.id ||
			!(await roleHasPermissions({
				role: user.role,
				permissions: ["user:delete"],
			}))
		) {
			error(403, "Forbidden");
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
				invalid(err.message);
			}
			throw err;
		}
	},
);

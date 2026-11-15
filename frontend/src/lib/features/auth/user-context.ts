import type { Permission, UserRole } from "#lib/features/auth/permissions.ts";
import { getContext, setContext } from "svelte";

export type CurrentUser = NonNullable<App.Locals["user"]> & {
	role: UserRole;
};

export type UserContext = {
	readonly current: CurrentUser;
	readonly permissions: readonly Permission[];
	/** True if the current user's role grants `permission`. UI hint only; the server enforces access. */
	can(permission: Permission): boolean;
};

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");

export function setUserContext(
	getUser: () => CurrentUser,
	getPermissions: () => readonly Permission[],
): UserContext {
	return setContext<UserContext>(USER_CONTEXT_KEY, {
		get current() {
			return getUser();
		},
		get permissions() {
			return getPermissions();
		},
		can(permission) {
			return getPermissions().includes(permission);
		},
	});
}

export function getUserContext(): UserContext {
	const context = getContext<UserContext | undefined>(USER_CONTEXT_KEY);
	if (!context) {
		throw new Error("getUserContext must be called within (main) layout");
	}
	return context;
}

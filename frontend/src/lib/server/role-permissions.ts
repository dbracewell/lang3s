import type { Permission, UserRole } from "#lib/features/auth/permissions.ts";
import {
	flattenStatements,
	resolveRole,
	RoleObjects,
	UserRoles,
} from "#lib/features/auth/permissions.ts";

/**
 * The permissions each role holds: its better-auth role statements flattened to `${asset}:${action}`, so the UI
 * grants exactly what the JWT `permissions` claim carries.
 */
export const RolePermissions: Record<UserRole, Permission[]> =
	Object.fromEntries(
		UserRoles.map((role) => [
			role,
			flattenStatements(RoleObjects[role].statements),
		]),
	) as Record<UserRole, Permission[]>;

/**
 * Returns a copy of the permissions granted to a stored role. A missing, unknown or prototype-key role gets what
 * `user` holds, the same fallback the JWT uses.
 */
export function permissionsForRole(
	role: string | null | undefined,
): Permission[] {
	return [...RolePermissions[resolveRole(role)]];
}

export function roleHasPermissions({
	role,
	permissions,
	requireAll = false,
}: {
	role: string | null | undefined;
	permissions: readonly Permission[];
	requireAll?: boolean;
}): boolean {
	const granted = new Set<Permission>(permissionsForRole(role));
	if (granted.size === 0) return false;
	return requireAll
		? permissions.every((p) => granted.has(p))
		: permissions.some((p) => granted.has(p));
}

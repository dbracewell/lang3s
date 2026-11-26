import type { Permission, UserRole } from "#lib/features/auth/permissions.ts";
import { Permissions } from "#lib/features/auth/permissions.ts";

export const RolePermissions: Record<UserRole, Permission[]> = {
	admin: [...Permissions],
	user: ["project:view"],
	analyst: [
		"project:create",
		"project:share",
		"project:update",
		"project:delete",
		"project:view",
	],
	modeller: [
		"project:create",
		"project:share",
		"project:update",
		"project:delete",
		"project:view",
		"model:create",
		"model:delete",
		"model:export",
		"apiKey:create",
		"apiKey:update",
		"apiKey:delete",
		"jobs:view",
		"jobs:create",
		"jobs:delete",
		"ontology:edit",
		"metadata:edit",
	],
	dataLoader: [
		"project:create",
		"project:share",
		"project:update",
		"project:delete",
		"project:view",
		"data:load",
		"data:update",
		"jobs:view",
		"jobs:create",
		"jobs:delete",
		"ontology:edit",
		"metadata:edit",
		"apiKey:create",
		"apiKey:update",
		"apiKey:delete",
	],
};

/** Returns the permissions granted to a stored role, or `[]` for a missing, unknown or prototype-key role. */
export function permissionsForRole(
	role: string | null | undefined,
): Permission[] {
	return typeof role === "string" && Object.hasOwn(RolePermissions, role)
		? RolePermissions[role as UserRole]
		: [];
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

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
		"apiKey:delete",
	],
};

export function roleHasPermissions({
	role,
	permissions,
	requireAll = false,
}: {
	role: UserRole;
	permissions: readonly Permission[];
	requireAll?: boolean;
}): boolean {
	const granted = new Set(RolePermissions[role] ?? []);
	if (granted.size === 0) return false;
	return requireAll
		? permissions.every((p) => granted.has(p))
		: permissions.some((p) => granted.has(p));
}

import type { UserRole } from "#lib/features/auth/permissions.ts";
import { getNavigationLinks } from "#lib/server/navigation.ts";
import { RolePermissions } from "#lib/server/role-permissions.ts";
import { redirect } from "@sveltejs/kit";
import type { LayoutServerLoad } from "./$types";

export const load: LayoutServerLoad = async ({ locals }) => {
	if (!locals.user) {
		redirect(302, "/auth");
	}

	const role = locals.user.role as UserRole | undefined;

	return {
		user: locals.user,
		permissions: role ? (RolePermissions[role] ?? []) : [],
		navigation: getNavigationLinks(role),
	};
};

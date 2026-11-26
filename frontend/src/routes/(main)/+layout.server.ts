import { getNavigationLinks } from "#lib/server/navigation.ts";
import { permissionsForRole } from "#lib/server/role-permissions.ts";
import { redirect } from "@sveltejs/kit";
import type { LayoutServerLoad } from "./$types";

export const load: LayoutServerLoad = async ({ locals }) => {
	if (!locals.user) {
		redirect(302, "/auth");
	}

	return {
		user: locals.user,
		permissions: permissionsForRole(locals.user.role),
		navigation: getNavigationLinks(locals.user.role),
	};
};

import { getNavigationLinks } from "#lib/features/common/navigation.remote.ts";
import { redirect } from "@sveltejs/kit";
import type { LayoutServerLoad } from "./$types";

export const load: LayoutServerLoad = async ({ locals }) => {
	if (!locals.user) {
		redirect(302, "/auth");
	}

	const navigation = await getNavigationLinks();

	return {
		user: locals.user,
		navigation,
	};
};

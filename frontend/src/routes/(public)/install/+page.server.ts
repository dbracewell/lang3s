import { hasUsers } from "#lib/server/auth.ts";
import { redirect } from "@sveltejs/kit";
import type { PageServerLoad } from "./$types";

export const load: PageServerLoad = ({ locals }) => {
	if (locals.user || hasUsers()) {
		redirect(302, locals.user ? "/" : "/auth");
	}
};

import { roleHasPermissions } from "#lib/features/auth/auth.remote.ts";
import {
	NAVIGATION_LINKS,
	type NavigationGroup,
	type NavigationItem,
} from "#lib/features/common/navigation.ts";
import { getRequestEvent, query } from "$app/server";

type Role = "admin" | "user" | "analyst" | "modeller" | "dataLoader";

export const getNavigationLinks = query(async () => {
	const { locals } = getRequestEvent();
	const role = locals.user?.role as Role | undefined;
	if (!role) {
		return [];
	}

	const links: NavigationGroup[] = [];
	for (const section of NAVIGATION_LINKS) {
		const hasSectionPermission =
			section.permissions == null ||
			(await roleHasPermissions({
				role,
				permissions: section.permissions,
			}));
		if (!hasSectionPermission) {
			continue;
		}

		const trimmed: NavigationItem[] = [];
		for (const link of section.links) {
			if (link.separator) {
				if (
					trimmed.length > 0 &&
					!trimmed[trimmed.length - 1].separator
				) {
					trimmed.push(link);
				}
				continue;
			}

			const hasLinkPermission =
				link.permissions == null ||
				(await roleHasPermissions({
					role,
					permissions: link.permissions,
				}));
			if (hasLinkPermission) {
				trimmed.push(link);
			}
		}

		if (trimmed.length > 0 && trimmed[trimmed.length - 1].separator) {
			trimmed.pop();
		}

		if (trimmed.length > 0) {
			links.push({ ...section, links: trimmed });
		}
	}
	return links;
});

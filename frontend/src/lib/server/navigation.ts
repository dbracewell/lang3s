import type { UserRole } from "#lib/features/auth/permissions.ts";
import {
	NAVIGATION_LINKS,
	type NavigationGroup,
	type NavigationItem,
} from "#lib/features/common/navigation.ts";
import { roleHasPermissions } from "#lib/server/role-permissions.ts";

/** Returns the navigation groups and links visible to `role`, with dangling separators removed. */
export function getNavigationLinks(
	role: UserRole | undefined,
): NavigationGroup[] {
	if (!role) return [];

	const allowed = (permissions: NavigationGroup["permissions"]) =>
		permissions == null || roleHasPermissions({ role, permissions });

	const groups: NavigationGroup[] = [];
	for (const section of NAVIGATION_LINKS) {
		if (!allowed(section.permissions)) continue;

		const links: NavigationItem[] = [];
		for (const link of section.links) {
			if (link.separator) {
				if (links.length > 0 && !links[links.length - 1].separator) {
					links.push(link);
				}
			} else if (allowed(link.permissions)) {
				links.push(link);
			}
		}

		if (links.length > 0 && links[links.length - 1].separator) {
			links.pop();
		}
		if (links.length > 0) {
			groups.push({ ...section, links });
		}
	}
	return groups;
}

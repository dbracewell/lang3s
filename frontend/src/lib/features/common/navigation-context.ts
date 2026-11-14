import type { NavigationGroup } from "#lib/features/common/navigation.ts";
import { getContext, setContext } from "svelte";

const NAVIGATION_CONTEXT_KEY = Symbol.for("lang3s:navigation");

export function setNavigationContext(getNavigation: () => NavigationGroup[]) {
	return setContext(NAVIGATION_CONTEXT_KEY, {
		get current() {
			return getNavigation();
		},
	});
}

export function getNavigationContext(): {
	readonly current: NavigationGroup[];
} {
	const context = getContext<
		{ readonly current: NavigationGroup[] } | undefined
	>(NAVIGATION_CONTEXT_KEY);
	if (!context) {
		throw new Error(
			"getNavigationContext must be called within (main) layout",
		);
	}
	return context;
}

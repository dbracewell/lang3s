import { getContext, setContext } from "svelte";

export type CurrentUser = NonNullable<App.Locals["user"]> & {
	role: "admin" | "user" | "analyst" | "modeller" | "dataLoader";
};

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");

export function setUserContext(getUser: () => CurrentUser) {
	return setContext(USER_CONTEXT_KEY, {
		get current() {
			return getUser();
		},
	});
}

export function getUserContext(): { readonly current: CurrentUser } {
	const context = getContext<{ readonly current: CurrentUser } | undefined>(
		USER_CONTEXT_KEY,
	);
	if (!context) {
		throw new Error("getUserContext must be called within (main) layout");
	}
	return context;
}

import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import type { Permission } from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import AdminPage from "./+page.svelte";

// Story 101-admin-danger-zone, criterion 2: `/admin` shows a Danger section with a destructive "Delete all documents"
// button only to users with the `document:delete-all` permission; users without it don't see the section.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");

function userContext(permissions: readonly Permission[]): UserContext {
	return {
		current: {
			id: "user-1",
			name: "Test User",
			email: "test@example.com",
			role: "admin",
		} as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
}

let queryClient: QueryClient;

async function renderPage(permissions: readonly Permission[]) {
	queryClient = new QueryClient();
	return render(
		AdminPage,
		{
			context: new Map([[USER_CONTEXT_KEY, userContext(permissions)]]),
		},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

afterEach(() => {
	queryClient?.clear();
});

describe("/admin page Danger section (criterion 2)", () => {
	it("shows the Danger section and the delete-all button to users with document:delete-all", async () => {
		await renderPage(["document:delete-all", "document:reannotate"]);

		await expect
			.element(page.getByRole("heading", { name: "Danger" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("button", { name: /Delete all documents/ }))
			.toBeVisible();
	});

	it("no longer shows the TBD placeholder", async () => {
		const screen = await renderPage(["document:delete-all"]);

		expect(screen.container.textContent).not.toContain("TBD");
	});

	it("hides the Danger section from users without document:delete-all", async () => {
		await renderPage(["document:reannotate", "ontology:edit"]);

		await expect
			.element(page.getByRole("heading", { name: "Danger" }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole("button", { name: /Delete all documents/ }))
			.not.toBeInTheDocument();
	});
});

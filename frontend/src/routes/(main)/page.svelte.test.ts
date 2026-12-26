import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import OverviewPage from "./+page.svelte";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const USER: UserContext = {
	current: {
		id: "user-1",
		name: "Analyst",
		role: "analyst",
	} as unknown as CurrentUser,
	permissions: [],
	can: () => false,
};

describe("/ page", () => {
	beforeEach(() => {
		// The requests stay open: what they show is covered by the component's tests.
		vi.stubGlobal(
			"fetch",
			vi.fn(() => new Promise<Response>(() => {})),
		);
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders the corpus overview", async () => {
		render(QueryClientProvider, {
			props: {
				client: new QueryClient(),
				children: OverviewPage as never,
			},
			context: new Map([[Symbol.for("lang3s:user"), USER]]),
		});

		await expect
			.element(
				page.getByRole("heading", {
					name: "Corpus overview",
					level: 1,
				}),
			)
			.toBeVisible();
	});
});

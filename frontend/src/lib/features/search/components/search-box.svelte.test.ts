import { tick } from "svelte";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import { SearchBox } from "#lib/features/search/index.ts";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/");
			for (const listener of listeners) {
				listener();
			}
		},
	};
});

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

vi.mock("$app/state", async () => {
	const { createSubscriber } = await import("svelte/reactivity");
	const subscribe = createSubscriber((update) => {
		navState.listeners.add(update);
		return () => navState.listeners.delete(update);
	});
	return {
		page: {
			get url() {
				subscribe();
				return navState.url;
			},
		},
	};
});

vi.mock("$app/navigation", () => ({
	goto: vi.fn(async (href: string | URL) => {
		navState.setUrl(String(href));
	}),
}));

const PARAMS = "tab=topics&offset=40&mode=keyword";

const box = () =>
	page
		.getByRole("search")
		.getByRole("searchbox", { name: "Search the corpus" });

function renderAt(url: string) {
	navState.setUrl(url);
	render(SearchBox);
}

async function submit(text: string) {
	await box().fill(text);
	await userEvent.keyboard("{Enter}");
}

beforeEach(() => {
	vi.mocked(goto).mockClear();
});

describe("SearchBox", () => {
	it.each([
		["/", "/search?q=R%26D+%231"],
		// These parameters belong to another page.
		[`/kb?q=old&${PARAMS}`, "/search?q=R%26D+%231"],
		[
			`/search?q=old&${PARAMS}`,
			"/search?q=R%26D+%231&tab=topics&mode=keyword",
		],
		// The other criteria stay, and the new text is as required as the old one.
		[
			`/search?q=old&q_required=true&c=topic!:Climate&c=entity:12&${PARAMS}`,
			"/search?q=R%26D+%231&q_required=true&c=topic!:Climate&c=entity:12&tab=topics&mode=keyword",
		],
		[
			"/search?c=text:wind&c=topic:Climate",
			"/search?q=R%26D+%231&c=text:wind&c=topic:Climate",
		],
		["/kb?q=old&q_required=true&c=topic:Climate", "/search?q=R%26D+%231"],
	])("opens the search from %s", async (from, to) => {
		renderAt(from);
		await submit("  R&D #1 ");

		await expect.poll(() => vi.mocked(goto).mock.calls).toHaveLength(1);
		const [href, options] = vi.mocked(goto).mock.calls[0];
		const url = new URL(String(href), "http://localhost");
		const expected = new URL(to, "http://localhost");
		expect(url.pathname).toBe("/search");
		// Repeated parameters keep their order.
		url.searchParams.sort();
		expected.searchParams.sort();
		expect([...url.searchParams]).toEqual([...expected.searchParams]);
		// The back button must lead to the page before.
		expect(options?.replace ?? false).toBe(false);
	});

	it.each(["", "   "])("does nothing for the query %j", async (text) => {
		renderAt("/search?q=old");
		await submit(text);

		// A later, valid query is the only one that navigates.
		await submit("new");
		await expect.poll(() => navState.url.search).toBe("?q=new");
		expect(goto).toHaveBeenCalledOnce();
	});

	it("shows the query of the search page's URL", async () => {
		renderAt("/search?q=first");
		await expect.element(box()).toHaveValue("first");

		await submit("second");
		await expect.poll(() => navState.url.search).toBe("?q=second");
		await expect.element(box()).toHaveValue("second");

		// Back
		navState.setUrl("/search?q=first");
		await expect.element(box()).toHaveValue("first");

		navState.setUrl("/kb?q=other");
		await expect.element(box()).toHaveValue("");
	});

	it.each(["tab=topics", "offset=20"])(
		"keeps text that is not submitted when the URL changes to %s",
		async (param) => {
			renderAt("/search?q=old");
			await box().fill("typed");

			navState.setUrl(`/search?q=old&${param}`);
			await tick();
			await expect.element(box()).toHaveValue("typed");
		},
	);
});

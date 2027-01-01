import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import { page as appPage } from "$app/state";
import type { Document, TextAnnotation } from "#lib/clients/core/types.gen.ts";
import DocumentView from "#lib/features/documents/components/document-view.svelte";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

vi.mock("$app/state", async () => {
	const { SvelteURL } = await import("svelte/reactivity");
	return { page: { url: new SvelteURL("http://localhost/documents/d1") } };
});

vi.mock("$app/navigation", () => ({
	goto: vi.fn(async (href: string) => {
		appUrl.search = new URL(href, appUrl).search;
	}),
}));

/** The URL that the component sees, which SvelteKit types as read-only. */
const appUrl = appPage.url as unknown as URL;

const annotation = (
	content: string,
	start: number,
	end: number,
	type_: string,
	value: string,
): TextAnnotation => ({
	id: `${type_}-${start}`,
	document_id: "d1",
	sentence_index: 0,
	source: "test",
	content,
	start,
	end,
	type_,
	value,
});

const CONTENT = "Ada Lovelace joined Acme Corp last May";
const DOCUMENT: Document = {
	id: "d1",
	title: "Report",
	text: {
		id: "t1",
		document_id: "d1",
		start: 0,
		end: 7,
		content: CONTENT,
		annotations: [
			annotation(CONTENT, 0, 7, "sentence", "sentence"),
			...CONTENT.split(" ").map((word, index) =>
				annotation(word, index, index + 1, "token", "token"),
			),
			annotation(
				"Ada Lovelace",
				0,
				2,
				"entity",
				"ALL.Entity.Physical.Person",
			),
			annotation(
				"Acme Corp",
				3,
				5,
				"entity",
				"ALL.Entity.Abstract.Social_And_Collective.Organization",
			),
			annotation("last May", 5, 7, "entity", "ALL.Entity.Abstract.Time"),
		],
	},
};

let queryClient: QueryClient;

function renderAt(search: string) {
	appUrl.search = search;
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	render(
		DocumentView,
		{ props: { documentData: DOCUMENT } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

/** The text in display order, where a shown annotation is one piece and other text is one piece per token. */
const shownPieces = () =>
	page
		.getByRole("button")
		.elements()
		.map((element) => element.textContent?.trim())
		.filter((text) => text !== "Select annotations to view");

beforeEach(() => {
	vi.mocked(goto).mockClear();
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const { pathname } = new URL(new Request(input, init).url);
			const found = pathname === "/api/py/ontology/mappings";
			return new Response(JSON.stringify(found ? { mapping: {} } : {}), {
				status: found ? 200 : 404,
				headers: { "Content-Type": "application/json" },
			});
		}),
	);
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("DocumentView", () => {
	it.each([
		[
			"the default annotation types without tags in the URL",
			"",
			["Ada Lovelace", "joined", "Acme Corp", "last", "May"],
		],
		[
			"only the annotation types in the URL",
			`?${new URLSearchParams({ tags: '["ALL.Entity.Abstract.Time"]' })}`,
			["Ada", "Lovelace", "joined", "Acme", "Corp", "last May"],
		],
	])("shows %s and does not navigate", async (_name, search, pieces) => {
		const pushState = vi.spyOn(history, "pushState");
		const replaceState = vi.spyOn(history, "replaceState");
		renderAt(search);

		await expect.poll(shownPieces).toEqual(pieces);
		// The params library navigates in a timer that it starts on mount, so it runs before this one.
		await new Promise((done) => setTimeout(done));

		// Any navigation here adds a history entry, which traps the Back button on this page.
		expect(vi.mocked(goto).mock.calls).toEqual([]);
		expect(pushState).not.toHaveBeenCalled();
		expect(replaceState).not.toHaveBeenCalled();
	});
});

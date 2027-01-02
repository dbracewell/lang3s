import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "vitest-browser-svelte";
import { page } from "vitest/browser";
import type { Document } from "#lib/clients/core/types.gen.ts";
import DocumentPage from "./+page.svelte";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

vi.mock("$app/state", () => ({
	page: { url: new URL("http://localhost/documents/d") },
}));

vi.mock("$app/navigation", () => ({ goto: vi.fn() }));

// Not safe in a URL as it is.
const ID = "d&1 #+é";
const DOCUMENT: Document = {
	id: ID,
	title: "R&D <img src=x onerror=alert(1)>",
	metadata_json: {
		language: "en",
		"mime-type": "text/plain",
		pages: 12,
		author: "<img src=x onerror=alert(2)>",
	},
	text: {
		id: "t1",
		document_id: ID,
		start: 0,
		end: 1,
		content: "Hello",
		annotations: ["sentence", "token"].map((type_) => ({
			id: type_,
			document_id: ID,
			sentence_index: 0,
			source: "test",
			content: "Hello",
			start: 0,
			end: 1,
			type_,
			value: type_,
		})),
	},
};
const BODIES: Record<string, unknown> = {
	[`/api/py/doc/${encodeURIComponent(ID)}`]: DOCUMENT,
	"/api/py/ontology/mappings": { mapping: {} },
};

let queryClient: QueryClient;

beforeEach(() => {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const body = BODIES[new URL(new Request(input, init).url).pathname];
			return new Response(JSON.stringify(body ?? {}), {
				status: body ? 200 : 404,
				headers: { "Content-Type": "application/json" },
			});
		}),
	);
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

function renderPage() {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		DocumentPage,
		{ props: { params: { id: ID }, data: {} as never } },
		{
			wrapper: QueryClientProvider,
			wrapperProps: { client: queryClient },
		},
	);
}

describe("/documents/[id] page", () => {
	it("links the document to a search for similar ones, and names it", async () => {
		const { container } = await renderPage();
		await expect
			.element(page.getByText(DOCUMENT.title).first())
			.toBeVisible();
		await expect
			.element(page.getByRole("button", { name: "Hello" }))
			.toBeVisible();

		// The sentence has its own link, which does not name the document.
		const links = page
			.getByRole("link", { name: /similar/i })
			.and(page.getByRole("link", { name: DOCUMENT.title }));
		await expect.poll(() => links.elements()).toHaveLength(1);
		const url = new URL((links.element() as HTMLAnchorElement).href);
		expect(url.pathname).toBe("/search");
		expect([...url.searchParams]).toEqual([["c", `document:${ID}`]]);
		expect(container.querySelector("img")).toBeNull();
	});

	it("shows each metadata entry with its own value, without the MIME type", async () => {
		const { container } = await renderPage();

		for (const entry of [
			/^language\s*:\s*en$/,
			/^pages\s*:\s*12$/,
			/^author\s*:\s*<img src=x onerror=alert\(2\)>$/,
		]) {
			await expect.element(page.getByText(entry)).toBeVisible();
		}
		expect(container.textContent).not.toMatch(/mime-type|text\/plain/);
		expect(container.querySelector("img")).toBeNull();
	});
});

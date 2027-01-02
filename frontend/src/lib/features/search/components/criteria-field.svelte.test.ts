import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { SearchPage } from "#lib/features/search/index.ts";

// The field that adds criteria, tested in the search page. Without text in the search box, the page itself requests
// neither topics nor entities, so all of those requests are for suggestions.

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/search");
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

type Source = "topics" | "kb-entities";
type Suggestions = (source: Source, q: string) => Response | Promise<Response>;

const HTML = "<img src=x onerror=alert(1)>";
const ENTITY = {
	id: 12,
	canonical_name: `Climeworks ${HTML}`,
	matched_name: null,
	ontology_path: "ALL.Entity.Abstract.Organization",
	ontology_name: "Organization",
	document_count: 3,
	mention_count: 4,
};

let suggestions: { source: string; q: string | null; mode: string | null }[];
let suggest: Suggestions;
let queryClient: QueryClient;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

const succeed: Suggestions = (source) =>
	json({
		items:
			source === "topics"
				? [{ name: `Climate: EU ${HTML}`, document_count: 5 }]
				: [ENTITY],
		total: 1,
	});

const field = () => page.getByRole("combobox");
const option = (name: string | RegExp) => page.getByRole("option", { name });

function renderAt(url: string) {
	navState.setUrl(url);
	queryClient = new QueryClient();
	return render(QueryClientProvider, {
		props: { client: queryClient, children: SearchPage as never },
	}).container;
}

/** The text of the option that Enter chooses. */
function activeOption(): string {
	const id = field().element().getAttribute("aria-activedescendant");
	return (id && document.getElementById(id)?.textContent) || "";
}

/** Moves to the option with the arrow keys, from wherever the field starts. */
async function moveTo(name: RegExp) {
	await expect.element(option(name)).toBeVisible();
	for (let presses = 0; presses < 4; presses++) {
		if (name.test(activeOption())) return;
		await userEvent.keyboard("{ArrowDown}");
		await tick();
	}
	expect(activeOption()).toMatch(name);
}

beforeEach(() => {
	suggestions = [];
	suggest = succeed;
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = new URL(new Request(input, init).url);
			const path = url.pathname.replace("/api/py", "");
			const source = /^\/search\/(topics|kb-entities)$/.exec(path)?.[1];
			if (source) {
				const q = url.searchParams.get("q");
				const mode = url.searchParams.get("mode");
				suggestions.push({ source, q, mode });
				return suggest(source as Source, q ?? "");
			}
			return path === `/kb/entities/${ENTITY.id}`
				? json(ENTITY)
				: json({ items: [], total: 0, missing: [] });
		}),
	);
});

afterEach(() => {
	vi.useRealTimers();
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("the field that adds criteria", () => {
	it("requests suggestions by words only, after a pause in typing", async () => {
		renderAt("/search");
		await expect.element(field()).toHaveAccessibleName(/\S/);
		vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });

		await field().fill("c");
		await vi.advanceTimersByTimeAsync(250);
		await field().fill(" cl ");
		await vi.advanceTimersByTimeAsync(250);
		expect(suggestions).toEqual([]);

		await vi.advanceTimersByTimeAsync(100);
		await expect.poll(() => suggestions).toHaveLength(2);
		expect(suggestions).toEqual(
			expect.arrayContaining([
				{ source: "topics", q: "cl", mode: "keyword" },
				{ source: "kb-entities", q: "cl", mode: "keyword" },
			]),
		);

		await field().fill("  ");
		await vi.advanceTimersByTimeAsync(1000);
		expect(suggestions).toHaveLength(2);
	});

	it.each([
		["topic", /Climate: EU/, [/topic/i], `topic:Climate: EU ${HTML}`],
		["KB entity", /Climeworks/, [/entity/i, /Organization/], "entity:12"],
		["text", /\btext\b/i, [/wind: power/], "text:wind: power"],
	])(
		"suggests a %s and adds it with the keyboard",
		async (_kind, name, details, added) => {
			renderAt("/search?tab=sentences&offset=20&c=entity!:7");
			await field().fill(" wind: power ");

			await moveTo(name);
			for (const detail of details) {
				await expect.element(option(name)).toHaveTextContent(detail);
			}
			expect(document.querySelector("img")).toBeNull();
			await userEvent.keyboard("{Enter}");

			await expect
				.poll(() => navState.url.searchParams.getAll("c"))
				.toEqual(["entity!:7", added]);
			expect(navState.url.searchParams.get("tab")).toBe("sentences");
			expect(navState.url.searchParams.has("offset")).toBe(false);
			await expect.element(field()).toHaveValue("");
			await expect.poll(() => option(/\S/).elements()).toEqual([]);
		},
	);

	it("never replaces newer suggestions with an older response", async () => {
		const old = Promise.withResolvers<void>();
		suggest = async (source, q) => {
			if (q === "old") await old.promise;
			return json({
				items:
					source === "topics"
						? [{ name: `About ${q}`, document_count: 1 }]
						: [],
				total: 1,
			});
		};
		renderAt("/search");
		await field().fill("old");
		await expect.poll(() => suggestions).toHaveLength(2);
		await field().fill("new");
		await expect.element(option(/About new/)).toBeVisible();

		old.resolve();
		// Time for the old response to arrive.
		await new Promise((resolve) => setTimeout(resolve, 100));
		await expect.element(option(/About new/)).toBeVisible();
		expect(option(/About old/).elements()).toEqual([]);
	});

	it.each([
		[500, "secret dsn"],
		// What is typed may not be a complete query yet.
		[422, "A quote is not closed"],
	])("adds text when the suggestions fail with %s", async (code, detail) => {
		suggest = () => json({ detail, code }, code);
		renderAt("/search");
		await field().fill('"wind');
		await expect.poll(() => suggestions.length).toBeGreaterThan(1);
		await expect.poll(() => queryClient.isFetching()).toBe(0);
		// The page hears of the failures in a timeout.
		await new Promise((resolve) => setTimeout(resolve));
		await tick();
		expect(document.body.textContent).not.toContain(detail);

		await option(/\btext\b/i).click();
		await expect
			.poll(() => navState.url.searchParams.getAll("c"))
			.toEqual(['text:"wind']);
	});

	it("adds the text when Enter follows at once", async () => {
		suggest = () => new Promise<Response>(() => {});
		renderAt("/search");
		await field().fill("wind");
		await userEvent.keyboard("{Enter}");

		await expect
			.poll(() => navState.url.searchParams.getAll("c"))
			.toEqual(["text:wind"]);
		await expect.element(field()).toHaveValue("");
	});

	it("explains that a text is too long, and does not add it", async () => {
		const container = renderAt("/search");
		await expect.element(field()).toBeVisible();
		vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });

		await field().fill("x".repeat(501));
		await expect.poll(() => container.textContent).toMatch(/500|too long/i);
		await vi.advanceTimersByTimeAsync(1000);
		await userEvent.keyboard("{Enter}");
		await tick();
		expect(suggestions).toEqual([]);
		expect(navState.url.search).toBe("");
	});

	it("is disabled by the 20th criterion, and the focus moves to the list", async () => {
		const params = new URLSearchParams(
			Array.from({ length: 19 }, (_, index) => ["c", `topic:T${index}`]),
		);
		renderAt(`/search?${params}`);
		await field().fill("last");
		await userEvent.keyboard("{Enter}");

		await expect
			.poll(() => navState.url.searchParams.getAll("c"))
			.toHaveLength(20);
		await expect.element(field()).toBeDisabled();
		await expect
			.poll(() => document.activeElement?.matches("li :enabled"))
			.toBe(true);
	});
});

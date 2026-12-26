import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import type { Permission } from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import { DocumentsExplorer } from "#lib/features/documents/index.ts";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/documents");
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
			state: {},
			shallow: undefined,
		},
	};
});

vi.mock("$app/navigation", () => ({
	goto: vi.fn(async (href: string | URL) => {
		navState.setUrl(String(href));
	}),
}));

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");
const SERVER_SECRET = "sqlalchemy.exc.OperationalError: secret dsn";
const BOTH = "/documents?topic=Climate&kb_id=12";
const NO_MATCHES = /no (matches|matching documents|documents match)/i;

type Params = Record<string, string>;
type Responder = (params: Params) => Response | Promise<Response>;

let documentRequests: Params[] = [];
let entityRequests: string[] = [];
let respondDocuments: Responder;
let respondEntity: () => Response | Promise<Response>;
let queryClient: QueryClient;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

const fail = () => json({ code: 500, reason: SERVER_SECRET }, 500);
const never = () => new Promise<Response>(() => {});

function documentPage(
	total: number,
	titles: string[] = ["Alpha report"],
	nextCursor: number | null = null,
): Response {
	return json({
		items: titles.map((title) => ({ id: title, title, snippet: "Text" })),
		total,
		next_cursor: nextCursor,
	});
}

/** A complete profile, because the generated client validates it. */
function entityProfile(name: string): Response {
	return json({
		id: 12,
		canonical_name: name,
		ontology_path: "ALL.Entity.Abstract.Organization",
		ontology_name: "Organization",
		mention_count: 14,
		document_count: 3,
	});
}

/** 1,234 documents, of which 3 match any filter. */
const respondByFilter: Responder = ({ topic, kb_id }) =>
	documentPage(topic || kb_id ? 3 : 1234);

function renderAt(url: string, permissions: readonly Permission[] = []) {
	navState.setUrl(url);
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	const user: UserContext = {
		current: { id: "user-1", role: "analyst" } as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
	return render(QueryClientProvider, {
		props: { client: queryClient, children: DocumentsExplorer as never },
		context: new Map([[USER_CONTEXT_KEY, user]]),
	}).container;
}

const button = (name: string) =>
	page.getByRole("button", { name, exact: true });
const heading = (name: string) =>
	page.getByRole("heading", { level: 1, name, exact: true });

/** The filters of a request, without the paging. */
function filtersOf(params: Params | undefined): Params {
	return Object.fromEntries(
		Object.entries(params ?? {}).filter(
			([name]) => name !== "cursor" && name !== "limit",
		),
	);
}

function clearButtons(): string[] {
	return [
		"Clear topic filter",
		"Clear entity filter",
		"Clear filters",
	].filter((name) => button(name).elements().length > 0);
}

/** Where the last `goto` went, which must add a history entry so that Back works. */
function lastNavigation(): { path: string; params: Params } {
	const [href, options] = vi.mocked(goto).mock.lastCall ?? [""];
	expect(options?.replaceState ?? false).toBe(false);
	const url = new URL(String(href), "http://localhost");
	return {
		path: url.pathname,
		params: Object.fromEntries(url.searchParams),
	};
}

beforeEach(() => {
	vi.mocked(goto).mockClear();
	documentRequests = [];
	entityRequests = [];
	respondDocuments = respondByFilter;
	respondEntity = () => entityProfile("Acme Corp");
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = new URL(new Request(input, init).url);
			const path = url.pathname.replace("/api/py", "");
			if (path === "/doc") {
				const params = Object.fromEntries(url.searchParams);
				documentRequests.push(params);
				return respondDocuments(params);
			}
			if (path.startsWith("/kb/entities/")) {
				entityRequests.push(path);
				return respondEntity();
			}
			return fail();
		}),
	);
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("DocumentsExplorer", () => {
	it.each([
		["without filters", "/documents"],
		["with only invalid filters", "/documents?topic=&kb_id=abc"],
	])("lists all documents %s", async (_name, url) => {
		renderAt(url, ["document:reannotate"]);

		await expect.element(heading("1,234 Total Documents")).toBeVisible();
		await expect
			.element(page.getByRole("link", { name: "Alpha report" }))
			.toBeVisible();
		await expect.element(button("Reannotate all")).toBeVisible();
		expect(documentRequests.map(filtersOf)).toEqual([{}]);
		expect(entityRequests).toEqual([]);
		expect(clearButtons()).toEqual([]);
	});

	it("filters by both URL values and names them", async () => {
		const container = renderAt(BOTH, ["document:reannotate"]);

		await expect.element(heading("3 matching documents")).toBeVisible();
		await expect.element(page.getByText("Climate")).toBeVisible();
		await expect.element(page.getByText("Acme Corp")).toBeVisible();
		expect(container.textContent).not.toContain("Entity 12");
		expect(documentRequests.map(filtersOf)).toEqual([
			{ topic: "Climate", kb_id: "12" },
		]);
		expect(entityRequests).toEqual(["/kb/entities/12"]);
		expect(clearButtons()).toEqual([
			"Clear topic filter",
			"Clear entity filter",
		]);
		// It would reannotate every stored document, not only the matching ones.
		expect(button("Reannotate all").elements()).toEqual([]);
	});

	it("ignores one invalid value and keeps the other filter", async () => {
		respondDocuments = () => documentPage(1);
		renderAt("/documents?topic=Climate&kb_id=0");

		await expect.element(heading("1 matching document")).toBeVisible();
		expect(documentRequests.map(filtersOf)).toEqual([{ topic: "Climate" }]);
		expect(entityRequests).toEqual([]);
		expect(clearButtons()).toEqual(["Clear topic filter"]);
	});

	it("strips unsafe characters from the shown names but not from the request", async () => {
		const topic = "R&D #1 Cli\u202Emate\u0007";
		respondEntity = () => entityProfile("Ac\u2066me\u0007");
		const container = renderAt(
			`/documents?${new URLSearchParams({ topic, kb_id: "12" })}`,
		);

		await expect.element(page.getByText("R&D #1 Climate")).toBeVisible();
		await expect.element(page.getByText("Acme")).toBeVisible();
		for (const character of ["\u202E", "\u2066", "\u0007"]) {
			expect(container.textContent).not.toContain(character);
		}
		expect(filtersOf(documentRequests[0])).toEqual({ topic, kb_id: "12" });
	});

	it.each<[string, () => Response | Promise<Response>]>([
		["is loading", never],
		["could not be loaded", fail],
	])("shows the entity's id while its name %s", async (_name, respond) => {
		respondEntity = respond;
		const container = renderAt("/documents?kb_id=12");

		await expect.element(heading("3 matching documents")).toBeVisible();
		await expect.poll(() => entityRequests).toHaveLength(1);
		await expect.element(page.getByText("Entity 12")).toBeVisible();
		expect(container.textContent).not.toContain(SERVER_SECRET);
	});

	it("keeps the filters and the first page's total when loading more", async () => {
		respondDocuments = ({ cursor }) =>
			cursor === "2"
				? documentPage(0, ["Beta memo"])
				: documentPage(26, ["Alpha report"], 2);
		renderAt(BOTH);

		await expect
			.element(page.getByRole("link", { name: "Beta memo" }))
			.toBeVisible();
		await expect.element(heading("26 matching documents")).toBeVisible();
		expect(documentRequests).toMatchObject([
			{ cursor: "1", topic: "Climate", kb_id: "12" },
			{ cursor: "2", topic: "Climate", kb_id: "12" },
		]);
	});

	it("keeps the loaded documents when loading more fails, and retries only on click", async () => {
		const cursors = () => documentRequests.map(({ cursor }) => cursor);
		// An automatic retry would stay pending, so that it cannot be missed below.
		respondDocuments = ({ cursor }) => {
			if (cursor !== "2") return documentPage(26, ["Alpha report"], 2);
			return cursors().length === 2 ? fail() : never();
		};
		const container = renderAt("/documents?topic=Climate");
		const firstDocument = page.getByRole("link", { name: "Alpha report" });

		await expect.element(page.getByRole("alert")).toBeVisible();
		// A retry starts in the same update that shows the error.
		expect(queryClient.isFetching()).toBe(0);
		await expect.element(button("Load more")).toBeEnabled();
		expect(cursors()).toEqual(["1", "2"]);
		await expect.element(firstDocument).toBeVisible();
		await expect.element(heading("26 matching documents")).toBeVisible();
		expect(container.textContent).not.toContain(SERVER_SECRET);

		respondDocuments = () => documentPage(0, ["Beta memo"]);
		await button("Load more").click();
		await expect
			.element(page.getByRole("link", { name: "Beta memo" }))
			.toBeVisible();
		await expect.element(firstDocument).toBeVisible();
		await expect.element(heading("26 matching documents")).toBeVisible();
		expect(cursors()).toEqual(["1", "2", "2"]);
		expect(page.getByRole("alert").elements()).toEqual([]);
	});

	it.each<[string, Params, string]>([
		["Clear topic filter", { kb_id: "12" }, "Clear entity filter"],
		["Clear entity filter", { topic: "Climate" }, "Clear topic filter"],
	])("%s keeps the other filter", async (name, rest, remaining) => {
		renderAt(BOTH);
		await button(name).click();

		await expect
			.poll(() => filtersOf(documentRequests.at(-1)))
			.toEqual(rest);
		await expect.poll(clearButtons).toEqual([remaining]);
		expect(goto).toHaveBeenCalledOnce();
		expect(lastNavigation()).toEqual({ path: "/documents", params: rest });

		// Back
		navState.setUrl(BOTH);
		await expect
			.poll(clearButtons)
			.toEqual(["Clear topic filter", "Clear entity filter"]);
	});

	it("offers to clear all filters when nothing matches", async () => {
		respondDocuments = ({ topic }) =>
			topic ? documentPage(0, []) : documentPage(1234);
		renderAt(BOTH);

		await expect.element(page.getByText(NO_MATCHES)).toBeVisible();
		await expect.element(heading("0 matching documents")).toBeVisible();
		await button("Clear filters").click();

		await expect.element(heading("1,234 Total Documents")).toBeVisible();
		expect(goto).toHaveBeenCalledOnce();
		expect(lastNavigation()).toEqual({ path: "/documents", params: {} });
		expect(clearButtons()).toEqual([]);
		expect(page.getByText(NO_MATCHES).elements()).toEqual([]);
	});

	it("does not blame filters when there are no documents at all", async () => {
		respondDocuments = () => documentPage(0, []);
		renderAt("/documents");

		await expect.element(heading("0 Total Documents")).toBeVisible();
		expect(page.getByText(NO_MATCHES).elements()).toEqual([]);
		expect(clearButtons()).toEqual([]);
	});

	it("claims no count or missing matches while loading", async () => {
		respondDocuments = never;
		const container = renderAt(BOTH);

		await expect.poll(() => documentRequests).toHaveLength(1);
		await expect
			.poll(clearButtons)
			.toEqual(["Clear topic filter", "Clear entity filter"]);
		expect(container.textContent).not.toMatch(/\b0\b/);
		expect(container.textContent).not.toMatch(NO_MATCHES);
	});

	it("shows the loading state instead of the old list while a new filter loads", async () => {
		const trade = Promise.withResolvers<Response>();
		respondDocuments = ({ topic }) =>
			topic === "Trade" ? trade.promise : documentPage(3);
		const container = renderAt("/documents?topic=Climate");
		const oldDocument = page.getByRole("link", { name: "Alpha report" });
		await expect.element(heading("3 matching documents")).toBeVisible();
		await expect.element(oldDocument).toBeVisible();

		navState.setUrl("/documents?topic=Trade");
		await expect.poll(() => documentRequests).toHaveLength(2);
		await expect.element(page.getByText("Trade")).toBeVisible();
		await expect.element(page.getByRole("status")).toBeVisible();
		expect(oldDocument.elements()).toEqual([]);
		expect(container.textContent).not.toMatch(/\b[03]\b/);
		expect(container.textContent).not.toMatch(NO_MATCHES);

		trade.resolve(documentPage(2, ["Beta memo"]));
		await expect.element(heading("2 matching documents")).toBeVisible();
		await expect
			.element(page.getByRole("link", { name: "Beta memo" }))
			.toBeVisible();
		expect(oldDocument.elements()).toEqual([]);
		expect(page.getByRole("status").elements()).toEqual([]);
	});

	it.each([
		["/documents", "1,234 Total Documents"],
		[BOTH, "3 matching documents"],
	])(
		"shows a generic error for %s and recovers with Retry",
		async (url, loaded) => {
			respondDocuments = fail;
			const container = renderAt(url);

			await expect.element(button("Retry")).toBeVisible();
			expect(container.textContent).not.toContain(SERVER_SECRET);
			expect(container.textContent).not.toMatch(/\b0\b/);
			expect(container.textContent).not.toMatch(NO_MATCHES);

			respondDocuments = respondByFilter;
			await button("Retry").click();
			await expect.element(heading(loaded)).toBeVisible();
			expect(button("Retry").elements()).toEqual([]);
		},
	);

	it("clears the ticked documents when the filter changes", async () => {
		const checkbox = page.getByRole("checkbox", {
			name: "Select Alpha report",
		});
		renderAt("/documents?topic=Climate", ["document:reannotate"]);
		await checkbox.click();
		await expect.element(button("Reannotate selected")).toBeEnabled();

		// Both filters are loaded once, so that going back shows the cached list at once.
		navState.setUrl("/documents?topic=Trade");
		await expect.poll(() => documentRequests).toHaveLength(2);
		await expect.element(checkbox).not.toBeChecked();
		await expect.element(button("Reannotate selected")).toBeDisabled();

		await checkbox.click();
		await expect.element(button("Reannotate selected")).toBeEnabled();
		navState.setUrl("/documents?topic=Climate");
		await expect.element(checkbox).not.toBeChecked();
		await expect.element(button("Reannotate selected")).toBeDisabled();
	});
});

import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import CountsExplorer from "#lib/features/analytics/components/counts-explorer.svelte";
import * as analytics from "#lib/features/analytics/index.ts";
import { CountsExplorer as BarrelExplorer } from "#lib/features/analytics/index.ts";

// Story 079-analytics-counts-page-categories. `fetch` is stubbed, so the real generated client and `#lib/api.ts`
// run; the tests assert on request URLs and query parameters, not on generated function names.
//   criterion 1: the explorer calls GET /analytics/counts (not /analytics/annotations/counts). There are no
//                group_by checkboxes and no Depth, Type or Limit inputs, and no request sends group_by,
//                node_depth, type or limit (the page size is the API default). The barrel exports CountsExplorer
//                and no longer exports AnnotationCountsExplorer.
//   criterion 2: a native "Category" select (Ontology nodes, Annotation metadata, Sentence metadata, Document
//                metadata; no topic) and a native "Unit" select (Mentions, Sentences, Documents) whose disallowed
//                units are disabled; changing to a category that does not allow the unit selects the finest
//                allowed one. Defaults: Ontology nodes, Mentions, All nodes.
//   criterion 3: for a metadata category, a native "Key" select lists the names of the matching source from
//                GET /metadata (sorted), starts on an empty placeholder, and no counts request is sent until a key
//                is chosen; changing the category clears the key. For Ontology nodes, "All nodes" / "Specific
//                nodes" radios; specific nodes are path inputs ("Node path N") with "Add path" (disabled at 50)
//                and "Remove path N" buttons; an invalid path shows an inline role=alert message tied to its input
//                (aria-invalid, aria-describedby); no request while any path is invalid or no non-blank path is
//                given; valid paths are sent trimmed as repeated `nodes` params; blank paths are ignored.
//   criterion 4: the table has label, item and count columns; item is shown only when it differs from label
//                (else an empty cell); values are text (no element injected). "Previous" / "Next" buttons follow
//                previous_cursor / next_cursor, "Page X of Y" comes from the cursor and total_pages, and changing
//                category, unit, key, node mode or paths returns to the first page.
//   criterion 5: a 404 shows "No ontology node or metadata key has that name."; other errors (500, plain-text
//                502, network failure) show "Failed to load counts." without the body; no items shows
//                "No results.".
// Review items (approved by the human after Phase 4):
//   T1: a failed GET /metadata (500 or network failure) with a metadata category selected shows a role=alert
//       "Failed to load metadata keys." without the body, and sends no counts request.
//   T2: "Remove path 1" is disabled while it is the only path, and the remove buttons are enabled with two or more.
//   T3: removing a path on page 2 returns to page 1.
//   T4: choosing the empty key placeholder again sends nothing and shows "Choose a key to see counts.".
//   T5: Previous and Next send the server's previous_cursor / next_cursor, not the cursor plus or minus one.
//   D1: an invalid filled-in path shows "Fix the invalid node path to see counts." instead of "Enter one or more
//       node paths to see counts."; with no non-blank path the "Enter one or more" prompt stays.
//
// Story 084-analytics-pages-topic-category (updates the story 079 "no topic" category test):
//   criterion 1: the Category select offers "Topics" (`topic`) last, after Ontology nodes and the metadata
//                categories; selecting it sends category=topic with no key and no nodes (even after Specific nodes
//                with a path, or a metadata key, were chosen before).
//   criterion 2: with Topics selected the Key select and the node controls (All/Specific radios, path inputs, Add
//                path) are hidden; the Unit select enables only Sentences and Documents, and Mentions falls back to
//                Sentences.
//   criterion 4: topic rows show the topic name (label) only, never the topic id (item), rendered as text.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const COUNTS_PATH = "/api/py/analytics/counts";
const METADATA_PATH = "/api/py/metadata";
const SECRET = "SECRET-psql-password-4f9a";
const ERROR_TEXT = "Failed to load counts.";
const NOT_FOUND_TEXT = "No ontology node or metadata key has that name.";
const EMPTY_TEXT = "No results.";
const METADATA_ERROR_TEXT = "Failed to load metadata keys.";
const KEY_PROMPT = "Choose a key to see counts.";
const ENTER_PATHS_PROMPT = "Enter one or more node paths to see counts.";
const FIX_PATH_PROMPT = "Fix the invalid node path to see counts.";
const NODE_MESSAGE =
	"Node must be labels of letters, digits, _ and - separated by ., at most 255 characters.";
const ALLOWED_PARAMS = new Set(["category", "unit", "key", "nodes", "cursor"]);

type Item = { item: string; label: string; count: number };

let countsRequests: URL[] = [];
let metadataRequests = 0;
let otherRequests: string[] = [];
let responder: (url: URL) => Response | Promise<Response>;
let metadataResponder: () => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function pageOf(
	items: Item[],
	{
		total = items.length,
		total_pages = items.length ? 1 : 0,
		next_cursor = null as number | null,
		previous_cursor = null as number | null,
	} = {},
) {
	return { items, total, total_pages, next_cursor, previous_cursor };
}

const DEFAULT_ITEMS: Item[] = [
	{ item: "ALL.Entity.Person", label: "Person", count: 12 },
	{ item: "PERSON", label: "PERSON", count: 3 },
];

function defaultResponder(): Response {
	return json(pageOf(DEFAULT_ITEMS));
}

/** Three pages; each response follows the requested cursor. */
function pagedResponder(url: URL): Response {
	const cursor = Number(url.searchParams.get("cursor") ?? "1");
	return json(
		pageOf(
			[
				{
					item: `item-${cursor}`,
					label: `label-${cursor}`,
					count: cursor,
				},
			],
			{
				total: 3,
				total_pages: 3,
				next_cursor: cursor < 3 ? cursor + 1 : null,
				previous_cursor: cursor > 1 ? cursor - 1 : null,
			},
		),
	);
}

let nextId = 0;
function metadataEntry(
	source: "annotation" | "sentence" | "document",
	name: string,
) {
	nextId += 1;
	const id = `00000000-0000-4000-8000-${String(nextId).padStart(12, "0")}`;
	return [id, { id, source, name, data_type: "string" }] as const;
}

/** Names are registered out of order so the tests can check sorting. */
const METADATA = {
	annotations: Object.fromEntries([
		metadataEntry("annotation", "sentiment"),
		metadataEntry("annotation", "confidence"),
	]),
	sentences: Object.fromEntries([
		metadataEntry("sentence", "polarity"),
		metadataEntry("sentence", "length"),
	]),
	documents: Object.fromEntries([
		metadataEntry("document", "year"),
		metadataEntry("document", "author"),
		metadataEntry("document", "genre"),
	]),
};

function stubFetch() {
	countsRequests = [];
	metadataRequests = 0;
	otherRequests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method === "GET" && url.pathname === COUNTS_PATH) {
				countsRequests.push(url);
				return responder(url);
			}
			if (request.method === "GET" && url.pathname === METADATA_PATH) {
				metadataRequests += 1;
				return metadataResponder();
			}
			otherRequests.push(`${request.method} ${url.pathname}`);
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const lastRequest = () => countsRequests[countsRequests.length - 1]!;
const param = (url: URL, name: string) => url.searchParams.get(name);
const cursorOf = (url: URL) => url.searchParams.get("cursor") ?? "1";
const nodesOf = (url: URL) => url.searchParams.getAll("nodes");

/** Lets pending effects and fetches run, so "no new request" checks are meaningful. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 150));

let queryClient: QueryClient;

async function renderExplorer(component = CountsExplorer) {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		component,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

const categorySelect = () => page.getByLabelText("Category", { exact: true });
const unitSelect = () => page.getByLabelText("Unit", { exact: true });
const keySelect = () => page.getByLabelText("Key", { exact: true });
const allNodes = () => page.getByRole("radio", { name: "All nodes" });
const specificNodes = () => page.getByRole("radio", { name: "Specific nodes" });
const pathInput = (n: number) =>
	page.getByLabelText(`Node path ${n}`, { exact: true });
const addPath = () => page.getByRole("button", { name: "Add path" });
const removePath = (n: number) =>
	page.getByRole("button", { name: `Remove path ${n}` });
const previousButton = () => page.getByRole("button", { name: "Previous" });
const nextButton = () => page.getByRole("button", { name: "Next" });

function selectOptions(locator: ReturnType<typeof categorySelect>) {
	const select = locator.element() as HTMLSelectElement;
	return [...select.options].map((o) => ({
		value: o.value,
		text: o.textContent?.trim() ?? "",
		disabled: o.disabled,
	}));
}

function headers(container: HTMLElement): string[] {
	return [...container.querySelectorAll("thead th")].map(
		(th) => th.textContent?.trim().toLowerCase() ?? "",
	);
}

function bodyRows(container: HTMLElement): string[][] {
	return [...container.querySelectorAll("tbody tr")].map((tr) =>
		[...tr.querySelectorAll("td")].map(
			(td) => td.textContent?.trim() ?? "",
		),
	);
}

async function waitForFirstRequest() {
	await expect.poll(() => countsRequests.length).toBeGreaterThanOrEqual(1);
}

/** Waits until the first response is rendered, so later request counts are stable. */
async function waitForTable(container: HTMLElement) {
	await waitForFirstRequest();
	await expect.poll(() => bodyRows(container).length).toBeGreaterThan(0);
}

/** Waits until the Key select lists `name` (the metadata has loaded). */
async function waitForKey(name: string) {
	await expect.element(keySelect()).toBeVisible();
	await expect
		.poll(() => selectOptions(keySelect()).map((o) => o.value))
		.toContain(name);
}

function expectOnlyAllowedParams() {
	for (const url of countsRequests) {
		for (const name of url.searchParams.keys()) {
			expect(ALLOWED_PARAMS.has(name), `unexpected param ${name}`).toBe(
				true,
			);
		}
	}
}

beforeEach(() => {
	responder = defaultResponder;
	metadataResponder = () => json(METADATA);
	stubFetch();
});

afterEach(() => {
	vi.unstubAllGlobals();
	queryClient?.clear();
});

describe("CountsExplorer", () => {
	describe("barrel and old controls (criterion 1)", () => {
		it("is exported from the analytics feature barrel", async () => {
			expect(BarrelExplorer).toBe(CountsExplorer);
			await renderExplorer(BarrelExplorer);
			await expect.element(categorySelect()).toBeVisible();
		});

		it("the barrel no longer exports AnnotationCountsExplorer", () => {
			expect(analytics).not.toHaveProperty("AnnotationCountsExplorer");
		});

		it("calls GET /analytics/counts, not the old annotation counts endpoint", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			expect(countsRequests[0]!.pathname).toBe(COUNTS_PATH);
			expect(countsRequests[0]!.origin).toBe("http://backend.test");
			expect(otherRequests).not.toContain(
				"GET /api/py/analytics/annotations/counts",
			);
		});

		it("has no group_by checkboxes and no Depth, Type or Limit inputs", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			expect(page.getByRole("checkbox").elements()).toHaveLength(0);
			for (const label of ["Depth", "Type", "Limit", "Node"]) {
				expect(
					page.getByLabelText(label, { exact: true }).elements(),
				).toHaveLength(0);
			}
		});

		it("sends only category, unit, key, nodes and cursor, never group_by, node_depth, type or limit", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await unitSelect().selectOptions("document");
			await specificNodes().click();
			await pathInput(1).fill("ALL.Entity");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			await keySelect().selectOptions("sentiment");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("sentiment");
			expectOnlyAllowedParams();
			for (const url of countsRequests) {
				for (const name of [
					"group_by",
					"node_depth",
					"type",
					"limit",
				]) {
					expect(url.searchParams.has(name)).toBe(false);
				}
			}
		});
	});

	describe("category and unit (criterion 2)", () => {
		it("offers the five categories with labels, Topics last (story 084, criterion 1)", async () => {
			await renderExplorer();
			await expect.element(categorySelect()).toBeVisible();
			expect(
				selectOptions(categorySelect()).map(({ value, text }) => ({
					value,
					text,
				})),
			).toEqual([
				{ value: "node", text: "Ontology nodes" },
				{ value: "annotation_metadata", text: "Annotation metadata" },
				{ value: "sentence_metadata", text: "Sentence metadata" },
				{ value: "document_metadata", text: "Document metadata" },
				{ value: "topic", text: "Topics" },
			]);
		});

		it("offers the three units with labels", async () => {
			await renderExplorer();
			await expect.element(unitSelect()).toBeVisible();
			expect(
				selectOptions(unitSelect()).map(({ value, text }) => ({
					value,
					text,
				})),
			).toEqual([
				{ value: "mention", text: "Mentions" },
				{ value: "sentence", text: "Sentences" },
				{ value: "document", text: "Documents" },
			]);
		});

		it("defaults to Ontology nodes, Mentions and All nodes, and sends that first", async () => {
			await renderExplorer();
			await expect.element(categorySelect()).toHaveValue("node");
			await expect.element(unitSelect()).toHaveValue("mention");
			await expect.element(allNodes()).toBeChecked();
			await expect.element(specificNodes()).not.toBeChecked();
			await waitForFirstRequest();
			const first = countsRequests[0]!;
			expect(param(first, "category")).toBe("node");
			expect(param(first, "unit")).toBe("mention");
			expect(first.searchParams.has("nodes")).toBe(false);
			expect(first.searchParams.has("key")).toBe(false);
			expect(cursorOf(first)).toBe("1");
		});

		it.each([
			["node", ["mention", "sentence", "document"]],
			["annotation_metadata", ["mention", "sentence", "document"]],
			["sentence_metadata", ["sentence", "document"]],
			["document_metadata", ["document"]],
			["topic", ["sentence", "document"]],
		] as const)(
			"enables only the units %s allows",
			async (category, allowed) => {
				await renderExplorer();
				await categorySelect().selectOptions(category);
				await expect.element(categorySelect()).toHaveValue(category);
				await expect
					.poll(() =>
						selectOptions(unitSelect())
							.filter((o) => !o.disabled)
							.map((o) => o.value),
					)
					.toEqual([...allowed]);
				// Every unit stays listed; disallowed ones are disabled, not removed.
				expect(selectOptions(unitSelect())).toHaveLength(3);
			},
		);

		it("falls back from Mentions to Documents for Document metadata", async () => {
			await renderExplorer();
			await expect.element(unitSelect()).toHaveValue("mention");
			await categorySelect().selectOptions("document_metadata");
			await expect.element(unitSelect()).toHaveValue("document");
		});

		it("falls back from Mentions to Sentences (the finest allowed) for Sentence metadata", async () => {
			await renderExplorer();
			await categorySelect().selectOptions("sentence_metadata");
			await expect.element(unitSelect()).toHaveValue("sentence");
		});

		it("falls back from Sentences to Documents for Document metadata", async () => {
			await renderExplorer();
			await unitSelect().selectOptions("sentence");
			await categorySelect().selectOptions("document_metadata");
			await expect.element(unitSelect()).toHaveValue("document");
		});

		it("keeps an allowed unit when the category changes", async () => {
			await renderExplorer();
			await unitSelect().selectOptions("document");
			await categorySelect().selectOptions("sentence_metadata");
			await expect.element(unitSelect()).toHaveValue("document");
			await categorySelect().selectOptions("node");
			await expect.element(unitSelect()).toHaveValue("document");
		});

		it("sends the chosen unit", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await unitSelect().selectOptions("sentence");
			await expect
				.poll(() => param(lastRequest(), "unit"))
				.toBe("sentence");
			expect(param(lastRequest(), "category")).toBe("node");
		});

		it("sends the fallback unit with a metadata key", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("document_metadata");
			await waitForKey("author");
			await keySelect().selectOptions("author");
			await expect.poll(() => param(lastRequest(), "key")).toBe("author");
			expect(param(lastRequest(), "category")).toBe("document_metadata");
			expect(param(lastRequest(), "unit")).toBe("document");
		});
	});

	describe("metadata key (criterion 3)", () => {
		it("shows no Key select for Ontology nodes", async () => {
			await renderExplorer();
			await expect.element(categorySelect()).toBeVisible();
			expect(
				page.getByLabelText("Key", { exact: true }).elements(),
			).toHaveLength(0);
		});

		it.each([
			["annotation_metadata", ["confidence", "sentiment"]],
			["sentence_metadata", ["length", "polarity"]],
			["document_metadata", ["author", "genre", "year"]],
		] as const)(
			"lists the sorted %s names after an empty placeholder",
			async (category, names) => {
				await renderExplorer();
				await categorySelect().selectOptions(category);
				await waitForKey(names[0]);
				await expect.element(keySelect()).toHaveValue("");
				const options = selectOptions(keySelect());
				expect(options[0]!.value).toBe("");
				expect(options.slice(1).map((o) => o.value)).toEqual([
					...names,
				]);
				expect(options.slice(1).map((o) => o.text)).toEqual([...names]);
				expect(metadataRequests).toBeGreaterThanOrEqual(1);
			},
		);

		it("hides the node choice for a metadata category", async () => {
			await renderExplorer();
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			expect(allNodes().elements()).toHaveLength(0);
			expect(specificNodes().elements()).toHaveLength(0);
		});

		it.each([
			["annotation_metadata", "sentiment"],
			["sentence_metadata", "polarity"],
			["document_metadata", "year"],
		] as const)(
			"sends no request for %s until a key is chosen, then sends key %s",
			async (category, key) => {
				const { container } = await renderExplorer();
				await waitForTable(container);
				const before = countsRequests.length;

				await categorySelect().selectOptions(category);
				await waitForKey(key);
				await settle();
				expect(countsRequests.length).toBe(before);

				await keySelect().selectOptions(key);
				await expect
					.poll(() => countsRequests.length)
					.toBeGreaterThan(before);
				const sent = lastRequest();
				expect(param(sent, "category")).toBe(category);
				expect(param(sent, "key")).toBe(key);
				expect(sent.searchParams.has("nodes")).toBe(false);
				expect(
					countsRequests
						.slice(before)
						.every((r) => param(r, "key") === key),
				).toBe(true);
			},
		);

		it("clears the key when the category changes and waits for a new one", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			await keySelect().selectOptions("sentiment");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("sentiment");
			const before = countsRequests.length;

			await categorySelect().selectOptions("sentence_metadata");
			await waitForKey("polarity");
			await expect.element(keySelect()).toHaveValue("");
			expect(
				selectOptions(keySelect()).map((o) => o.value),
			).not.toContain("sentiment");
			await settle();
			expect(countsRequests.length).toBe(before);

			await keySelect().selectOptions("polarity");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("polarity");
			expect(param(lastRequest(), "category")).toBe("sentence_metadata");
		});

		it("sends no key after switching back to Ontology nodes", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			await keySelect().selectOptions("sentiment");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("sentiment");

			await categorySelect().selectOptions("node");
			await expect
				.poll(() => param(lastRequest(), "category"))
				.toBe("node");
			expect(lastRequest().searchParams.has("key")).toBe(false);
		});

		it("shows the key prompt and sends nothing after the placeholder is chosen again (T4)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			await keySelect().selectOptions("sentiment");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("sentiment");
			await expect
				.poll(() => bodyRows(container).length)
				.toBeGreaterThan(0);
			const before = countsRequests.length;

			await keySelect().selectOptions("Choose a key");
			await expect.element(keySelect()).toHaveValue("");
			await expect.element(page.getByText(KEY_PROMPT)).toBeVisible();
			expect(container.querySelector("table")).toBeNull();
			await settle();
			expect(countsRequests.length).toBe(before);
		});

		it.each([
			[
				"a 500",
				() => json({ detail: SECRET, reason: SECRET, code: 500 }, 500),
			],
			[
				"a network failure",
				(): Response => {
					throw new TypeError(`Failed to fetch ${SECRET}`);
				},
			],
		] as const)(
			"shows a generic alert and sends no counts request when the metadata keys fail with %s (T1)",
			async (_name, failure) => {
				metadataResponder = failure;
				const { container } = await renderExplorer();
				await waitForTable(container);
				const before = countsRequests.length;

				await categorySelect().selectOptions("annotation_metadata");
				await expect
					.poll(() => metadataRequests)
					.toBeGreaterThanOrEqual(1);
				await expect
					.element(page.getByRole("alert"))
					.toHaveTextContent(METADATA_ERROR_TEXT);
				expect(document.body.textContent).not.toContain(SECRET);
				await settle();
				expect(countsRequests.length).toBe(before);
			},
		);

		it("sends a new request when a different key is chosen", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("document_metadata");
			await waitForKey("author");
			await keySelect().selectOptions("author");
			await expect.poll(() => param(lastRequest(), "key")).toBe("author");
			await keySelect().selectOptions("genre");
			await expect.poll(() => param(lastRequest(), "key")).toBe("genre");
		});
	});

	describe("ontology nodes (criterion 3)", () => {
		it("sends no request for Specific nodes until a path is entered", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			const before = countsRequests.length;

			await specificNodes().click();
			await expect.element(specificNodes()).toBeChecked();
			await expect.element(pathInput(1)).toBeVisible();
			await expect.element(pathInput(1)).toHaveValue("");
			await settle();
			expect(countsRequests.length).toBe(before);
			// A blank path is not an error.
			expect(page.getByRole("alert").elements()).toHaveLength(0);

			await pathInput(1).fill("ALL.Entity.Person");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity.Person"]);
			expect(param(lastRequest(), "category")).toBe("node");
		});

		it("sends a whitespace-only path as nothing", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			const before = countsRequests.length;
			await specificNodes().click();
			await pathInput(1).fill("   ");
			await settle();
			expect(countsRequests.length).toBe(before);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("sends several paths as repeated nodes params, trimmed, in order", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await specificNodes().click();
			await pathInput(1).fill("  ALL.Entity  ");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await addPath().click();
			await expect.element(pathInput(2)).toHaveValue("");
			await pathInput(2).fill("ALL.Event.Pre-Med");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity", "ALL.Event.Pre-Med"]);
		});

		it("ignores a blank added path", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await specificNodes().click();
			await pathInput(1).fill("ALL");
			await expect.poll(() => nodesOf(lastRequest())).toEqual(["ALL"]);
			await addPath().click();
			await expect.element(pathInput(2)).toBeVisible();
			await settle();
			expect(nodesOf(lastRequest())).toEqual(["ALL"]);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("removes a path and stops sending it", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await specificNodes().click();
			await pathInput(1).fill("ALL.Entity");
			await addPath().click();
			await pathInput(2).fill("ALL.Event");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity", "ALL.Event"]);

			await removePath(1).click();
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Event"]);
			await expect.element(pathInput(1)).toHaveValue("ALL.Event");
			expect(
				page.getByLabelText("Node path 2", { exact: true }).elements(),
			).toHaveLength(0);
		});

		it.each([
			"a..b",
			"ALL.",
			".ALL",
			"ALL Entity",
			"ALL.Café",
			"x".repeat(256),
		])(
			"shows the inline node message for %j and sends nothing until it is fixed",
			async (bad) => {
				const { container } = await renderExplorer();
				await waitForTable(container);
				await specificNodes().click();
				await pathInput(1).fill("ALL.Entity");
				await expect
					.poll(() => nodesOf(lastRequest()))
					.toEqual(["ALL.Entity"]);
				await addPath().click();
				const before = countsRequests.length;

				await pathInput(2).fill(bad);
				const alert = page.getByRole("alert");
				await expect.element(alert).toHaveTextContent(NODE_MESSAGE);
				await expect
					.element(pathInput(2))
					.toHaveAttribute("aria-invalid", "true");
				const describedBy = pathInput(2)
					.element()
					.getAttribute("aria-describedby");
				expect(describedBy).toBeTruthy();
				expect(alert.element().id).toBe(describedBy);
				await expect
					.element(pathInput(2))
					.toHaveAccessibleDescription(NODE_MESSAGE);
				// The valid path is not marked invalid.
				expect(
					pathInput(1).element().getAttribute("aria-invalid"),
				).not.toBe("true");

				// Other changes made while a path is invalid send nothing.
				await unitSelect().selectOptions("document");
				await expect.element(unitSelect()).toHaveValue("document");
				await settle();
				expect(countsRequests.length).toBe(before);

				await pathInput(2).fill("ALL.Event");
				await expect
					.poll(() => nodesOf(lastRequest()))
					.toEqual(["ALL.Entity", "ALL.Event"]);
				expect(param(lastRequest(), "unit")).toBe("document");
				expect(page.getByRole("alert").elements()).toHaveLength(0);
				expect(
					pathInput(2).element().getAttribute("aria-invalid"),
				).not.toBe("true");
				expect(
					countsRequests
						.slice(before)
						.flatMap((r) => nodesOf(r))
						.includes(bad),
				).toBe(false);
			},
		);

		it("sends again once the invalid path is removed", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await specificNodes().click();
			await pathInput(1).fill("ALL");
			await addPath().click();
			await pathInput(2).fill("a..b");
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(NODE_MESSAGE);
			await unitSelect().selectOptions("sentence");

			await removePath(2).click();
			await expect
				.poll(() => param(lastRequest(), "unit"))
				.toBe("sentence");
			expect(nodesOf(lastRequest())).toEqual(["ALL"]);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("sends no nodes after switching back to All nodes, even with an invalid path", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await specificNodes().click();
			await pathInput(1).fill("ALL.Entity");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await addPath().click();
			await pathInput(2).fill("a..b");
			const before = countsRequests.length;

			await allNodes().click();
			await expect.element(allNodes()).toBeChecked();
			await expect
				.poll(() => countsRequests.length)
				.toBeGreaterThan(before);
			expect(lastRequest().searchParams.has("nodes")).toBe(false);
		});

		it("disables Remove path 1 while it is the only path, and enables removal with two or more (T2)", async () => {
			await renderExplorer();
			await specificNodes().click();
			await expect.element(pathInput(1)).toBeVisible();
			await expect.element(removePath(1)).toBeDisabled();

			await addPath().click();
			await expect.element(pathInput(2)).toBeVisible();
			await expect.element(removePath(1)).toBeEnabled();
			await expect.element(removePath(2)).toBeEnabled();

			await addPath().click();
			await expect.element(pathInput(3)).toBeVisible();
			for (const n of [1, 2, 3]) {
				await expect.element(removePath(n)).toBeEnabled();
			}

			await removePath(3).click();
			await removePath(2).click();
			await expect.element(removePath(1)).toBeDisabled();
			await removePath(1).click({ force: true });
			await expect.element(pathInput(1)).toBeVisible();
		});

		it("asks to fix an invalid path instead of to enter one (D1)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await specificNodes().click();
			await expect
				.element(page.getByText(ENTER_PATHS_PROMPT))
				.toBeVisible();
			expect(document.body.textContent).not.toContain(FIX_PATH_PROMPT);

			await pathInput(1).fill("a..b");
			await expect.element(page.getByText(FIX_PATH_PROMPT)).toBeVisible();
			expect(document.body.textContent).not.toContain(ENTER_PATHS_PROMPT);

			// A valid path alongside the invalid one still asks for the fix.
			await pathInput(1).fill("ALL");
			await addPath().click();
			await pathInput(2).fill("ALL.");
			await expect.element(page.getByText(FIX_PATH_PROMPT)).toBeVisible();
			expect(document.body.textContent).not.toContain(ENTER_PATHS_PROMPT);

			// With no non-blank path, the "Enter one or more" prompt comes back.
			await pathInput(2).fill("");
			await pathInput(1).fill("   ");
			await expect
				.element(page.getByText(ENTER_PATHS_PROMPT))
				.toBeVisible();
			expect(document.body.textContent).not.toContain(FIX_PATH_PROMPT);
		});

		it("disables Add path at 50 paths", async () => {
			await renderExplorer();
			await specificNodes().click();
			await expect.element(pathInput(1)).toBeVisible();
			for (let n = 2; n <= 50; n += 1) {
				await addPath().click();
			}
			await expect.element(pathInput(50)).toBeVisible();
			await expect.element(addPath()).toBeDisabled();
			await addPath().click({ force: true });
			expect(
				page.getByLabelText("Node path 51", { exact: true }).elements(),
			).toHaveLength(0);
		});
	});

	describe("table (criterion 4)", () => {
		it("shows label, item and count columns in API order", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			expect(headers(container)).toEqual(["label", "item", "count"]);
			expect(bodyRows(container)).toEqual([
				["Person", "ALL.Entity.Person", "12"],
				["PERSON", "", "3"],
			]);
		});

		it("renders labels and items as text, never as HTML", async () => {
			const label = `<img src=x onerror="window.__xss=1">`;
			const item = `<b id="injected">bold</b>`;
			responder = () => json(pageOf([{ item, label, count: 2 }]));
			const { container } = await renderExplorer();
			await expect.element(page.getByText(label)).toBeVisible();
			await expect.element(page.getByText(item)).toBeVisible();
			expect(container.querySelector("img")).toBeNull();
			expect(container.querySelector("#injected")).toBeNull();
		});
	});

	describe("paging (criterion 4)", () => {
		beforeEach(() => {
			responder = pagedResponder;
		});

		it("shows Page 1 of 3 with Previous disabled and Next enabled", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await expect.element(page.getByText("Page 1 of 3")).toBeVisible();
			await expect.element(previousButton()).toBeDisabled();
			await expect.element(nextButton()).toBeEnabled();
		});

		it("follows next_cursor and previous_cursor", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);

			await nextButton().click();
			await expect.poll(() => cursorOf(lastRequest())).toBe("2");
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["label-2", "item-2", "2"]]);
			await expect.element(previousButton()).toBeEnabled();
			await expect.element(nextButton()).toBeEnabled();

			await nextButton().click();
			await expect.poll(() => cursorOf(lastRequest())).toBe("3");
			await expect.element(page.getByText("Page 3 of 3")).toBeVisible();
			await expect.element(nextButton()).toBeDisabled();
			await expect.element(previousButton()).toBeEnabled();

			await previousButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["label-2", "item-2", "2"]]);
		});

		it("keeps the category, unit and nodes while paging", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await unitSelect().selectOptions("sentence");
			await specificNodes().click();
			await pathInput(1).fill("ALL");
			await expect.poll(() => nodesOf(lastRequest())).toEqual(["ALL"]);
			await expect.element(page.getByText("Page 1 of 3")).toBeVisible();

			await nextButton().click();
			await expect.poll(() => cursorOf(lastRequest())).toBe("2");
			expect(param(lastRequest(), "unit")).toBe("sentence");
			expect(nodesOf(lastRequest())).toEqual(["ALL"]);
		});

		async function goToPage2(container: HTMLElement) {
			await waitForTable(container);
			await nextButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			expect(cursorOf(lastRequest())).toBe("2");
		}

		async function expectFirstPage() {
			await expect.element(page.getByText("Page 1 of 3")).toBeVisible();
			expect(cursorOf(lastRequest())).toBe("1");
		}

		it("returns to the first page when the unit changes", async () => {
			const { container } = await renderExplorer();
			await goToPage2(container);
			await unitSelect().selectOptions("document");
			await expect
				.poll(() => param(lastRequest(), "unit"))
				.toBe("document");
			await expectFirstPage();
		});

		it("returns to the first page when the category and key change", async () => {
			const { container } = await renderExplorer();
			await goToPage2(container);
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			await keySelect().selectOptions("sentiment");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("sentiment");
			await expectFirstPage();

			await nextButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			await keySelect().selectOptions("confidence");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("confidence");
			await expectFirstPage();
		});

		it("returns to the first page when the node mode changes", async () => {
			const { container } = await renderExplorer();
			await goToPage2(container);
			await specificNodes().click();
			await pathInput(1).fill("ALL");
			await expect.poll(() => nodesOf(lastRequest())).toEqual(["ALL"]);
			await expectFirstPage();

			await nextButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			await allNodes().click();
			await expect
				.poll(() => lastRequest().searchParams.has("nodes"))
				.toBe(false);
			await expectFirstPage();
		});

		it("returns to the first page when the paths change", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await specificNodes().click();
			await pathInput(1).fill("ALL");
			await expect.poll(() => nodesOf(lastRequest())).toEqual(["ALL"]);
			await nextButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();

			await pathInput(1).fill("ALL.Entity");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await expectFirstPage();
		});

		it("returns to the first page when a path is removed (T3)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await specificNodes().click();
			await pathInput(1).fill("ALL.Entity");
			await addPath().click();
			await pathInput(2).fill("ALL.Event");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity", "ALL.Event"]);
			await expect.element(page.getByText("Page 1 of 3")).toBeVisible();
			await nextButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			expect(cursorOf(lastRequest())).toBe("2");

			await removePath(1).click();
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Event"]);
			await expectFirstPage();
		});

		it("sends the server's cursors, not the cursor plus or minus one (T5)", async () => {
			// Page 1 links to 5, page 5 links back to 2, page 2 links to 1 and 5.
			const links: Record<number, [number | null, number | null]> = {
				1: [null, 5],
				2: [1, 5],
				5: [2, null],
			};
			responder = (url) => {
				const cursor = Number(url.searchParams.get("cursor") ?? "1");
				const [previous_cursor, next_cursor] = links[cursor] ?? [
					null,
					null,
				];
				return json(
					pageOf(
						[
							{
								item: `item-${cursor}`,
								label: `label-${cursor}`,
								count: cursor,
							},
						],
						{
							total: 9,
							total_pages: 9,
							next_cursor,
							previous_cursor,
						},
					),
				);
			};
			const sentCursors = () => countsRequests.map(cursorOf);
			const { container } = await renderExplorer();
			await waitForTable(container);
			await expect.element(page.getByText("Page 1 of 9")).toBeVisible();

			await nextButton().click();
			await expect.poll(() => cursorOf(lastRequest())).toBe("5");
			await expect.element(page.getByText("Page 5 of 9")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["label-5", "item-5", "5"]]);
			expect(sentCursors()).not.toContain("2");

			// previous_cursor 2 is not cached, so it must be requested.
			await previousButton().click();
			await expect.poll(() => cursorOf(lastRequest())).toBe("2");
			await expect.element(page.getByText("Page 2 of 9")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["label-2", "item-2", "2"]]);
			expect(sentCursors()).not.toContain("4");

			await nextButton().click();
			await expect.element(page.getByText("Page 5 of 9")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["label-5", "item-5", "5"]]);
			expect(sentCursors()).not.toContain("3");

			await previousButton().click();
			await expect.element(page.getByText("Page 2 of 9")).toBeVisible();
			await previousButton().click();
			await expect.element(page.getByText("Page 1 of 9")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["label-1", "item-1", "1"]]);
			expect(
				sentCursors().every((c) => ["1", "2", "5"].includes(c)),
			).toBe(true);
		});
	});

	describe("loading, empty and error states (criterion 5)", () => {
		it("shows a spinner while the request is pending", async () => {
			responder = () => new Promise<Response>(() => {});
			await renderExplorer();
			await waitForFirstRequest();
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.toBeVisible();
		});

		it("shows No results. when there are no items", async () => {
			responder = () => json(pageOf([]));
			const { container } = await renderExplorer();
			await expect.element(page.getByText(EMPTY_TEXT)).toBeVisible();
			expect(bodyRows(container)).toEqual([]);
		});

		it("shows the not-found message for a 404 on a node path", async () => {
			responder = (url) =>
				nodesOf(url).length
					? json({ detail: SECRET, code: 404 }, 404)
					: defaultResponder();
			const { container } = await renderExplorer();
			await waitForTable(container);
			await specificNodes().click();
			await pathInput(1).fill("ALL.Nope");
			await expect.element(page.getByText(NOT_FOUND_TEXT)).toBeVisible();
			await expect.element(page.getByRole("alert")).toBeVisible();
			expect(document.body.textContent).not.toContain(ERROR_TEXT);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the not-found message for a 404 on a metadata key", async () => {
			responder = (url) =>
				param(url, "key")
					? json({ detail: SECRET, code: 404 }, 404)
					: defaultResponder();
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("document_metadata");
			await waitForKey("year");
			await keySelect().selectOptions("year");
			await expect.element(page.getByText(NOT_FOUND_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error, not the body, for a 500", async () => {
			responder = () =>
				json({ detail: SECRET, reason: SECRET, code: 500 }, 500);
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			await expect.element(page.getByRole("alert")).toBeVisible();
			expect(container.textContent).not.toContain(NOT_FOUND_TEXT);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error for a plain-text 502", async () => {
			responder = () =>
				new Response(`Bad gateway ${SECRET}`, {
					status: 502,
					headers: { "Content-Type": "text/plain" },
				});
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
		});

		it("shows the generic error for a network failure", async () => {
			responder = () => {
				throw new TypeError(`Failed to fetch ${SECRET}`);
			};
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
		});
	});
	describe("topics (story 084)", () => {
		const TOPIC_ITEMS: Item[] = [
			{ item: "topic-7f3a91", label: "Sports", count: 9 },
			{ item: "topic-0b22c4", label: "Elections", count: 4 },
		];

		beforeEach(() => {
			responder = (url) =>
				param(url, "category") === "topic"
					? json(pageOf(TOPIC_ITEMS))
					: defaultResponder();
		});

		const topicRequests = () =>
			countsRequests.filter((r) => param(r, "category") === "topic");

		function expectTopicRequestShape(url: URL) {
			expect(param(url, "category")).toBe("topic");
			expect(url.searchParams.has("key")).toBe(false);
			expect(url.searchParams.has("nodes")).toBe(false);
		}

		it("sends category=topic with no key and no nodes when Topics is selected (criterion 1)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("topic");
			await expect.element(categorySelect()).toHaveValue("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			for (const url of topicRequests()) {
				expectTopicRequestShape(url);
				expect(cursorOf(url)).toBe("1");
			}
			expectOnlyAllowedParams();
		});

		it("sends no nodes for Topics after Specific nodes with a path were chosen (criterion 1)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await specificNodes().click();
			await pathInput(1).fill("ALL.Entity");
			await expect
				.poll(() => nodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			for (const url of topicRequests()) {
				expectTopicRequestShape(url);
			}
		});

		it("sends no nodes for Topics after an invalid Specific path was entered (criterion 1)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await specificNodes().click();
			await pathInput(1).fill("not a path!");
			await expect.element(page.getByText(FIX_PATH_PROMPT)).toBeVisible();
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			for (const url of topicRequests()) {
				expectTopicRequestShape(url);
			}
			expect(document.body.textContent).not.toContain(FIX_PATH_PROMPT);
			expect(document.body.textContent).not.toContain(ENTER_PATHS_PROMPT);
		});

		it("sends no key for Topics after a metadata key was chosen (criterion 1)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("annotation_metadata");
			await waitForKey("sentiment");
			await keySelect().selectOptions("sentiment");
			await expect
				.poll(() => param(lastRequest(), "key"))
				.toBe("sentiment");
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			for (const url of topicRequests()) {
				expectTopicRequestShape(url);
			}
			expect(document.body.textContent).not.toContain(KEY_PROMPT);
		});

		it("hides the Key select and every node control (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			expect(
				page.getByLabelText("Key", { exact: true }).elements(),
			).toHaveLength(0);
			expect(allNodes().elements()).toHaveLength(0);
			expect(specificNodes().elements()).toHaveLength(0);
			expect(page.getByRole("radio").elements()).toHaveLength(0);
			expect(container.querySelector("fieldset")).toBeNull();
			expect(addPath().elements()).toHaveLength(0);
		});

		it("hides the path inputs that were shown for Specific nodes (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await specificNodes().click();
			await addPath().click();
			await expect.element(pathInput(2)).toBeVisible();
			await categorySelect().selectOptions("topic");
			await expect.element(categorySelect()).toHaveValue("topic");
			await expect
				.poll(() =>
					page
						.getByLabelText("Node path 1", { exact: true })
						.elements(),
				)
				.toHaveLength(0);
			expect(
				page.getByLabelText("Node path 2", { exact: true }).elements(),
			).toHaveLength(0);
			expect(removePath(1).elements()).toHaveLength(0);
			expect(addPath().elements()).toHaveLength(0);
		});

		it("does not load metadata keys for Topics (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			await settle();
			expect(metadataRequests).toBe(0);
		});

		it("disables Mentions and enables Sentences and Documents (criterion 2)", async () => {
			await renderExplorer();
			await categorySelect().selectOptions("topic");
			await expect
				.poll(() =>
					selectOptions(unitSelect()).map(({ value, disabled }) => ({
						value,
						disabled,
					})),
				)
				.toEqual([
					{ value: "mention", disabled: true },
					{ value: "sentence", disabled: false },
					{ value: "document", disabled: false },
				]);
		});

		it("falls back from Mentions to Sentences and sends unit=sentence (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await expect.element(unitSelect()).toHaveValue("mention");
			await categorySelect().selectOptions("topic");
			await expect.element(unitSelect()).toHaveValue("sentence");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			for (const url of topicRequests()) {
				expect(param(url, "unit")).toBe("sentence");
			}
		});

		it("keeps Documents when switching to Topics (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await unitSelect().selectOptions("document");
			await categorySelect().selectOptions("topic");
			await expect.element(unitSelect()).toHaveValue("document");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			for (const url of topicRequests()) {
				expect(param(url, "unit")).toBe("document");
			}
		});

		it("lets Documents be chosen with Topics and sends it (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("topic");
			await expect.element(unitSelect()).toHaveValue("sentence");
			await unitSelect().selectOptions("document");
			await expect
				.poll(() => param(lastRequest(), "unit"))
				.toBe("document");
			expectTopicRequestShape(lastRequest());
		});

		it("shows the node controls again after switching back to Ontology nodes (criterion 2)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			await categorySelect().selectOptions("node");
			await expect.element(allNodes()).toBeVisible();
			await expect.element(specificNodes()).toBeVisible();
			await expect
				.poll(() => param(lastRequest(), "category"))
				.toBe("node");
			expect(param(lastRequest(), "unit")).toBe("sentence");
		});

		it("shows each topic's label and never its id (criterion 4)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions("topic");
			await expect.element(page.getByText("Sports")).toBeVisible();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([
					["Sports", "", "9"],
					["Elections", "", "4"],
				]);
			expect(headers(container)).toEqual(["label", "item", "count"]);
			const text = container.textContent ?? "";
			for (const { item } of TOPIC_ITEMS) {
				expect(text).not.toContain(item);
			}
		});

		it("still shows a distinct item for ontology nodes (criterion 4 regression guard)", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			expect(bodyRows(container)[0]).toEqual([
				"Person",
				"ALL.Entity.Person",
				"12",
			]);
		});

		it("renders HTML-looking topic labels as text and hides the id (criterion 4)", async () => {
			const label = `<b id="injected-topic">Sports</b>`;
			const item = "topic-<i>secret-id</i>";
			responder = () => json(pageOf([{ item, label, count: 2 }]));
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await categorySelect().selectOptions("topic");
			await expect.poll(() => topicRequests().length).toBeGreaterThan(0);
			await expect.element(page.getByText(label)).toBeVisible();
			expect(container.querySelector("#injected-topic")).toBeNull();
			expect(container.querySelector("b")).toBeNull();
			expect(container.querySelector("i")).toBeNull();
			expect(container.textContent ?? "").not.toContain("secret-id");
			expect(bodyRows(container)).toEqual([[label, "", "2"]]);
		});
	});
});

// Story 085-analytics-node-paths-include-descendants:
//   criterion 6: with Specific nodes selected, a hint "Each path includes the nodes below it." is shown under the
//                node path inputs (once, after the last path input). It is plain text (not an alert) and is not
//                shown for All nodes or for the metadata and topic categories, which have no path inputs.
describe("node path hint (story 085, criterion 6)", () => {
	const HINT = "Each path includes the nodes below it.";
	const hint = () => page.getByText(HINT, { exact: true });

	/** True when `after` comes after `before` in document order. */
	function follows(before: Element, after: Element): boolean {
		return Boolean(
			before.compareDocumentPosition(after) &
			Node.DOCUMENT_POSITION_FOLLOWING,
		);
	}

	it("shows the hint under the path input with Specific nodes", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await specificNodes().click();
		await expect.element(pathInput(1)).toBeVisible();
		await expect.element(hint()).toBeVisible();
		expect(hint().elements()).toHaveLength(1);
		expect(follows(pathInput(1).element(), hint().element())).toBe(true);
		// The hint is guidance, not an error.
		expect(page.getByRole("alert").elements()).toHaveLength(0);
	});

	it("shows one hint, after the last path input, with several paths", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await specificNodes().click();
		await pathInput(1).fill("ALL.Entity");
		await addPath().click();
		await expect.element(pathInput(2)).toBeVisible();
		await expect.element(hint()).toBeVisible();
		expect(hint().elements()).toHaveLength(1);
		expect(follows(pathInput(2).element(), hint().element())).toBe(true);
	});

	it("keeps the hint while the paths are sent", async () => {
		await renderExplorer();
		await waitForFirstRequest();
		await specificNodes().click();
		await pathInput(1).fill("ALL.Entity");
		await expect.poll(() => nodesOf(lastRequest())).toEqual(["ALL.Entity"]);
		await expect.element(hint()).toBeVisible();
	});

	it("does not show the hint with All nodes", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await expect.element(allNodes()).toBeChecked();
		expect(hint().elements()).toHaveLength(0);

		await specificNodes().click();
		await expect.element(hint()).toBeVisible();
		await allNodes().click();
		await expect.element(allNodes()).toBeChecked();
		await expect.poll(() => hint().elements().length).toBe(0);
	});

	it.each([
		"annotation_metadata",
		"sentence_metadata",
		"document_metadata",
		"topic",
	])("does not show the hint for the %s category", async (category) => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await specificNodes().click();
		await expect.element(hint()).toBeVisible();
		await categorySelect().selectOptions(category);
		await expect.poll(() => hint().elements().length).toBe(0);
	});
});

// Story 086-analytics-show-item-parts.
//   criterion 5: a native "Show" select follows the category: "Node", "Node:Content", "Content" (node, node_content,
//                content) for Ontology nodes, defaulting to Node; "Key", "Value", "Key:Value" (key, value,
//                key_value) for the metadata categories, defaulting to Value; no Show select for Topics. The request
//                sends `show` only when it differs from the category default. Changing the category resets Show to
//                the new category's default, and changing Show returns to the first page.
describe("show select (story 086, criterion 5)", () => {
	const showSelect = () => page.getByLabelText("Show", { exact: true });
	const NODE_SHOWS = [
		{ value: "node", text: "Node", disabled: false },
		{ value: "node_content", text: "Node:Content", disabled: false },
		{ value: "content", text: "Content", disabled: false },
	];
	const METADATA_SHOWS = [
		{ value: "key", text: "Key", disabled: false },
		{ value: "value", text: "Value", disabled: false },
		{ value: "key_value", text: "Key:Value", disabled: false },
	];

	async function chooseMetadataKey(category: string, key: string) {
		await categorySelect().selectOptions(category);
		await waitForKey(key);
		await keySelect().selectOptions(key);
		await expect.poll(() => param(lastRequest(), "key")).toBe(key);
	}

	it("offers Node, Node:Content and Content for Ontology nodes, with Node selected", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await expect.element(showSelect()).toBeVisible();
		expect(showSelect().elements()).toHaveLength(1);
		expect(selectOptions(showSelect())).toEqual(NODE_SHOWS);
		await expect.element(showSelect()).toHaveValue("node");
	});

	it("does not send show while it is the default", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		for (const url of countsRequests) {
			expect(url.searchParams.has("show")).toBe(false);
		}
	});

	it.each(["content", "node_content"])(
		"sends show=%s for Ontology nodes",
		async (show) => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await showSelect().selectOptions(show);
			await expect.poll(() => param(lastRequest(), "show")).toBe(show);
			expect(param(lastRequest(), "category")).toBe("node");
		},
	);

	it("stops sending show when Node is chosen again", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await showSelect().selectOptions("content");
		await expect.poll(() => param(lastRequest(), "show")).toBe("content");
		await showSelect().selectOptions("node");
		await expect
			.poll(() => lastRequest().searchParams.has("show"))
			.toBe(false);
	});

	it("sends show with the specific node paths", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await specificNodes().click();
		await pathInput(1).fill("ALL.Entity");
		await showSelect().selectOptions("node_content");
		await expect
			.poll(() => param(lastRequest(), "show"))
			.toBe("node_content");
		expect(nodesOf(lastRequest())).toEqual(["ALL.Entity"]);
	});

	it.each(["annotation_metadata", "sentence_metadata", "document_metadata"])(
		"offers Key, Value and Key:Value for %s, with Value selected",
		async (category) => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await categorySelect().selectOptions(category);
			await expect.element(showSelect()).toBeVisible();
			expect(selectOptions(showSelect())).toEqual(METADATA_SHOWS);
			await expect.element(showSelect()).toHaveValue("value");
		},
	);

	it.each(["key", "key_value"])(
		"sends show=%s for a metadata category",
		async (show) => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await chooseMetadataKey("annotation_metadata", "sentiment");
			expect(lastRequest().searchParams.has("show")).toBe(false);
			await showSelect().selectOptions(show);
			await expect.poll(() => param(lastRequest(), "show")).toBe(show);
			expect(param(lastRequest(), "key")).toBe("sentiment");
		},
	);

	it("stops sending show when Value is chosen again", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await chooseMetadataKey("document_metadata", "genre");
		await showSelect().selectOptions("key_value");
		await expect.poll(() => param(lastRequest(), "show")).toBe("key_value");
		await showSelect().selectOptions("value");
		await expect
			.poll(() => lastRequest().searchParams.has("show"))
			.toBe(false);
	});

	it("has no Show select for Topics and sends no show", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await showSelect().selectOptions("content");
		await expect.poll(() => param(lastRequest(), "show")).toBe("content");
		await categorySelect().selectOptions("topic");
		await expect.poll(() => param(lastRequest(), "category")).toBe("topic");
		await expect.poll(() => showSelect().elements().length).toBe(0);
		for (const url of countsRequests.filter(
			(r) => param(r, "category") === "topic",
		)) {
			expect(url.searchParams.has("show")).toBe(false);
		}
	});

	it("resets Show to Value when the category changes from Ontology nodes to metadata", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await showSelect().selectOptions("content");
		await expect.poll(() => param(lastRequest(), "show")).toBe("content");
		await chooseMetadataKey("annotation_metadata", "sentiment");
		await expect.element(showSelect()).toHaveValue("value");
		expect(lastRequest().searchParams.has("show")).toBe(false);
	});

	it("resets Show to Node when the category changes from metadata to Ontology nodes", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await chooseMetadataKey("annotation_metadata", "sentiment");
		await showSelect().selectOptions("key");
		await expect.poll(() => param(lastRequest(), "show")).toBe("key");
		await categorySelect().selectOptions("node");
		await expect.element(showSelect()).toHaveValue("node");
		await expect.poll(() => param(lastRequest(), "category")).toBe("node");
		expect(lastRequest().searchParams.has("show")).toBe(false);
		expect(lastRequest().searchParams.has("key")).toBe(false);
	});

	it("resets Show to Value when one metadata category changes to another", async () => {
		const { container } = await renderExplorer();
		await waitForTable(container);
		await chooseMetadataKey("annotation_metadata", "sentiment");
		await showSelect().selectOptions("key_value");
		await expect.poll(() => param(lastRequest(), "show")).toBe("key_value");
		await chooseMetadataKey("document_metadata", "author");
		await expect.element(showSelect()).toHaveValue("value");
		expect(lastRequest().searchParams.has("show")).toBe(false);
	});

	async function switchToTopicsAfterContent(container: HTMLElement) {
		await waitForTable(container);
		await showSelect().selectOptions("content");
		await expect.poll(() => param(lastRequest(), "show")).toBe("content");
		await categorySelect().selectOptions("topic");
		await expect.poll(() => param(lastRequest(), "category")).toBe("topic");
		await expect.poll(() => showSelect().elements().length).toBe(0);
	}

	it("shows the Show select again with Node selected after Topics changes to Ontology nodes", async () => {
		const { container } = await renderExplorer();
		await switchToTopicsAfterContent(container);
		await categorySelect().selectOptions("node");
		await expect.poll(() => param(lastRequest(), "category")).toBe("node");
		await expect.element(showSelect()).toBeVisible();
		expect(selectOptions(showSelect())).toEqual(NODE_SHOWS);
		await expect.element(showSelect()).toHaveValue("node");
		expect(lastRequest().searchParams.has("show")).toBe(false);
	});

	it("shows the Show select again with Value selected after Topics changes to a metadata category", async () => {
		const { container } = await renderExplorer();
		await switchToTopicsAfterContent(container);
		await chooseMetadataKey("annotation_metadata", "sentiment");
		await expect.element(showSelect()).toBeVisible();
		expect(selectOptions(showSelect())).toEqual(METADATA_SHOWS);
		await expect.element(showSelect()).toHaveValue("value");
		expect(param(lastRequest(), "category")).toBe("annotation_metadata");
		expect(lastRequest().searchParams.has("show")).toBe(false);
	});

	describe("paging", () => {
		beforeEach(() => {
			responder = pagedResponder;
		});

		async function goToPage2(container: HTMLElement) {
			await waitForTable(container);
			await nextButton().click();
			await expect.element(page.getByText("Page 2 of 3")).toBeVisible();
			expect(cursorOf(lastRequest())).toBe("2");
		}

		it("returns to the first page when Show changes for Ontology nodes", async () => {
			const { container } = await renderExplorer();
			await goToPage2(container);
			await showSelect().selectOptions("node_content");
			await expect
				.poll(() => param(lastRequest(), "show"))
				.toBe("node_content");
			await expect.element(page.getByText("Page 1 of 3")).toBeVisible();
			expect(cursorOf(lastRequest())).toBe("1");
		});

		it("returns to the first page when Show changes for metadata", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await chooseMetadataKey("sentence_metadata", "polarity");
			await goToPage2(container);
			await showSelect().selectOptions("key");
			await expect.poll(() => param(lastRequest(), "show")).toBe("key");
			await expect.element(page.getByText("Page 1 of 3")).toBeVisible();
			expect(cursorOf(lastRequest())).toBe("1");
		});

		it("keeps show while paging", async () => {
			const { container } = await renderExplorer();
			await waitForTable(container);
			await showSelect().selectOptions("content");
			await expect
				.poll(() => param(lastRequest(), "show"))
				.toBe("content");
			await nextButton().click();
			await expect.poll(() => cursorOf(lastRequest())).toBe("2");
			expect(param(lastRequest(), "show")).toBe("content");
		});
	});
});

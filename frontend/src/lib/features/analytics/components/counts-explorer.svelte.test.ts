import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import CountsExplorer from "#lib/features/analytics/components/counts-explorer.svelte";
import * as analytics from "#lib/features/analytics/index.ts";
import { CountsExplorer as BarrelExplorer } from "#lib/features/analytics/index.ts";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const QUERY_PATH = "/api/py/analytics/query";
const METADATA_PATH = "/api/py/metadata";

type Item = { display: string; value: number };

let queryRequests: URL[] = [];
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
	{ display: "Person", value: 12 },
	{ display: "Organization", value: 3.5 },
];

function defaultResponder(): Response {
	return json(pageOf(DEFAULT_ITEMS));
}

function pagedResponder(url: URL): Response {
	const cursor = Number(url.searchParams.get("cursor") ?? "1");
	return json(
		pageOf([{ display: `item-${cursor}`, value: cursor }], {
			total: 3,
			total_pages: 3,
			next_cursor: cursor < 3 ? cursor + 1 : null,
			previous_cursor: cursor > 1 ? cursor - 1 : null,
		}),
	);
}

let nextId = 0;
function metadataEntry(
	source: "annotation" | "sentence" | "document",
	name: string,
	data_type: "string" | "int" | "float" | "boolean" | "date" | "string_array",
) {
	nextId += 1;
	const id = `00000000-0000-4000-8000-${String(nextId).padStart(12, "0")}`;
	return [id, { id, source, name, data_type }] as const;
}

const METADATA = {
	annotations: Object.fromEntries([
		metadataEntry("annotation", "sentiment", "string"),
		metadataEntry("annotation", "confidence", "float"),
	]),
	sentences: Object.fromEntries([
		metadataEntry("sentence", "polarity", "float"),
		metadataEntry("sentence", "length", "int"),
		metadataEntry("sentence", "speaker", "string"),
	]),
	documents: Object.fromEntries([
		metadataEntry("document", "year", "int"),
		metadataEntry("document", "author", "string"),
		metadataEntry("document", "reviewed", "boolean"),
		metadataEntry("document", "published_at", "date"),
	]),
};

function stubFetch() {
	queryRequests = [];
	metadataRequests = 0;
	otherRequests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method === "GET" && url.pathname === QUERY_PATH) {
				queryRequests.push(url);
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

const lastRequest = () => queryRequests[queryRequests.length - 1]!;
const param = (url: URL, name: string) => url.searchParams.get(name);
const keysOf = (url: URL) => url.searchParams.getAll("keys");
const cursorOf = (url: URL) => url.searchParams.get("cursor") ?? "1";

let queryClient: QueryClient;

async function renderExplorer() {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		CountsExplorer,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

const categorySelect = () => page.getByLabelText("Category", { exact: true });
const displaySelect = () => page.getByLabelText("Display", { exact: true });
const valueSelect = () => page.getByLabelText("Value", { exact: true });
const aggregationSelect = () =>
	page.getByLabelText("Aggregation", { exact: true });
const keyCheckbox = (name: string) =>
	page.getByRole("checkbox", { name, exact: true });
const previousButton = () => page.getByRole("button", { name: "Previous" });
const nextButton = () => page.getByRole("button", { name: "Next" });

function optionValues(locator: ReturnType<typeof categorySelect>): string[] {
	const select = locator.element() as HTMLSelectElement;
	return Array.from(select.options).map((option) => option.value);
}

describe("CountsExplorer", () => {
	beforeEach(() => {
		responder = defaultResponder;
		metadataResponder = () => json(METADATA);
		stubFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	it("exports CountsExplorer without legacy co-occurrence exports", () => {
		expect(BarrelExplorer).toBe(CountsExplorer);
		expect("CooccurrenceExplorer" in analytics).toBe(false);
		expect("CooccurrenceHeatmap" in analytics).toBe(false);
	});

	it("queries GET /analytics/query on load with default annotation options and renders a two-column table", async () => {
		await renderExplorer();

		await expect.element(page.getByText("Person")).toBeVisible();
		await expect.element(page.getByText("12")).toBeVisible();
		await expect.element(page.getByText("Organization")).toBeVisible();
		await expect.element(page.getByText("3.5")).toBeVisible();

		expect(otherRequests).toEqual([]);
		expect(queryRequests.length).toBeGreaterThanOrEqual(1);
		const url = lastRequest();
		expect(param(url, "category")).toBe("annotation");
		expect(param(url, "display")).toBe("ontology_node");
		expect(param(url, "value")).toBe("mention_count");
		expect(param(url, "cursor")).toBe("1");
		expect(param(url, "limit")).toBe("25");
		expect(param(url, "aggregation")).toBeNull();
		expect(keysOf(url)).toEqual([]);

		expect(optionValues(categorySelect())).toEqual([
			"annotation",
			"topic",
			"annotation_metadata",
			"sentence_metadata",
			"document_metadata",
		]);
		expect(optionValues(displaySelect())).toEqual([
			"ontology_node",
			"ontology_node_content",
			"normalized_content",
		]);
		expect(optionValues(valueSelect())).toEqual([
			"mention_count",
			"sentence_count",
			"document_count",
		]);
		await expect.element(aggregationSelect()).not.toBeInTheDocument();
	});

	it("hides Display and falls back Value when switching to topic", async () => {
		await renderExplorer();
		await expect.element(page.getByText("Person")).toBeVisible();

		await categorySelect().selectOptions("topic");

		await expect.element(displaySelect()).not.toBeInTheDocument();
		expect(optionValues(valueSelect())).toEqual([
			"sentence_count",
			"document_count",
		]);

		await vi.waitFor(() => {
			expect(param(lastRequest(), "category")).toBe("topic");
		});
		const url = lastRequest();
		expect(param(url, "display")).toBeNull();
		expect(param(url, "value")).toBe("sentence_count");
		expect(param(url, "aggregation")).toBeNull();
		expect(keysOf(url)).toEqual([]);
	});

	it("shows metadata keys, filters to numeric/boolean for metadata_value, and shows Aggregation", async () => {
		await renderExplorer();
		await expect.element(page.getByText("Person")).toBeVisible();

		await categorySelect().selectOptions("document_metadata");

		await expect.element(keyCheckbox("author")).toBeVisible();
		await expect.element(keyCheckbox("published_at")).toBeVisible();
		await expect.element(keyCheckbox("reviewed")).toBeVisible();
		await expect.element(keyCheckbox("year")).toBeVisible();
		expect(metadataRequests).toBe(1);

		expect(optionValues(displaySelect())).toEqual([
			"metadata_value",
			"metadata_name",
			"metadata_name_value",
		]);
		expect(optionValues(valueSelect())).toEqual([
			"document_count",
			"metadata_value",
		]);

		// Choose both string and int keys when counting documents.
		await keyCheckbox("author").click();
		await keyCheckbox("year").click();
		await vi.waitFor(() => {
			expect(keysOf(lastRequest())).toEqual(["author", "year"]);
		});

		// Switching value to metadata_value reveals Aggregation, filters checkboxes, and prunes non-numeric keys.
		await valueSelect().selectOptions("metadata_value");
		await expect.element(aggregationSelect()).toBeVisible();
		await expect.element(keyCheckbox("author")).not.toBeInTheDocument();
		await expect
			.element(keyCheckbox("published_at"))
			.not.toBeInTheDocument();
		await expect.element(keyCheckbox("reviewed")).toBeVisible();
		await expect.element(keyCheckbox("year")).toBeVisible();

		await vi.waitFor(() => {
			const url = lastRequest();
			return (
				param(url, "value") === "metadata_value" &&
				param(url, "aggregation") === "mean" &&
				keysOf(url).join(",") === "year"
			);
		});

		await aggregationSelect().selectOptions("sum");
		await vi.waitFor(() => {
			expect(param(lastRequest(), "aggregation")).toBe("sum");
		});

		await page.getByRole("button", { name: "All keys" }).click();
		await vi.waitFor(() => {
			expect(keysOf(lastRequest())).toEqual([]);
		});

		// Switching to annotation_metadata preserves metadata_value, exposes all four value options, and shows numeric/boolean keys until value changes to a count metric.
		await categorySelect().selectOptions("annotation_metadata");
		await expect.element(keyCheckbox("confidence")).toBeVisible();
		await expect.element(keyCheckbox("sentiment")).not.toBeInTheDocument();
		expect(optionValues(valueSelect())).toEqual([
			"mention_count",
			"sentence_count",
			"document_count",
			"metadata_value",
		]);
		await valueSelect().selectOptions("mention_count");
		await expect.element(keyCheckbox("sentiment")).toBeVisible();
		await keyCheckbox("confidence").click();
		await vi.waitFor(() => {
			expect(param(lastRequest(), "category")).toBe(
				"annotation_metadata",
			);
			expect(param(lastRequest(), "value")).toBe("mention_count");
			expect(keysOf(lastRequest())).toEqual(["confidence"]);
		});
	});

	it("supports Previous/Next pagination and resets to page 1 when any control changes", async () => {
		responder = pagedResponder;
		await renderExplorer();

		await expect.element(page.getByText("item-1")).toBeVisible();
		await expect
			.element(page.getByText("Page 1 of 3 (3 total)"))
			.toBeVisible();
		await expect.element(previousButton()).toBeDisabled();
		await expect.element(nextButton()).toBeEnabled();

		await nextButton().click();
		await expect.element(page.getByText("item-2")).toBeVisible();
		await expect
			.element(page.getByText("Page 2 of 3 (3 total)"))
			.toBeVisible();
		expect(cursorOf(lastRequest())).toBe("2");

		await previousButton().click();
		await expect.element(page.getByText("item-1")).toBeVisible();
		await expect
			.element(page.getByText("Page 1 of 3 (3 total)"))
			.toBeVisible();
		expect(cursorOf(lastRequest())).toBe("1");

		await nextButton().click();
		await expect.element(page.getByText("item-2")).toBeVisible();
		expect(cursorOf(lastRequest())).toBe("2");

		// Changing display resets cursor back to 1.
		await displaySelect().selectOptions("normalized_content");
		await vi.waitFor(() => {
			const url = lastRequest();
			expect(param(url, "display")).toBe("normalized_content");
			expect(cursorOf(url)).toBe("1");
		});
		await expect
			.element(page.getByText("Page 1 of 3 (3 total)"))
			.toBeVisible();
	});

	it("renders empty state and error alert without leaking server messages", async () => {
		responder = () => json(pageOf([]));
		await renderExplorer();
		await expect
			.element(page.getByText("No analytics results matched your query."))
			.toBeVisible();

		responder = () => json({ detail: "psql secret leak", code: 500 }, 500);
		await displaySelect().selectOptions("normalized_content");
		await expect
			.element(page.getByRole("alert"))
			.toHaveTextContent("Failed to load analytics");
		await expect
			.element(page.getByText("psql secret leak"))
			.not.toBeInTheDocument();

		responder = () =>
			json({ detail: "Metadata entry not found", code: 404 }, 404);
		await categorySelect().selectOptions("sentence_metadata");
		await expect
			.element(
				page.getByText(
					"No ontology node or metadata key has that name.",
				),
			)
			.toBeVisible();
	});

	it("shows an error alert when loading metadata keys fails", async () => {
		metadataResponder = () =>
			json({ detail: "metadata failure", code: 500 }, 500);
		await renderExplorer();
		await expect.element(page.getByText("Person")).toBeVisible();

		await categorySelect().selectOptions("annotation_metadata");
		await expect
			.element(page.getByText("Failed to load metadata keys."))
			.toBeVisible();
	});

	it("escapes display strings as plain text", async () => {
		responder = () =>
			json(pageOf([{ display: "<script>alert(1)</script>", value: 2 }]));
		await renderExplorer();
		await expect
			.element(page.getByText("<script>alert(1)</script>"))
			.toBeVisible();
	});
});

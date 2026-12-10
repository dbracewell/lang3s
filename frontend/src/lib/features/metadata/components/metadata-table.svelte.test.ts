import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import MetadataTable from "#lib/features/metadata/components/metadata-table.svelte";
import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";

// Story 098-metadata-table-sorting-pagination.
//   criterion 1: the Source, Name, Data Type and Formatter headers are sort buttons. An unsorted column sorts
//                ascending; the sorted column toggles. The sorted column shows an up or down arrow and aria-sort
//                ascending/descending; the others have aria-sort="none". Ties: Source, then Name, ascending.
//   criterion 2: sorting and paging happen in the browser over the full GET /metadata response; a missing
//                formatter sorts as "".
//   criterion 3: the sort lives in `sort` and `dir`; missing or invalid values fall back to source / asc;
//                changing the sort removes `offset`.
//   criterion 4: at most PAGE_SIZE rows starting at `offset`; OffsetPagination below the table; page links keep
//                sort and dir; the Edit link keeps the dialog params (and the current sort, dir and offset).
//   criterion 5: deleting the last row on the last page shows the new last page; an offset past the last row is
//                replaced (no new history entry) by the last page's offset; one page means no page links.
//
// `fetch` is stubbed so the real generated client and TanStack Query run.

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
const confirmMock = vi.hoisted(() =>
	vi.fn<(...args: unknown[]) => Promise<boolean>>(),
);

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/system/metadata");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/system/metadata");
			window.history.replaceState(
				{},
				"",
				currentUrl.pathname + currentUrl.search,
			);
			for (const listener of listeners) {
				listener();
			}
		},
	};
});

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
}));

vi.mock("#lib/components/confirmation-dialog/index.ts", () => ({
	confirm: confirmMock,
}));

// Wraps the shared OffsetPagination component so tests can see that the table renders it, and with what.
const offsetPaginationProps = vi.hoisted(
	() => [] as { total: number; offset: number; perPage: number }[],
);

vi.mock("#lib/components/offset-pagination.svelte", async (importOriginal) => {
	const original = (
		await importOriginal<
			typeof import("#lib/components/offset-pagination.svelte")
		>()
	).default;
	function OffsetPaginationSpy(
		...args: Parameters<typeof original>
	): ReturnType<typeof original> {
		offsetPaginationProps.push(args[1]);
		return original(...args);
	}
	return { default: OffsetPaginationSpy };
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

const METADATA_PATH = "/api/py/metadata";
const DELETE_PREFIX = "/api/py/metadata/";

type GroupKey = "documents" | "annotations" | "sentences";
type SourceName = "document" | "annotation" | "sentence";
type DataType =
	"string" | "string_array" | "int" | "float" | "boolean" | "date";

type Definition = {
	group: GroupKey;
	name: string;
	dataType: DataType;
	formatter: string | null;
};

const SOURCE_FOR: Record<GroupKey, SourceName> = {
	documents: "document",
	annotations: "annotation",
	sentences: "sentence",
};

let definitions: Definition[];
let getRequests: number;
let deleteIds: string[];
let otherRequests: string[];

const idFor = (name: string) => {
	const hex = Array.from(name)
		.map((c) => c.charCodeAt(0).toString(16).padStart(2, "0"))
		.join("")
		.slice(0, 12)
		.padStart(12, "0");
	return `00000000-0000-4000-8000-${hex}`;
};

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function responseBody() {
	const body: Record<GroupKey, Record<string, unknown>> = {
		documents: {},
		annotations: {},
		sentences: {},
	};
	for (const d of definitions) {
		body[d.group][d.name] = {
			id: idFor(d.name),
			source: SOURCE_FOR[d.group],
			name: d.name,
			data_type: d.dataType,
			formatter: d.formatter,
		};
	}
	return body;
}

function stubFetch() {
	getRequests = 0;
	deleteIds = [];
	otherRequests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method === "GET" && url.pathname === METADATA_PATH) {
				getRequests += 1;
				return json(responseBody());
			}
			if (
				request.method === "DELETE" &&
				url.pathname.startsWith(DELETE_PREFIX)
			) {
				const id = url.pathname.slice(DELETE_PREFIX.length);
				deleteIds.push(id);
				definitions = definitions.filter((d) => idFor(d.name) !== id);
				return json(true);
			}
			otherRequests.push(`${request.method} ${url.pathname}`);
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const def = (
	group: GroupKey,
	name: string,
	dataType: DataType = "string",
	formatter: string | null = null,
): Definition => ({ group, name, dataType, formatter });

/**
 * PAGE_SIZE + 5 definitions across the three sources. In the default (source asc, name asc) order:
 *   annotations: m1, m2; documents: a00 .. a{PAGE_SIZE - 1}; sentences: z1, z2, z3.
 * The globally-last names (z3, z2, z1) belong to the source that sorts last.
 */
function manyDefinitions(): Definition[] {
	const docs = Array.from({ length: PAGE_SIZE }, (_, i) =>
		def("documents", `a${String(i).padStart(2, "0")}`, "int"),
	);
	return [
		def("sentences", "z2", "date"),
		...docs.slice(10),
		def("annotations", "m2", "float"),
		def("sentences", "z1", "date"),
		...docs.slice(0, 10),
		def("annotations", "m1", "float"),
		def("sentences", "z3", "date"),
	];
}

/** The manyDefinitions() names in default (source asc, name asc) order. */
function defaultOrder(): string[] {
	return [
		"m1",
		"m2",
		...Array.from(
			{ length: PAGE_SIZE },
			(_, i) => `a${String(i).padStart(2, "0")}`,
		),
		"z1",
		"z2",
		"z3",
	];
}

let queryClient: QueryClient;

async function renderTable() {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false, refetchOnWindowFocus: false },
			mutations: { retry: false },
		},
	});
	return render(
		MetadataTable,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

async function renderLoaded() {
	const screen = await renderTable();
	await vi.waitFor(() =>
		expect(document.querySelectorAll("tbody tr").length).toBeGreaterThan(0),
	);
	return screen;
}

function bodyRows(): HTMLTableRowElement[] {
	return Array.from(
		document.querySelectorAll<HTMLTableRowElement>("tbody tr"),
	);
}

function cells(row: HTMLTableRowElement): string[] {
	return Array.from(row.children).map((c) => c.textContent?.trim() ?? "");
}

/** Visible rows as [source, name, data type, formatter]. */
function visibleRows(): string[][] {
	return bodyRows().map((r) => cells(r).slice(0, 4));
}

function visibleNames(): string[] {
	return visibleRows().map((r) => r[1]!);
}

const header = (name: string) =>
	page.getByRole("columnheader", { name, exact: true });
const sortButton = (name: string) =>
	page.getByRole("button", { name, exact: true });

function arrows(label: string): { up: boolean; down: boolean } {
	const button = sortButton(label).element();
	return {
		up: button.querySelector("svg.lucide-arrow-up") !== null,
		down: button.querySelector("svg.lucide-arrow-down") !== null,
	};
}

/** True when `goto` replaced the current history entry with a URL whose `offset` is `offset`. */
function replacedWithOffset(offset: string | null): boolean {
	return vi.mocked(goto).mock.calls.some(([href, options]) => {
		const url = new URL(String(href), "http://localhost/system/metadata");
		const opts = options as { replace?: boolean } | undefined;
		return (
			url.searchParams.get("offset") === offset && opts?.replace === true
		);
	});
}

const COLUMNS = ["Source", "Name", "Data Type", "Formatter"] as const;
type Column = (typeof COLUMNS)[number];
const KEY_FOR: Record<Column, string> = {
	Source: "source",
	Name: "name",
	"Data Type": "dataType",
	Formatter: "formatter",
};

beforeEach(() => {
	navState.setUrl("http://localhost/system/metadata");
	vi.mocked(goto).mockClear();
	offsetPaginationProps.length = 0;
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	confirmMock.mockReset();
	confirmMock.mockResolvedValue(true);
	definitions = [
		def("sentences", "bravo", "int", "fmt_c"),
		def("documents", "delta", "string", null),
		def("annotations", "alpha", "float", "fmt_a"),
		def("documents", "charlie", "boolean", "fmt_b"),
	];
	stubFetch();
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("MetadataTable sort headers (criterion 1)", () => {
	it.each(COLUMNS)("the %s header is a button", async (column) => {
		await renderLoaded();

		await expect
			.element(
				header(column).getByRole("button", {
					name: column,
					exact: true,
				}),
			)
			.toBeVisible();
	});

	it("without sort params marks Source ascending and the others none", async () => {
		await renderLoaded();

		await expect
			.element(header("Source"))
			.toHaveAttribute("aria-sort", "ascending");
		expect(arrows("Source")).toEqual({ up: true, down: false });
		for (const column of COLUMNS.filter((c) => c !== "Source")) {
			await expect
				.element(header(column))
				.toHaveAttribute("aria-sort", "none");
			expect(arrows(column)).toEqual({ up: false, down: false });
		}
	});

	it.each([
		["source", "desc", "Source"],
		["name", "asc", "Name"],
		["name", "desc", "Name"],
		["dataType", "asc", "Data Type"],
		["formatter", "desc", "Formatter"],
	] as const)(
		"sort=%s dir=%s marks only %s as sorted, with the matching arrow",
		async (sort, dir, label) => {
			navState.setUrl(
				`http://localhost/system/metadata?sort=${sort}&dir=${dir}`,
			);
			await renderLoaded();

			await expect
				.element(header(label))
				.toHaveAttribute(
					"aria-sort",
					dir === "asc" ? "ascending" : "descending",
				);
			expect(arrows(label)).toEqual({
				up: dir === "asc",
				down: dir === "desc",
			});
			for (const column of COLUMNS.filter((c) => c !== label)) {
				await expect
					.element(header(column))
					.toHaveAttribute("aria-sort", "none");
				expect(arrows(column)).toEqual({ up: false, down: false });
			}
		},
	);

	it.each(["Name", "Data Type", "Formatter"] as const)(
		"clicking unsorted %s navigates to its key with dir=asc",
		async (label) => {
			await renderLoaded();

			await sortButton(label).click();

			expect(goto).toHaveBeenCalledTimes(1);
			expect(navState.url.pathname).toBe("/system/metadata");
			expect(navState.url.searchParams.get("sort")).toBe(KEY_FOR[label]);
			expect(navState.url.searchParams.get("dir")).toBe("asc");
		},
	);

	it("clicking unsorted Source (while sorted by name desc) navigates to sort=source dir=asc", async () => {
		navState.setUrl("http://localhost/system/metadata?sort=name&dir=desc");
		await renderLoaded();

		await sortButton("Source").click();

		expect(goto).toHaveBeenCalledTimes(1);
		expect(navState.url.searchParams.get("sort")).toBe("source");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
	});

	it("clicking the default sorted Source column toggles it to descending", async () => {
		await renderLoaded();

		await sortButton("Source").click();

		expect(navState.url.searchParams.get("sort")).toBe("source");
		expect(navState.url.searchParams.get("dir")).toBe("desc");
		await expect
			.element(header("Source"))
			.toHaveAttribute("aria-sort", "descending");
		expect(arrows("Source")).toEqual({ up: false, down: true });
	});

	it("clicking the sorted descending column toggles it to ascending", async () => {
		navState.setUrl(
			"http://localhost/system/metadata?sort=dataType&dir=desc",
		);
		await renderLoaded();

		await sortButton("Data Type").click();

		expect(navState.url.searchParams.get("sort")).toBe("dataType");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
	});

	it("re-sorts the rows when the sort changes", async () => {
		await renderLoaded();
		expect(visibleNames()).toEqual(["alpha", "charlie", "delta", "bravo"]);

		await sortButton("Name").click();

		await vi.waitFor(() =>
			expect(visibleNames()).toEqual([
				"alpha",
				"bravo",
				"charlie",
				"delta",
			]),
		);
	});

	it("breaks ties by source, then name, ascending even when descending", async () => {
		definitions = [
			def("sentences", "zulu", "int"),
			def("documents", "yankee", "int"),
			def("documents", "xray", "int"),
			def("annotations", "whiskey", "string"),
			def("annotations", "victor", "int"),
		];
		navState.setUrl(
			"http://localhost/system/metadata?sort=dataType&dir=desc",
		);
		await renderLoaded();

		await vi.waitFor(() =>
			expect(visibleRows().map((r) => `${r[0]}/${r[1]}`)).toEqual([
				"annotations/whiskey",
				"annotations/victor",
				"documents/xray",
				"documents/yankee",
				"sentences/zulu",
			]),
		);
	});
});

describe("MetadataTable sorts every definition (criterion 2)", () => {
	it("sorting by name desc puts the globally-last names on the first page", async () => {
		definitions = manyDefinitions();
		navState.setUrl("http://localhost/system/metadata?sort=name&dir=desc");
		await renderLoaded();

		const expected = [...defaultOrder()].sort().reverse();
		await vi.waitFor(() =>
			expect(visibleNames()).toEqual(expected.slice(0, PAGE_SIZE)),
		);
		expect(visibleNames().slice(0, 5)).toEqual([
			"z3",
			"z2",
			"z1",
			"m2",
			"m1",
		]);
		expect(getRequests).toBe(1);
	});

	it("the default order runs across sources before paging", async () => {
		definitions = manyDefinitions();
		await renderLoaded();

		await vi.waitFor(() =>
			expect(visibleNames()).toEqual(defaultOrder().slice(0, PAGE_SIZE)),
		);
	});

	it("sorts a missing formatter as an empty string", async () => {
		navState.setUrl(
			"http://localhost/system/metadata?sort=formatter&dir=asc",
		);
		await renderLoaded();

		await vi.waitFor(() =>
			expect(visibleRows()).toEqual([
				["documents", "delta", "string", ""],
				["annotations", "alpha", "float", "fmt_a"],
				["documents", "charlie", "boolean", "fmt_b"],
				["sentences", "bravo", "int", "fmt_c"],
			]),
		);
	});

	it("sorts a missing formatter last when descending", async () => {
		navState.setUrl(
			"http://localhost/system/metadata?sort=formatter&dir=desc",
		);
		await renderLoaded();

		await vi.waitFor(() =>
			expect(visibleNames()).toEqual([
				"bravo",
				"charlie",
				"alpha",
				"delta",
			]),
		);
	});
});

describe("MetadataTable URL state (criterion 3)", () => {
	it.each([
		["sort=bogus&dir=sideways"],
		["sort=&dir="],
		["sort=Name&dir=ASC"],
		["dir=up"],
	])("?%s falls back to source asc", async (search) => {
		navState.setUrl(`http://localhost/system/metadata?${search}`);
		await renderLoaded();

		await expect
			.element(header("Source"))
			.toHaveAttribute("aria-sort", "ascending");
		expect(visibleNames()).toEqual(["alpha", "charlie", "delta", "bravo"]);
	});

	it("an invalid sort keeps a valid dir", async () => {
		navState.setUrl("http://localhost/system/metadata?sort=bogus&dir=desc");
		await renderLoaded();

		await expect
			.element(header("Source"))
			.toHaveAttribute("aria-sort", "descending");
		expect(visibleNames()).toEqual(["bravo", "charlie", "delta", "alpha"]);
	});

	it("an invalid dir keeps a valid sort", async () => {
		navState.setUrl(
			"http://localhost/system/metadata?sort=name&dir=sideways",
		);
		await renderLoaded();

		await expect
			.element(header("Name"))
			.toHaveAttribute("aria-sort", "ascending");
		expect(visibleNames()).toEqual(["alpha", "bravo", "charlie", "delta"]);
	});

	it("changing the sort removes offset and keeps other params", async () => {
		definitions = manyDefinitions();
		navState.setUrl(
			`http://localhost/system/metadata?offset=${PAGE_SIZE}&keep=me&sort=name&dir=asc`,
		);
		await renderLoaded();

		await sortButton("Data Type").click();

		expect(goto).toHaveBeenCalledTimes(1);
		const url = navState.url;
		expect(url.pathname).toBe("/system/metadata");
		expect(url.searchParams.get("sort")).toBe("dataType");
		expect(url.searchParams.get("dir")).toBe("asc");
		expect(url.searchParams.has("offset")).toBe(false);
		expect(url.searchParams.get("keep")).toBe("me");
	});

	it("toggling the direction also removes offset", async () => {
		definitions = manyDefinitions();
		navState.setUrl(
			`http://localhost/system/metadata?offset=${PAGE_SIZE}&sort=source&dir=asc`,
		);
		await renderLoaded();

		await sortButton("Source").click();

		expect(navState.url.searchParams.get("dir")).toBe("desc");
		expect(navState.url.searchParams.has("offset")).toBe(false);
		await vi.waitFor(() =>
			expect(visibleNames().slice(0, 3)).toEqual(["z1", "z2", "z3"]),
		);
	});
});

describe("MetadataTable paging (criterion 4)", () => {
	it("shows at most PAGE_SIZE rows on the first page", async () => {
		definitions = manyDefinitions();
		await renderLoaded();

		await vi.waitFor(() => expect(bodyRows()).toHaveLength(PAGE_SIZE));
	});

	it("shows the rows starting at offset", async () => {
		definitions = manyDefinitions();
		navState.setUrl(`http://localhost/system/metadata?offset=${PAGE_SIZE}`);
		await renderLoaded();

		await vi.waitFor(() =>
			expect(visibleNames()).toEqual(defaultOrder().slice(PAGE_SIZE)),
		);
	});

	it("treats an unparseable offset as the first page", async () => {
		definitions = manyDefinitions();
		navState.setUrl("http://localhost/system/metadata?offset=abc");
		await renderLoaded();

		await vi.waitFor(() =>
			expect(visibleNames()).toEqual(defaultOrder().slice(0, PAGE_SIZE)),
		);
	});

	it("renders OffsetPagination with the row count, offset and PAGE_SIZE", async () => {
		definitions = manyDefinitions();
		navState.setUrl(`http://localhost/system/metadata?offset=${PAGE_SIZE}`);
		await renderLoaded();

		await vi.waitFor(() =>
			expect(offsetPaginationProps.length).toBeGreaterThan(0),
		);
		const props = offsetPaginationProps[offsetPaginationProps.length - 1]!;
		expect(props.total).toBe(PAGE_SIZE + 5);
		expect(props.offset).toBe(PAGE_SIZE);
		expect(props.perPage).toBe(PAGE_SIZE);
		await expect
			.element(page.getByRole("button", { name: "Page 2", exact: true }))
			.toBeVisible();
	});

	it("renders the pagination below the table", async () => {
		definitions = manyDefinitions();
		await renderLoaded();

		const pagination = await vi.waitFor(() => {
			const el = document.querySelector('[data-slot="pagination"]');
			if (!el) throw new Error("no pagination");
			return el;
		});
		const table = document.querySelector("table")!;
		expect(
			table.compareDocumentPosition(pagination) &
				Node.DOCUMENT_POSITION_FOLLOWING,
		).toBeTruthy();
	});

	it("page links set offset and keep sort and dir", async () => {
		definitions = manyDefinitions();
		navState.setUrl("http://localhost/system/metadata?sort=name&dir=desc");
		await renderLoaded();

		await page.getByRole("button", { name: "Page 2", exact: true }).click();

		await vi.waitFor(() =>
			expect(navState.url.searchParams.get("offset")).toBe(
				String(PAGE_SIZE),
			),
		);
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("desc");
		const expected = [...defaultOrder()].sort().reverse();
		await vi.waitFor(() =>
			expect(visibleNames()).toEqual(expected.slice(PAGE_SIZE)),
		);
	});

	it("the Edit link carries the dialog params and keeps sort, dir and offset", async () => {
		definitions = manyDefinitions();
		navState.setUrl(
			`http://localhost/system/metadata?sort=name&dir=desc&offset=${PAGE_SIZE}`,
		);
		await renderLoaded();

		const link = page.getByRole("link", { name: "Edit a00", exact: true });
		await expect.element(link).toBeVisible();
		const href = link.element().getAttribute("href")!;
		const url = new URL(href, "http://localhost/system/metadata");

		expect(url.pathname).toBe("/system/metadata");
		expect(url.searchParams.get("edit")).toBe("true");
		expect(url.searchParams.get("id")).toBe(idFor("a00"));
		expect(url.searchParams.get("source")).toBe("document");
		expect(url.searchParams.get("name")).toBe("a00");
		expect(url.searchParams.get("dataType")).toBe("int");
		expect(url.searchParams.has("formatter")).toBe(false);
		expect(url.searchParams.get("sort")).toBe("name");
		expect(url.searchParams.get("dir")).toBe("desc");
		expect(url.searchParams.get("offset")).toBe(String(PAGE_SIZE));
	});

	it("the Edit link includes the formatter when there is one", async () => {
		await renderLoaded();

		const link = page.getByRole("link", {
			name: "Edit bravo",
			exact: true,
		});
		await expect.element(link).toBeVisible();
		const url = new URL(
			link.element().getAttribute("href")!,
			"http://localhost/system/metadata",
		);

		expect(url.searchParams.get("edit")).toBe("true");
		expect(url.searchParams.get("source")).toBe("sentence");
		expect(url.searchParams.get("dataType")).toBe("int");
		expect(url.searchParams.get("formatter")).toBe("fmt_c");
	});

	it("the Edit link of a row without a formatter drops a formatter param from the current URL", async () => {
		navState.setUrl(
			"http://localhost/system/metadata?sort=name&dir=desc&offset=0&formatter=%25Y",
		);
		await renderLoaded();

		const link = page.getByRole("link", {
			name: "Edit delta",
			exact: true,
		});
		await expect.element(link).toBeVisible();
		const url = new URL(
			link.element().getAttribute("href")!,
			"http://localhost/system/metadata",
		);

		expect(url.searchParams.has("formatter")).toBe(false);
		expect(url.searchParams.get("sort")).toBe("name");
		expect(url.searchParams.get("dir")).toBe("desc");
		expect(url.searchParams.get("offset")).toBe("0");
		expect(url.searchParams.get("edit")).toBe("true");
		expect(url.searchParams.get("id")).toBe(idFor("delta"));
		expect(url.searchParams.get("source")).toBe("document");
		expect(url.searchParams.get("name")).toBe("delta");
		expect(url.searchParams.get("dataType")).toBe("string");
	});

	it("the Edit link of a row with an empty formatter has no formatter param", async () => {
		definitions = [...definitions, def("documents", "echo", "string", "")];
		await renderLoaded();

		const link = page.getByRole("link", {
			name: "Edit echo",
			exact: true,
		});
		await expect.element(link).toBeVisible();
		const href = link.element().getAttribute("href")!;
		const url = new URL(href, "http://localhost/system/metadata");

		expect(url.searchParams.get("edit")).toBe("true");
		expect(url.searchParams.get("name")).toBe("echo");
		expect(href).not.toContain("formatter=");
		expect(url.searchParams.has("formatter")).toBe(false);
	});
});

describe("MetadataTable out-of-range pages (criterion 5)", () => {
	it("replaces an offset past the last row with the last page's offset", async () => {
		definitions = manyDefinitions();
		navState.setUrl(
			`http://localhost/system/metadata?offset=${PAGE_SIZE * 5}&sort=name&dir=asc`,
		);
		await renderTable();

		await vi.waitFor(() =>
			expect(replacedWithOffset(String(PAGE_SIZE))).toBe(true),
		);
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
		await vi.waitFor(() => expect(bodyRows()).toHaveLength(5));
	});

	it("deleting the last row on the last page shows the new last page", async () => {
		definitions = manyDefinitions().filter(
			(d) => !["z2", "z3", "m2", "a19"].includes(d.name),
		);
		expect(definitions).toHaveLength(PAGE_SIZE + 1);
		navState.setUrl(`http://localhost/system/metadata?offset=${PAGE_SIZE}`);
		await renderLoaded();
		await vi.waitFor(() => expect(visibleNames()).toEqual(["z1"]));

		await page
			.getByRole("button", { name: "Delete z1", exact: true })
			.click();

		await vi.waitFor(() => expect(deleteIds).toEqual([idFor("z1")]));
		await vi.waitFor(() => expect(replacedWithOffset("0")).toBe(true));
		await vi.waitFor(() => expect(bodyRows()).toHaveLength(PAGE_SIZE));
		expect(visibleNames()).not.toContain("z1");
		expect(otherRequests).toEqual([]);
	});

	it("shows no page links when all definitions fit on one page", async () => {
		definitions = manyDefinitions().slice(0, PAGE_SIZE);
		await renderLoaded();

		await vi.waitFor(() => expect(bodyRows()).toHaveLength(PAGE_SIZE));
		expect(document.querySelector('[data-slot="pagination"]')).toBeNull();
		expect(
			page.getByRole("button", { name: "Page 2", exact: true }).query(),
		).toBeNull();
	});
});

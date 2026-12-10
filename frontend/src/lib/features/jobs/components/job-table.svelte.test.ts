import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import {
	eventBus,
	type EventPayloadMap,
} from "#lib/features/common/events/index.ts";
import { JOB_STATUS_COLORS, JobTable } from "#lib/features/jobs/index.ts";
import { MAX_JOB_PAGE } from "#lib/features/jobs/schemas.ts";

// Story 095-job-tracker-page.
//   criterion 2: the table (Id, Name, Status, Start Time, Elapsed, Progress) shows PAGE_SIZE rows per page from
//                GET /job with page links; the body scrolls while header and pagination stay fixed; loading, empty
//                and error states are shown.
//   criterion 3: header clicks sort server-side and toggle direction; the Filter dialog filters server-side and
//                returns to page 1; page, sort and filters are kept in the URL.
//   criterion 4: status badges are coloured per status, Start Time is shown in local time, Elapsed ticks every
//                second for running jobs, Progress shows a bar, completed/total and the failed count.
//   criterion 5: waiting/running jobs can be cancelled (PUT /job status=cancelled) after confirmation; Bulk Delete
//                selection mode (Select All for the page, exit, delete/cancel selected after confirmation) reports
//                successes and failures with toasts, then refetches.
//   criterion 6: `job:update` patches the matching row on the current page; a new, deleted or filtered-out job
//                triggers at most one refetch per second.
//
// Story 096-job-table-offset-pagination.
//   criterion 1: the footer renders the shared `#lib/components/offset-pagination.svelte` page links, with the
//                `N jobs` count beside them in the fixed footer.
//   criterion 2: the page is kept in the `offset` search param (sanitizeOffsetParam), not `page`; GET /job is
//                called with cursor = floor(offset / PAGE_SIZE) + 1.
//   criterion 3: a page link sets offset = (page - 1) * PAGE_SIZE and keeps sort, dir, name and status; changing
//                the sort or applying filters removes `offset`.
//   criterion 4: an offset at or past the last job is replaced (no new history entry) by the last real page's
//                offset once the server has answered; a missing, negative or non-numeric offset shows page 1.
//   criterion 5: when all jobs fit on one page no page links are shown, but the job count is.
// Tests that changed for story 096 name its criteria as "096 cN"; the rest are story 095 tests.
//
// `fetch` is stubbed so the real generated client runs. Events go straight onto the shared `eventBus`; the SSE
// stream is replaced so no SharedWorker or network connection is opened.

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
const confirmMock = vi.hoisted(() =>
	vi.fn<(...args: unknown[]) => Promise<boolean>>(),
);

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/system/jobs");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/system/jobs");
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

vi.mock("#lib/workers/sse-client.svelte.ts", () => ({
	SSEStream: class {
		get status() {
			return "idle";
		}
		signIn() {}
		signOut() {}
	},
}));

// Wraps the shared OffsetPagination component so tests can see that the job table renders it, and with what.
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

const JOB_PATH = "/api/py/job";
const DELETE_PREFIX = "/api/py/job/id/";

type JobFixture = EventPayloadMap["job:update"];

let listRequests: URL[] = [];
let putBodies: Record<string, unknown>[] = [];
let deleteIds: number[] = [];
let otherRequests: string[] = [];
let listResponder: (url: URL) => Response | Promise<Response>;
let deleteResponder: (id: number) => Response | Promise<Response>;
let putResponder: (
	body: Record<string, unknown>,
) => Response | Promise<Response>;
let jobs: JobFixture[];

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function pageOf(
	items: JobFixture[],
	{
		total = items.length,
		total_pages = items.length ? 1 : 0,
		next_cursor = null as number | null,
		previous_cursor = null as number | null,
	} = {},
) {
	return { items, total, total_pages, next_cursor, previous_cursor };
}

function makeJobs(): JobFixture[] {
	const now = Date.now();
	return [
		{
			id: 4,
			name: "Ingest alpha",
			status: "running",
			type_: "annotation",
			user_id: "user-1",
			total: 10,
			completed: 4,
			failed: 1,
			created_at: new Date(now - 120_000).toISOString(),
			started_at: new Date(now - 65_000).toISOString(),
			completed_at: null,
			deleting: false,
		},
		{
			id: 3,
			name: "Ingest beta",
			status: "waiting",
			type_: "annotation",
			user_id: "user-1",
			total: 5,
			completed: 0,
			failed: 0,
			created_at: new Date(now - 60_000).toISOString(),
			started_at: null,
			completed_at: null,
			deleting: false,
		},
		{
			id: 2,
			name: "Report gamma",
			status: "completed",
			type_: "analyticsupdate",
			user_id: "user-1",
			total: 8,
			completed: 8,
			failed: 0,
			created_at: "2026-12-01T09:59:00Z",
			started_at: "2026-12-01T10:00:00Z",
			completed_at: "2026-12-01T10:02:05Z",
			deleting: false,
		},
		{
			id: 1,
			name: "Export delta",
			status: "failed",
			type_: "other",
			user_id: "user-1",
			total: 4,
			completed: 1,
			failed: 3,
			created_at: "2026-12-01T08:59:00Z",
			started_at: "2026-12-01T09:00:00Z",
			completed_at: "2026-12-01T09:00:45Z",
			deleting: false,
		},
	];
}

function stubFetch() {
	listRequests = [];
	putBodies = [];
	deleteIds = [];
	otherRequests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method === "GET" && url.pathname === JOB_PATH) {
				listRequests.push(url);
				return listResponder(url);
			}
			if (request.method === "PUT" && url.pathname === JOB_PATH) {
				const body = JSON.parse(await request.clone().text()) as Record<
					string,
					unknown
				>;
				putBodies.push(body);
				return putResponder(body);
			}
			if (
				request.method === "DELETE" &&
				url.pathname.startsWith(DELETE_PREFIX)
			) {
				const id = Number(url.pathname.slice(DELETE_PREFIX.length));
				deleteIds.push(id);
				return deleteResponder(id);
			}
			otherRequests.push(`${request.method} ${url.pathname}`);
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const lastRequest = () => listRequests[listRequests.length - 1]!;
const cursors = () => listRequests.map((url) => url.searchParams.get("cursor"));

/** True when `goto` replaced the current history entry with a URL whose `offset` is `offset`. */
function replacedWithOffset(offset: string | null): boolean {
	return vi.mocked(goto).mock.calls.some(([href, options]) => {
		const url = new URL(String(href), "http://localhost/system/jobs");
		const opts = options as { replace?: boolean } | undefined;
		return (
			url.searchParams.get("offset") === offset && opts?.replace === true
		);
	});
}
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

let queryClient: QueryClient;

async function renderTable() {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false, refetchOnWindowFocus: false },
			mutations: { retry: false },
		},
	});
	return render(
		JobTable,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

async function renderLoaded() {
	const screen = await renderTable();
	await expect
		.element(page.getByText("Ingest alpha", { exact: true }))
		.toBeVisible();
	return screen;
}

function rowFor(name: string): HTMLTableRowElement {
	const row = Array.from(
		document.querySelectorAll<HTMLTableRowElement>("tbody tr"),
	).find((tr) => tr.textContent?.includes(name));
	if (!row) throw new Error(`No row for ${name}`);
	return row;
}

function cellTexts(name: string): string[] {
	return Array.from(rowFor(name).querySelectorAll("td")).map(
		(td) => td.textContent?.trim() ?? "",
	);
}

/** Elapsed seconds in a row, accepting every `formatDuration` form ("9s", "1m 05s", "1h 00m 05s"). */
function anyElapsedSeconds(name: string): number {
	for (const text of cellTexts(name)) {
		const match = /^(?:(\d+)h )?(?:(\d+)m )?(\d+)s$/.exec(text);
		if (match) {
			return (
				Number(match[1] ?? 0) * 3600 +
				Number(match[2] ?? 0) * 60 +
				Number(match[3])
			);
		}
	}
	throw new Error(`No elapsed time in row ${name}`);
}

function elapsedSeconds(name: string): number {
	for (const text of cellTexts(name)) {
		const match = /^(?:(\d+)h )?(\d+)m (\d{2})s$/.exec(text);
		if (match) {
			return (
				Number(match[1] ?? 0) * 3600 +
				Number(match[2]) * 60 +
				Number(match[3])
			);
		}
	}
	throw new Error(`No elapsed time in row ${name}`);
}

function emitJobUpdate(payload: JobFixture) {
	eventBus.emit("job:update", payload);
}

const header = (name: string) =>
	page.getByRole("columnheader", { name, exact: true });
const sortButton = (name: string) =>
	page.getByRole("button", { name, exact: true });
const checkbox = (name: string) =>
	page.getByRole("checkbox", { name, exact: true });
const button = (name: string) =>
	page.getByRole("button", { name, exact: true });

beforeEach(() => {
	navState.setUrl("http://localhost/system/jobs");
	vi.mocked(goto).mockClear();
	offsetPaginationProps.length = 0;
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	confirmMock.mockReset();
	confirmMock.mockResolvedValue(true);
	jobs = makeJobs();
	listResponder = () => json(pageOf(jobs));
	deleteResponder = (id) => json(jobs.find((j) => j.id === id) ?? {});
	putResponder = (body) =>
		json({ ...jobs.find((j) => j.id === body.id), status: "cancelled" });
	stubFetch();
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("JobTable listing (criterion 2)", () => {
	it("queries GET /job with page 1, PAGE_SIZE and the default id desc sort", async () => {
		await renderLoaded();

		expect(otherRequests).toEqual([]);
		const url = lastRequest();
		expect(url.searchParams.get("cursor")).toBe("1");
		expect(url.searchParams.get("limit")).toBe(String(PAGE_SIZE));
		expect(url.searchParams.get("order_by")).toBe("id");
		expect(url.searchParams.get("order")).toBe("desc");
		expect(url.searchParams.has("name")).toBe(false);
		expect(url.searchParams.has("status")).toBe(false);
	});

	it("renders the six column headers and one row per job", async () => {
		await renderLoaded();

		for (const name of [
			"Id",
			"Name",
			"Status",
			"Start Time",
			"Elapsed",
			"Progress",
		]) {
			await expect.element(header(name)).toBeVisible();
		}
		expect(document.querySelectorAll("tbody tr")).toHaveLength(jobs.length);
		for (const job of jobs) {
			expect(cellTexts(job.name)).toContain(String(job.id));
		}
	});

	it("shows the total job count and page links in the footer", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: 45, total_pages: 3, next_cursor: 2 }));
		await renderLoaded();

		await expect.element(page.getByText("45 jobs")).toBeVisible();
		await expect.element(button("Page 1")).toBeVisible();
		await expect.element(button("Page 2")).toBeVisible();
		await expect.element(button("Page 3")).toBeVisible();
	});

	it("clicking a page link requests that page and stores its offset in the URL (096 c2, c3)", async () => {
		listResponder = (url) => {
			const cursor = Number(url.searchParams.get("cursor") ?? "1");
			const items =
				cursor === 1
					? jobs
					: [{ ...jobs[2]!, id: 99, name: "Page two job" }];
			return json(
				pageOf(items, {
					total: 45,
					total_pages: 3,
					next_cursor: cursor < 3 ? cursor + 1 : null,
					previous_cursor: cursor > 1 ? cursor - 1 : null,
				}),
			);
		};
		await renderLoaded();

		await button("Page 2").click();

		await expect.element(page.getByText("Page two job")).toBeVisible();
		expect(lastRequest().searchParams.get("cursor")).toBe("2");
		expect(navState.url.searchParams.get("offset")).toBe(String(PAGE_SIZE));
		expect(navState.url.searchParams.has("page")).toBe(false);
	});

	it("shows loading skeletons while the list is pending", async () => {
		let resolveFetch: ((res: Response) => void) | undefined;
		listResponder = () =>
			new Promise<Response>((resolve) => {
				resolveFetch = resolve;
			});

		await renderTable();
		await vi.waitFor(() => {
			expect(
				document.querySelectorAll('[data-slot="skeleton"]').length,
			).toBeGreaterThan(0);
			expect(resolveFetch).toBeTypeOf("function");
		});

		resolveFetch!(json(pageOf(jobs)));
		await expect
			.element(page.getByText("Ingest alpha", { exact: true }))
			.toBeVisible();
		expect(
			document.querySelectorAll('[data-slot="skeleton"]'),
		).toHaveLength(0);
	});

	it("shows an empty state when no jobs match", async () => {
		listResponder = () => json(pageOf([]));
		await renderTable();

		await expect.element(page.getByText("No jobs found.")).toBeVisible();
	});

	it("shows a generic error alert without leaking the server message", async () => {
		listResponder = () =>
			json({ detail: "psql secret leak", code: 500 }, 500);
		await renderTable();

		await expect
			.element(page.getByRole("alert"))
			.toHaveTextContent("Failed to load jobs");
		await expect
			.element(page.getByText("psql secret leak"))
			.not.toBeInTheDocument();
	});

	it("Refresh jobs refetches the list", async () => {
		await renderLoaded();
		const before = listRequests.length;

		await page.getByRole("button", { name: "Refresh jobs" }).click();

		await vi.waitFor(() =>
			expect(listRequests.length).toBeGreaterThan(before),
		);
	});

	it("scrolls the body while the header and pagination stay fixed", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: 45, total_pages: 3, next_cursor: 2 }));
		await renderLoaded();

		// Layout is checked through structure and Tailwind classes: browser tests do not load Tailwind CSS,
		// so computed styles would only see inline styles.
		const scrollClasses = [
			"overflow-auto",
			"overflow-y-auto",
			"overflow-scroll",
			"overflow-y-scroll",
		];
		const tbody = document.querySelector("tbody")!;
		let scroller: HTMLElement | null = tbody.parentElement;
		while (scroller) {
			const classes = scroller.classList;
			if (scrollClasses.some((c) => classes.contains(c))) break;
			scroller = scroller.parentElement;
		}
		expect(scroller).not.toBeNull();

		const pagination = document.querySelector('[data-slot="pagination"]');
		expect(pagination).not.toBeNull();
		expect(scroller!.contains(pagination)).toBe(false);

		const thead = document.querySelector("thead")!;
		expect(thead.classList.contains("sticky")).toBe(true);
		expect(thead.classList.contains("top-0")).toBe(true);
	});
});

describe("JobTable shared offset pagination (096 c1, c3, c5)", () => {
	function manyPages(url: URL) {
		const cursor = Number(url.searchParams.get("cursor") ?? "1");
		return json(
			pageOf(
				cursor === 1
					? jobs
					: [
							{
								...jobs[2]!,
								id: 90 + cursor,
								name: `Page ${cursor} job`,
							},
						],
				{
					total: 2 * PAGE_SIZE + 5,
					total_pages: 3,
					next_cursor: cursor < 3 ? cursor + 1 : null,
					previous_cursor: cursor > 1 ? cursor - 1 : null,
				},
			),
		);
	}

	it("renders OffsetPagination with the job total, offset and PAGE_SIZE (c1)", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${PAGE_SIZE}`);
		listResponder = manyPages;
		await renderTable();
		await expect.element(page.getByText("Page 2 job")).toBeVisible();

		await vi.waitFor(() =>
			expect(offsetPaginationProps.length).toBeGreaterThan(0),
		);
		const props = offsetPaginationProps[offsetPaginationProps.length - 1]!;
		expect(props.total).toBe(2 * PAGE_SIZE + 5);
		expect(props.offset).toBe(PAGE_SIZE);
		expect(props.perPage).toBe(PAGE_SIZE);
		await expect
			.element(button("Page 2"))
			.toHaveAttribute("aria-current", "page");
	});

	it("shows the job count beside the page links in the fixed footer (c1)", async () => {
		listResponder = manyPages;
		await renderLoaded();

		const pagination = document.querySelector('[data-slot="pagination"]');
		expect(pagination).not.toBeNull();
		const count = Array.from(document.querySelectorAll("span")).find(
			(el) => el.textContent?.trim() === `${2 * PAGE_SIZE + 5} jobs`,
		);
		expect(count).toBeDefined();
		expect(count!.parentElement!.contains(pagination)).toBe(true);
		expect(count!.closest("table")).toBeNull();
		expect(
			document.querySelectorAll('[data-slot="pagination"]'),
		).toHaveLength(1);
	});

	it("a page link sets offset to (page - 1) * PAGE_SIZE and keeps sort, dir, name and status (c3)", async () => {
		navState.setUrl(
			"http://localhost/system/jobs?sort=name&dir=asc&name=alpha&status=running",
		);
		listResponder = manyPages;
		await renderLoaded();

		await button("Page 3").click();

		await expect.element(page.getByText("Page 3 job")).toBeVisible();
		const url = navState.url;
		expect(url.searchParams.get("offset")).toBe(String(2 * PAGE_SIZE));
		expect(url.searchParams.get("sort")).toBe("name");
		expect(url.searchParams.get("dir")).toBe("asc");
		expect(url.searchParams.get("name")).toBe("alpha");
		expect(url.searchParams.get("status")).toBe("running");
		expect(url.searchParams.has("page")).toBe(false);
		const request = lastRequest();
		expect(request.searchParams.get("cursor")).toBe("3");
		expect(request.searchParams.get("order_by")).toBe("name");
		expect(request.searchParams.get("order")).toBe("asc");
		expect(request.searchParams.get("name")).toBe("alpha");
		expect(request.searchParams.get("status")).toBe("running");
	});

	it("going back to page 1 sets offset 0 (c3)", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${PAGE_SIZE}`);
		listResponder = manyPages;
		await renderTable();
		await expect.element(page.getByText("Page 2 job")).toBeVisible();

		await button("Page 1").click();

		await expect
			.element(page.getByText("Ingest alpha", { exact: true }))
			.toBeVisible();
		expect(navState.url.searchParams.get("offset")).toBe("0");
		expect(lastRequest().searchParams.get("cursor")).toBe("1");
	});

	it("shows no page links but still the count when all jobs fit on one page (c5)", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: jobs.length, total_pages: 1 }));
		await renderLoaded();

		await expect
			.element(page.getByText(`${jobs.length} jobs`))
			.toBeVisible();
		expect(document.querySelector('[data-slot="pagination"]')).toBeNull();
		await expect.element(button("Page 1")).not.toBeInTheDocument();
	});

	it("shows no page links when exactly PAGE_SIZE jobs fit on one page (c5)", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: PAGE_SIZE, total_pages: 1 }));
		await renderLoaded();

		await expect.element(page.getByText(`${PAGE_SIZE} jobs`)).toBeVisible();
		expect(document.querySelector('[data-slot="pagination"]')).toBeNull();
	});

	it("shows page links once the jobs need a second page (c5)", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: PAGE_SIZE + 1, total_pages: 2 }));
		await renderLoaded();

		await expect
			.element(page.getByText(`${PAGE_SIZE + 1} jobs`))
			.toBeVisible();
		await expect.element(button("Page 2")).toBeVisible();
	});
});

describe("JobTable sorting, filtering and URL state (criterion 3)", () => {
	it("marks the default Id column as sorted descending", async () => {
		await renderLoaded();

		await expect
			.element(header("Id"))
			.toHaveAttribute("aria-sort", "descending");
		await expect
			.element(header("Name"))
			.not.toHaveAttribute("aria-sort", "ascending");
		await expect
			.element(header("Name"))
			.not.toHaveAttribute("aria-sort", "descending");
	});

	it("restores offset, sort and filters from the URL (096 c2)", async () => {
		navState.setUrl(
			`http://localhost/system/jobs?offset=${PAGE_SIZE}&sort=name&dir=asc&name=alpha&status=running`,
		);
		listResponder = () =>
			json(
				pageOf(jobs, { total: 45, total_pages: 3, previous_cursor: 1 }),
			);
		await renderLoaded();

		const url = lastRequest();
		expect(url.searchParams.get("cursor")).toBe("2");
		expect(url.searchParams.get("order_by")).toBe("name");
		expect(url.searchParams.get("order")).toBe("asc");
		expect(url.searchParams.get("name")).toBe("alpha");
		expect(url.searchParams.get("status")).toBe("running");
		await expect
			.element(header("Name"))
			.toHaveAttribute("aria-sort", "ascending");
	});

	it("clicking Name sorts ascending, removes offset and updates the URL (096 c3)", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${PAGE_SIZE}`);
		listResponder = (url) => {
			const cursor = Number(url.searchParams.get("cursor") ?? "1");
			return json(
				pageOf(jobs, {
					total: 45,
					total_pages: 3,
					previous_cursor: cursor > 1 ? cursor - 1 : null,
					next_cursor: cursor < 3 ? cursor + 1 : null,
				}),
			);
		};
		await renderLoaded();

		await sortButton("Name").click();

		await vi.waitFor(() => {
			const url = lastRequest();
			expect(url.searchParams.get("order_by")).toBe("name");
			expect(url.searchParams.get("order")).toBe("asc");
			expect(url.searchParams.get("cursor")).toBe("1");
		});
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
		expect(navState.url.searchParams.has("offset")).toBe(false);
		await expect
			.element(header("Name"))
			.toHaveAttribute("aria-sort", "ascending");
		await expect
			.element(header("Id"))
			.not.toHaveAttribute("aria-sort", "descending");
	});

	it("clicking the active header toggles the direction", async () => {
		await renderLoaded();

		await sortButton("Name").click();
		await vi.waitFor(() =>
			expect(lastRequest().searchParams.get("order")).toBe("asc"),
		);

		await sortButton("Name").click();
		await vi.waitFor(() => {
			expect(lastRequest().searchParams.get("order_by")).toBe("name");
			expect(lastRequest().searchParams.get("order")).toBe("desc");
		});
		expect(navState.url.searchParams.get("dir")).toBe("desc");
		await expect
			.element(header("Name"))
			.toHaveAttribute("aria-sort", "descending");
	});

	it("clicking the default Id header toggles it to ascending", async () => {
		await renderLoaded();

		await sortButton("Id").click();

		await vi.waitFor(() => {
			expect(lastRequest().searchParams.get("order_by")).toBe("id");
			expect(lastRequest().searchParams.get("order")).toBe("asc");
		});
		await expect
			.element(header("Id"))
			.toHaveAttribute("aria-sort", "ascending");
	});

	it.each([
		["Status", "status"],
		["Start Time", "started_at"],
		["Elapsed", "elapsed"],
		["Progress", "progress"],
	])("clicking %s sorts by %s descending", async (label, key) => {
		await renderLoaded();

		await sortButton(label).click();

		await vi.waitFor(() => {
			expect(lastRequest().searchParams.get("order_by")).toBe(key);
			expect(lastRequest().searchParams.get("order")).toBe("desc");
			expect(lastRequest().searchParams.get("cursor")).toBe("1");
		});
		expect(navState.url.searchParams.get("sort")).toBe(key);
		await expect
			.element(header(label))
			.toHaveAttribute("aria-sort", "descending");
	});

	it("applying filters queries name and status server-side, removes offset and updates the URL (096 c3)", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${2 * PAGE_SIZE}`);
		listResponder = (url) => {
			const cursor = Number(url.searchParams.get("cursor") ?? "1");
			return json(
				pageOf(jobs, {
					total: 45,
					total_pages: 3,
					previous_cursor: cursor > 1 ? cursor - 1 : null,
					next_cursor: cursor < 3 ? cursor + 1 : null,
				}),
			);
		};
		await renderLoaded();

		await page.getByRole("button", { name: /Filter/ }).click();
		const dialog = page.getByRole("dialog");
		await expect.element(dialog).toBeVisible();
		await dialog.getByLabelText("Job Name").fill("alpha");
		await dialog.getByLabelText("Status").selectOptions("running");
		await dialog.getByRole("button", { name: "Ok" }).click();

		await vi.waitFor(() => {
			const url = lastRequest();
			expect(url.searchParams.get("name")).toBe("alpha");
			expect(url.searchParams.get("status")).toBe("running");
			expect(url.searchParams.get("cursor")).toBe("1");
		});
		expect(navState.url.searchParams.get("name")).toBe("alpha");
		expect(navState.url.searchParams.get("status")).toBe("running");
		expect(navState.url.searchParams.has("offset")).toBe(false);
	});

	it("clearing filters drops name and status from the request", async () => {
		navState.setUrl(
			"http://localhost/system/jobs?name=alpha&status=running",
		);
		await renderLoaded();
		expect(lastRequest().searchParams.get("name")).toBe("alpha");

		await page.getByRole("button", { name: /Filter/ }).click();
		await page
			.getByRole("dialog")
			.getByRole("button", { name: "Clear" })
			.click();

		await vi.waitFor(() => {
			const url = lastRequest();
			expect(url.searchParams.has("name")).toBe(false);
			expect(url.searchParams.has("status")).toBe(false);
		});
	});
});

describe("JobTable cells (criterion 4)", () => {
	it("renders a status badge with the colour classes for each status", async () => {
		await renderLoaded();

		for (const job of jobs) {
			const badge = rowFor(job.name).querySelector("[data-status]");
			expect(badge).not.toBeNull();
			expect(badge!.getAttribute("data-status")).toBe(job.status);
			for (const cls of JOB_STATUS_COLORS[job.status]
				.split(/\s+/)
				.filter(Boolean)) {
				expect(badge!.classList.contains(cls)).toBe(true);
			}
		}
	});

	it("shows Start Time in the user's local time zone and a dash when not started", async () => {
		await renderLoaded();

		const local = new Intl.DateTimeFormat(undefined, {
			dateStyle: "medium",
			timeStyle: "medium",
		});
		expect(rowFor("Report gamma").textContent).toContain(
			local.format(new Date("2026-12-01T10:00:00Z")),
		);
		expect(rowFor("Ingest beta").textContent).toContain("—");
	});

	it("shows elapsed time to completion for finished jobs", async () => {
		await renderLoaded();

		expect(cellTexts("Report gamma")).toContain("2m 05s");
		expect(cellTexts("Export delta")).toContain("45s");
	});

	it(
		"ticks the elapsed time every second for running jobs",
		{ timeout: 10_000 },
		async () => {
			await renderLoaded();

			const first = elapsedSeconds("Ingest alpha");
			expect(first).toBeGreaterThanOrEqual(65);
			expect(first).toBeLessThan(75);

			await vi.waitFor(
				() =>
					expect(
						elapsedSeconds("Ingest alpha"),
					).toBeGreaterThanOrEqual(first + 2),
				{ timeout: 4_000, interval: 100 },
			);
			expect(rowFor("Report gamma").textContent).toContain("2m 05s");
		},
	);

	it("shows a progress bar, completed/total and the failed count", async () => {
		await renderLoaded();

		const alpha = rowFor("Ingest alpha");
		expect(alpha.textContent).toContain("4/10");
		expect(alpha.textContent).toContain("(1 failed)");
		const bar = alpha.querySelector('[role="progressbar"]');
		expect(bar).not.toBeNull();
		const now = Number(bar!.getAttribute("aria-valuenow"));
		const max = Number(bar!.getAttribute("aria-valuemax") ?? "100");
		expect(now / max).toBeCloseTo(0.5);

		const gamma = rowFor("Report gamma");
		expect(gamma.textContent).toContain("8/8");
		expect(gamma.textContent).not.toContain("failed");
		expect(gamma.querySelector('[role="progressbar"]')).not.toBeNull();

		expect(rowFor("Export delta").textContent).toContain("(3 failed)");
	});
});

describe("JobTable cancel (criterion 5)", () => {
	it("offers cancel only for waiting and running jobs", async () => {
		await renderLoaded();

		await expect.element(button("Cancel Ingest alpha")).toBeVisible();
		await expect.element(button("Cancel Ingest beta")).toBeVisible();
		await expect
			.element(button("Cancel Report gamma"))
			.not.toBeInTheDocument();
		await expect
			.element(button("Cancel Export delta"))
			.not.toBeInTheDocument();
	});

	it("confirms, then sends PUT /job with status cancelled", async () => {
		await renderLoaded();

		await button("Cancel Ingest alpha").click();

		await vi.waitFor(() => expect(putBodies).toHaveLength(1));
		expect(confirmMock).toHaveBeenCalledTimes(1);
		expect(putBodies[0]).toMatchObject({ id: 4, status: "cancelled" });
	});

	it("sends nothing when the confirmation is declined", async () => {
		confirmMock.mockResolvedValue(false);
		await renderLoaded();

		await button("Cancel Ingest beta").click();

		await vi.waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
		await sleep(200);
		expect(putBodies).toEqual([]);
	});
});

describe("JobTable bulk selection (criterion 5)", () => {
	async function enterSelection() {
		await button("Bulk Delete").click();
		await expect.element(checkbox("Select All")).toBeVisible();
	}

	it("Bulk Delete enters selection mode with per-row checkboxes and disabled actions", async () => {
		await renderLoaded();
		await expect.element(checkbox("Select All")).not.toBeInTheDocument();

		await enterSelection();

		for (const job of jobs) {
			await expect
				.element(checkbox(`Select ${job.name}`))
				.not.toBeChecked();
		}
		await expect.element(button("Delete selected jobs")).toBeDisabled();
		await expect.element(button("Cancel selected jobs")).toBeDisabled();
		await expect.element(button("Exit selection")).toBeVisible();
	});

	it("Exit selection leaves selection mode", async () => {
		await renderLoaded();
		await enterSelection();

		await button("Exit selection").click();

		await expect.element(checkbox("Select All")).not.toBeInTheDocument();
		await expect
			.element(checkbox("Select Ingest alpha"))
			.not.toBeInTheDocument();
	});

	it("Select All selects every row on the current page", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: 45, total_pages: 3, next_cursor: 2 }));
		await renderLoaded();
		await enterSelection();

		await checkbox("Select All").click();

		for (const job of jobs) {
			await expect.element(checkbox(`Select ${job.name}`)).toBeChecked();
		}
		await expect.element(button("Delete selected jobs")).toBeEnabled();
	});

	it("deletes the selected jobs after confirmation, toasts the count, exits selection and refetches", async () => {
		listResponder = () =>
			json(pageOf(jobs, { total: 45, total_pages: 3, next_cursor: 2 }));
		await renderLoaded();
		await enterSelection();
		await checkbox("Select All").click();
		const before = listRequests.length;

		await button("Delete selected jobs").click();

		await vi.waitFor(() => expect(deleteIds).toHaveLength(jobs.length));
		expect(confirmMock).toHaveBeenCalledTimes(1);
		expect([...deleteIds].sort()).toEqual([1, 2, 3, 4]);
		await vi.waitFor(() =>
			expect(toastMock.success).toHaveBeenCalledTimes(1),
		);
		expect(String(toastMock.success.mock.calls[0]?.[0])).toMatch(/\b4\b/);
		expect(toastMock.error).not.toHaveBeenCalled();
		await expect.element(checkbox("Select All")).not.toBeInTheDocument();
		await vi.waitFor(() =>
			expect(listRequests.length).toBeGreaterThan(before),
		);
	});

	it("deletes only the rows that were selected", async () => {
		await renderLoaded();
		await enterSelection();
		await checkbox("Select Report gamma").click();
		await checkbox("Select Export delta").click();

		await button("Delete selected jobs").click();

		await vi.waitFor(() => expect(deleteIds).toHaveLength(2));
		expect([...deleteIds].sort()).toEqual([1, 2]);
	});

	it("reports partial failures with an error toast", async () => {
		deleteResponder = (id) =>
			id === 3
				? json({ detail: "Job is running", code: 409 }, 409)
				: json(jobs.find((j) => j.id === id) ?? {});
		await renderLoaded();
		await enterSelection();
		await checkbox("Select All").click();

		await button("Delete selected jobs").click();

		await vi.waitFor(() => {
			expect(toastMock.success).toHaveBeenCalledTimes(1);
			expect(toastMock.error).toHaveBeenCalledTimes(1);
		});
		expect(String(toastMock.success.mock.calls[0]?.[0])).toMatch(/\b3\b/);
		expect(String(toastMock.error.mock.calls[0]?.[0])).toMatch(/\b1\b/);
		expect(String(toastMock.error.mock.calls[0]?.[0])).not.toContain(
			"Job is running",
		);
	});

	it("sends no DELETE when the confirmation is declined", async () => {
		confirmMock.mockResolvedValue(false);
		await renderLoaded();
		await enterSelection();
		await checkbox("Select Report gamma").click();

		await button("Delete selected jobs").click();

		await vi.waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
		await sleep(200);
		expect(deleteIds).toEqual([]);
		expect(toastMock.success).not.toHaveBeenCalled();
	});

	it("enables Cancel selected only when a selected job is waiting or running", async () => {
		await renderLoaded();
		await enterSelection();

		await checkbox("Select Report gamma").click();
		await expect.element(button("Delete selected jobs")).toBeEnabled();
		await expect.element(button("Cancel selected jobs")).toBeDisabled();

		await checkbox("Select Ingest alpha").click();
		await expect.element(button("Cancel selected jobs")).toBeEnabled();
	});

	it("Cancel selected confirms and cancels only the active selected jobs", async () => {
		await renderLoaded();
		await enterSelection();
		await checkbox("Select Report gamma").click();
		await checkbox("Select Ingest alpha").click();

		await button("Cancel selected jobs").click();

		await vi.waitFor(() => expect(putBodies).toHaveLength(1));
		expect(confirmMock).toHaveBeenCalledTimes(1);
		expect(putBodies[0]).toMatchObject({ id: 4, status: "cancelled" });
		await sleep(200);
		expect(putBodies).toHaveLength(1);
	});
});

describe("JobTable live updates (criterion 6)", () => {
	it(
		"patches the matching row in place without refetching",
		{ timeout: 10_000 },
		async () => {
			await renderLoaded();
			const before = listRequests.length;

			emitJobUpdate({ ...jobs[0]!, completed: 8 });

			await vi.waitFor(() =>
				expect(rowFor("Ingest alpha").textContent).toContain("8/10"),
			);
			await sleep(1_500);
			expect(listRequests.length).toBe(before);
		},
	);

	it("patches a status change in place", { timeout: 10_000 }, async () => {
		await renderLoaded();
		const before = listRequests.length;

		emitJobUpdate({
			...jobs[0]!,
			status: "completed",
			completed: 9,
			completed_at: new Date().toISOString(),
		});

		await vi.waitFor(() =>
			expect(
				rowFor("Ingest alpha")
					.querySelector("[data-status]")
					?.getAttribute("data-status"),
			).toBe("completed"),
		);
		await expect
			.element(button("Cancel Ingest alpha"))
			.not.toBeInTheDocument();
		await sleep(1_500);
		expect(listRequests.length).toBe(before);
	});

	it("refetches once for a new job", { timeout: 10_000 }, async () => {
		await renderLoaded();
		const before = listRequests.length;

		emitJobUpdate({ ...jobs[1]!, id: 99, name: "Brand new" });

		await vi.waitFor(() => expect(listRequests.length).toBe(before + 1), {
			timeout: 2_500,
		});
		await sleep(1_200);
		expect(listRequests.length).toBe(before + 1);
	});

	it("refetches for a deleted job", { timeout: 10_000 }, async () => {
		await renderLoaded();
		const before = listRequests.length;

		emitJobUpdate({ ...jobs[2]!, deleting: true });

		await vi.waitFor(() => expect(listRequests.length).toBe(before + 1), {
			timeout: 2_500,
		});
	});

	it(
		"refetches when a job no longer matches the status filter",
		{ timeout: 10_000 },
		async () => {
			navState.setUrl("http://localhost/system/jobs?status=running");
			listResponder = () => json(pageOf([jobs[0]!]));
			await renderLoaded();
			const before = listRequests.length;

			emitJobUpdate({
				...jobs[0]!,
				status: "completed",
				completed_at: new Date().toISOString(),
			});

			await vi.waitFor(
				() => expect(listRequests.length).toBe(before + 1),
				{
					timeout: 2_500,
				},
			);
		},
	);

	it(
		"a burst of new-job events within one second triggers exactly one refetch",
		{ timeout: 10_000 },
		async () => {
			await renderLoaded();
			const before = listRequests.length;

			for (let i = 0; i < 5; i++) {
				emitJobUpdate({ ...jobs[1]!, id: 100 + i, name: `Burst ${i}` });
				await sleep(100);
			}

			await vi.waitFor(
				() => expect(listRequests.length).toBe(before + 1),
				{
					timeout: 2_500,
				},
			);
			await sleep(1_500);
			expect(listRequests.length).toBe(before + 1);
		},
	);
});

describe("JobTable URL offset clamping (096 c4)", () => {
	function twoPages(url: URL) {
		const cursor = Number(url.searchParams.get("cursor") ?? "1");
		const items =
			cursor === 1
				? jobs
				: cursor === 2
					? [{ ...jobs[2]!, id: 99, name: "Page two job" }]
					: [];
		return json(
			pageOf(items, {
				total: 2 * PAGE_SIZE,
				total_pages: 2,
				previous_cursor: cursor > 1 ? cursor - 1 : null,
			}),
		);
	}

	it("replaces an offset past the last job with the last page's offset", async () => {
		navState.setUrl(
			`http://localhost/system/jobs?offset=${4 * PAGE_SIZE}&sort=name&dir=asc`,
		);
		listResponder = twoPages;
		await renderTable();

		await vi.waitFor(() =>
			expect(lastRequest().searchParams.get("cursor")).toBe("2"),
		);
		expect(listRequests[0]!.searchParams.get("cursor")).toBe("5");
		await expect.element(page.getByText("Page two job")).toBeVisible();
		expect(navState.url.searchParams.get("offset")).toBe(String(PAGE_SIZE));
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
		expect(replacedWithOffset(String(PAGE_SIZE))).toBe(true);
	});

	it("replaces an offset exactly at the job total with the last page's offset", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${2 * PAGE_SIZE}`);
		listResponder = twoPages;
		await renderTable();

		await expect.element(page.getByText("Page two job")).toBeVisible();
		expect(listRequests[0]!.searchParams.get("cursor")).toBe("3");
		expect(navState.url.searchParams.get("offset")).toBe(String(PAGE_SIZE));
		expect(replacedWithOffset(String(PAGE_SIZE))).toBe(true);
	});

	it("clamps an absurdly large offset with a valid capped request instead of an error", async () => {
		navState.setUrl(
			`http://localhost/system/jobs?offset=${MAX_JOB_PAGE * PAGE_SIZE * 10}`,
		);
		listResponder = twoPages;
		await renderTable();

		await expect.element(page.getByText("Page two job")).toBeVisible();
		expect(document.body.textContent).not.toContain("Failed to load jobs");
		expect(listRequests[0]!.searchParams.get("cursor")).toBe(
			String(MAX_JOB_PAGE),
		);
		expect(navState.url.searchParams.get("offset")).toBe(String(PAGE_SIZE));
		expect(replacedWithOffset(String(PAGE_SIZE))).toBe(true);
	});

	it("an offset past the end of an empty list moves to the first page", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${2 * PAGE_SIZE}`);
		listResponder = () => json(pageOf([], { total: 0, total_pages: 0 }));
		await renderTable();

		await vi.waitFor(() =>
			expect(lastRequest().searchParams.get("cursor")).toBe("1"),
		);
		await expect.element(page.getByText("No jobs found.")).toBeVisible();
		await vi.waitFor(() =>
			expect(navState.url.searchParams.get("offset") ?? "0").toBe("0"),
		);
		expect(replacedWithOffset(null) || replacedWithOffset("0")).toBe(true);
	});

	it("keeps an offset that is within range", async () => {
		navState.setUrl(`http://localhost/system/jobs?offset=${PAGE_SIZE}`);
		listResponder = twoPages;
		await renderTable();

		await expect.element(page.getByText("Page two job")).toBeVisible();
		await sleep(200);
		expect(cursors()).not.toContain("1");
		expect(navState.url.searchParams.get("offset")).toBe(String(PAGE_SIZE));
		expect(vi.mocked(goto)).not.toHaveBeenCalled();
	});

	it("keeps the last job's offset, one below the total", async () => {
		navState.setUrl(
			`http://localhost/system/jobs?offset=${2 * PAGE_SIZE - 1}`,
		);
		listResponder = twoPages;
		await renderTable();

		await expect.element(page.getByText("Page two job")).toBeVisible();
		await sleep(200);
		expect(cursors()).toEqual(cursors().map(() => "2"));
		expect(navState.url.searchParams.get("offset")).toBe(
			String(2 * PAGE_SIZE - 1),
		);
	});

	/** True when every `goto` call replaced the current history entry. */
	const onlyReplaced = () =>
		vi
			.mocked(goto)
			.mock.calls.every(
				([, options]) =>
					(options as { replace?: boolean } | undefined)?.replace ===
					true,
			);

	it("waits for the server before clamping an offset after navigating away from a small list", async () => {
		navState.setUrl("http://localhost/system/jobs?status=failed");
		let resolveUnfiltered: (response: Response) => void = () => {};
		const unfiltered = new Promise<Response>((resolve) => {
			resolveUnfiltered = resolve;
		});
		listResponder = (url) =>
			url.searchParams.has("status")
				? json(pageOf(jobs, { total: jobs.length, total_pages: 1 }))
				: unfiltered;
		await renderLoaded();
		await expect
			.element(page.getByText(`${jobs.length} jobs`))
			.toBeVisible();
		vi.mocked(goto).mockClear();

		// Back/forward or a link to an unfiltered page 3; its response is still pending.
		navState.setUrl(`http://localhost/system/jobs?offset=${2 * PAGE_SIZE}`);
		await vi.waitFor(() => {
			expect(lastRequest().searchParams.get("cursor")).toBe("3");
			expect(lastRequest().searchParams.has("status")).toBe(false);
		});
		await sleep(300);

		// The previous (filtered, 4-job) page is shown as placeholder data meanwhile.
		await expect
			.element(page.getByText("Ingest alpha", { exact: true }))
			.toBeVisible();
		expect(vi.mocked(goto)).not.toHaveBeenCalled();
		expect(replacedWithOffset("0")).toBe(false);
		expect(navState.url.searchParams.get("offset")).toBe(
			String(2 * PAGE_SIZE),
		);

		resolveUnfiltered(
			json(
				pageOf([{ ...jobs[2]!, id: 77, name: "Page three job" }], {
					total: 3 * PAGE_SIZE,
					total_pages: 3,
					previous_cursor: 2,
				}),
			),
		);

		await expect.element(page.getByText("Page three job")).toBeVisible();
		await sleep(300);
		expect(navState.url.searchParams.get("offset")).toBe(
			String(2 * PAGE_SIZE),
		);
		expect(vi.mocked(goto)).not.toHaveBeenCalled();
		const unfilteredCursors = listRequests
			.filter((url) => !url.searchParams.has("status"))
			.map((url) => url.searchParams.get("cursor"));
		expect(unfilteredCursors).toEqual(unfilteredCursors.map(() => "3"));
	});

	it("moves to offset 0 when a refetch shrinks the list to a single page", async () => {
		navState.setUrl(
			`http://localhost/system/jobs?offset=${PAGE_SIZE}&sort=name&dir=asc`,
		);
		listResponder = twoPages;
		await renderTable();
		await expect.element(page.getByText("Page two job")).toBeVisible();
		await expect.element(button("Page 2")).toBeVisible();
		vi.mocked(goto).mockClear();

		// Jobs deleted elsewhere: only the four fixtures are left.
		listResponder = (url) =>
			json(
				pageOf(url.searchParams.get("cursor") === "1" ? jobs : [], {
					total: jobs.length,
					total_pages: 1,
				}),
			);
		await button("Refresh jobs").click();

		await vi.waitFor(() =>
			expect(navState.url.searchParams.get("offset")).toBe("0"),
		);
		await expect
			.element(page.getByText("Ingest alpha", { exact: true }))
			.toBeVisible();
		expect(replacedWithOffset("0")).toBe(true);
		expect(onlyReplaced()).toBe(true);
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
		expect(lastRequest().searchParams.get("cursor")).toBe("1");
		await expect
			.element(page.getByText(`${jobs.length} jobs`))
			.toBeVisible();
		expect(document.querySelector('[data-slot="pagination"]')).toBeNull();
		await expect.element(button("Page 1")).not.toBeInTheDocument();
	});

	it("removes the offset when a refetch empties the list", async () => {
		navState.setUrl(
			`http://localhost/system/jobs?offset=${PAGE_SIZE}&sort=name&dir=asc&name=Ingest`,
		);
		listResponder = twoPages;
		await renderTable();
		await expect.element(page.getByText("Page two job")).toBeVisible();
		vi.mocked(goto).mockClear();

		listResponder = () => json(pageOf([], { total: 0, total_pages: 0 }));
		await button("Refresh jobs").click();

		await vi.waitFor(() =>
			expect(navState.url.searchParams.has("offset")).toBe(false),
		);
		await expect.element(page.getByText("No jobs found.")).toBeVisible();
		expect(replacedWithOffset(null)).toBe(true);
		expect(onlyReplaced()).toBe(true);
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
		expect(navState.url.searchParams.get("name")).toBe("Ingest");
		await vi.waitFor(() =>
			expect(lastRequest().searchParams.get("cursor")).toBe("1"),
		);
		expect(lastRequest().searchParams.get("name")).toBe("Ingest");
	});
});

// Review fixes for story 095 (approved in the Refactor phase). Each block names the review item it covers.

describe("JobTable URL validation (criterion 3, review C3B)", () => {
	const allRequests = (key: string) =>
		listRequests.map((url) => url.searchParams.get(key));

	// The generated client rejects out-of-range query params before fetching, so an invalid
	// value surfaces as the error state instead of rows; report that explicitly.
	async function renderExpectingRows() {
		await renderTable();
		await vi.waitFor(
			() => {
				expect(document.body.textContent).not.toContain(
					"Failed to load jobs",
				);
				rowFor("Ingest alpha");
			},
			{ timeout: 3_000 },
		);
		expect(listRequests.length).toBeGreaterThan(0);
	}

	it("shows the first page when offset is missing (096 c4)", async () => {
		await renderExpectingRows();
		await sleep(200);

		expect(allRequests("cursor")).toEqual(listRequests.map(() => "1"));
	});

	it.each(["-3", "-20", "abc", "2abc", "1.5", "", "1e999"])(
		"treats ?offset=%s as the first page and never requests another (096 c4)",
		async (value) => {
			navState.setUrl(
				`http://localhost/system/jobs?offset=${encodeURIComponent(value)}`,
			);
			await renderExpectingRows();
			await sleep(200);

			expect(allRequests("cursor")).toEqual(listRequests.map(() => "1"));
		},
	);

	it("ignores a legacy ?page= param (096 c2)", async () => {
		navState.setUrl("http://localhost/system/jobs?page=3");
		listResponder = () =>
			json(pageOf(jobs, { total: 3 * PAGE_SIZE, total_pages: 3 }));
		await renderExpectingRows();
		await sleep(200);

		expect(allRequests("cursor")).toEqual(listRequests.map(() => "1"));
	});

	it.each([
		[0, "1"],
		[PAGE_SIZE - 1, "1"],
		[PAGE_SIZE, "2"],
		[PAGE_SIZE + 3, "2"],
		[2 * PAGE_SIZE, "3"],
	])(
		"requests cursor floor(offset / PAGE_SIZE) + 1 for ?offset=%i (096 c2)",
		async (offset, cursor) => {
			navState.setUrl(`http://localhost/system/jobs?offset=${offset}`);
			listResponder = (url) =>
				json(
					pageOf(jobs, {
						total: 5 * PAGE_SIZE,
						total_pages: 5,
						previous_cursor:
							Number(url.searchParams.get("cursor")) - 1 || null,
					}),
				);
			await renderExpectingRows();

			expect(listRequests[0]!.searchParams.get("cursor")).toBe(cursor);
		},
	);

	it("falls back to the id sort for an unknown sort key", async () => {
		navState.setUrl("http://localhost/system/jobs?sort=password");
		await renderExpectingRows();

		expect(allRequests("order_by")).toEqual(listRequests.map(() => "id"));
	});

	it("falls back to descending for an unknown direction", async () => {
		navState.setUrl("http://localhost/system/jobs?dir=sideways");
		await renderExpectingRows();

		expect(allRequests("order")).toEqual(listRequests.map(() => "desc"));
	});

	it("drops an unknown status filter", async () => {
		navState.setUrl("http://localhost/system/jobs?status=exploded");
		await renderExpectingRows();

		expect(allRequests("status")).toEqual(listRequests.map(() => null));
	});

	it("ignores a name filter longer than 200 characters", async () => {
		navState.setUrl(`http://localhost/system/jobs?name=${"a".repeat(201)}`);
		await renderExpectingRows();
		await sleep(200);

		expect(allRequests("name")).toEqual(listRequests.map(() => null));
	});

	it("keeps a name filter of exactly 200 characters", async () => {
		const name = "a".repeat(200);
		navState.setUrl(`http://localhost/system/jobs?name=${name}`);
		await renderExpectingRows();

		expect(lastRequest().searchParams.get("name")).toBe(name);
	});
});

describe("JobTable elapsed time for newly running jobs (criterion 4, review C4)", () => {
	it(
		"shows the real elapsed time as soon as a job starts running",
		{ timeout: 10_000 },
		async () => {
			const finished = [jobs[2]!, jobs[3]!];
			listResponder = () => json(pageOf(finished));
			await renderTable();
			await expect
				.element(page.getByText("Report gamma", { exact: true }))
				.toBeVisible();
			// Let the clock move on from mount time before any job is running.
			await sleep(1_500);

			emitJobUpdate({
				...finished[0]!,
				status: "running",
				started_at: new Date(Date.now() - 10_000).toISOString(),
				completed_at: null,
			});

			// Checked well before the first one-second tick could refresh the clock.
			await vi.waitFor(
				() => {
					expect(
						rowFor("Report gamma")
							.querySelector("[data-status]")
							?.getAttribute("data-status"),
					).toBe("running");
					expect(
						anyElapsedSeconds("Report gamma"),
					).toBeGreaterThanOrEqual(10);
				},
				{ timeout: 400, interval: 20 },
			);
			expect(anyElapsedSeconds("Report gamma")).toBeLessThan(15);
		},
	);

	it(
		"shows the real elapsed time on a newly visited page with running jobs",
		{ timeout: 10_000 },
		async () => {
			const finished = [jobs[2]!, jobs[3]!];
			listResponder = (url) => {
				const cursor = Number(url.searchParams.get("cursor") ?? "1");
				const items =
					cursor === 1
						? finished
						: [
								{
									...jobs[0]!,
									id: 50,
									name: "Page two running",
									started_at: new Date(
										Date.now() - 10_000,
									).toISOString(),
								},
							];
				return json(
					pageOf(items, {
						total: PAGE_SIZE + 1,
						total_pages: 2,
						previous_cursor: cursor > 1 ? cursor - 1 : null,
					}),
				);
			};
			await renderTable();
			await expect
				.element(page.getByText("Report gamma", { exact: true }))
				.toBeVisible();
			await sleep(1_500);

			await button("Page 2").click();

			await vi.waitFor(() => rowFor("Page two running"), {
				timeout: 2_000,
				interval: 20,
			});
			await vi.waitFor(
				() =>
					expect(
						anyElapsedSeconds("Page two running"),
					).toBeGreaterThanOrEqual(10),
				{ timeout: 400, interval: 20 },
			);
		},
	);
});

describe("JobTable bulk actions follow-up (criterion 5, reviews C1, C2, D1)", () => {
	async function enterSelection() {
		await button("Bulk Delete").click();
		await expect.element(checkbox("Select All")).toBeVisible();
	}

	it("Cancel selected toasts the count, refetches the list and leaves selection mode (C1)", async () => {
		await renderLoaded();
		await enterSelection();
		await checkbox("Select Ingest alpha").click();
		await checkbox("Select Ingest beta").click();
		const before = listRequests.length;

		await button("Cancel selected jobs").click();

		await vi.waitFor(() => expect(putBodies).toHaveLength(2));
		await vi.waitFor(() =>
			expect(toastMock.success).toHaveBeenCalledTimes(1),
		);
		expect(String(toastMock.success.mock.calls[0]?.[0])).toMatch(
			/^Cancelled 2 jobs$/,
		);
		await vi.waitFor(
			() => expect(listRequests.length).toBeGreaterThan(before),
			{ timeout: 900 },
		);
		await expect.element(checkbox("Select All")).not.toBeInTheDocument();
		await expect.element(button("Exit selection")).not.toBeInTheDocument();
		await expect
			.element(checkbox("Select Ingest alpha"))
			.not.toBeInTheDocument();
	});

	it("single-row cancel stays out of selection mode and patches the row in place (C1)", async () => {
		await renderLoaded();
		const before = listRequests.length;

		await button("Cancel Ingest beta").click();

		await vi.waitFor(() =>
			expect(
				rowFor("Ingest beta")
					.querySelector("[data-status]")
					?.getAttribute("data-status"),
			).toBe("cancelled"),
		);
		expect(String(toastMock.success.mock.calls[0]?.[0])).toMatch(
			/^Cancelled 1 job$/,
		);
		await expect.element(checkbox("Select All")).not.toBeInTheDocument();
		await sleep(200);
		expect(listRequests.length).toBe(before);
	});

	it("reports a failed delete as 'Failed to delete 1 job' (C2)", async () => {
		deleteResponder = (id) =>
			id === 3
				? json({ detail: "Job is running", code: 409 }, 409)
				: json(jobs.find((j) => j.id === id) ?? {});
		await renderLoaded();
		await enterSelection();
		await checkbox("Select All").click();

		await button("Delete selected jobs").click();

		await vi.waitFor(() => {
			expect(toastMock.success).toHaveBeenCalledTimes(1);
			expect(toastMock.error).toHaveBeenCalledTimes(1);
		});
		expect(String(toastMock.success.mock.calls[0]?.[0])).toMatch(
			/^Deleted 3 jobs$/,
		);
		expect(String(toastMock.error.mock.calls[0]?.[0])).toMatch(
			/^Failed to delete 1 job$/,
		);
	});

	it("reports several failed deletes in the plural without a success toast (C2)", async () => {
		deleteResponder = () =>
			json({ detail: "Database exploded", code: 500 }, 500);
		await renderLoaded();
		await enterSelection();
		await checkbox("Select Report gamma").click();
		await checkbox("Select Export delta").click();

		await button("Delete selected jobs").click();

		await vi.waitFor(() =>
			expect(toastMock.error).toHaveBeenCalledTimes(1),
		);
		expect(String(toastMock.error.mock.calls[0]?.[0])).toMatch(
			/^Failed to delete 2 jobs$/,
		);
		expect(toastMock.success).not.toHaveBeenCalled();
	});

	it("reports a failed bulk cancel as 'Failed to cancel 1 job' (C2)", async () => {
		putResponder = (body) =>
			body.id === 3
				? json({ detail: "Job already finished", code: 409 }, 409)
				: json({
						...jobs.find((j) => j.id === body.id),
						status: "cancelled",
					});
		await renderLoaded();
		await enterSelection();
		await checkbox("Select Ingest alpha").click();
		await checkbox("Select Ingest beta").click();

		await button("Cancel selected jobs").click();

		await vi.waitFor(() => {
			expect(toastMock.success).toHaveBeenCalledTimes(1);
			expect(toastMock.error).toHaveBeenCalledTimes(1);
		});
		expect(String(toastMock.success.mock.calls[0]?.[0])).toMatch(
			/^Cancelled 1 job$/,
		);
		const error = String(toastMock.error.mock.calls[0]?.[0]);
		expect(error).toMatch(/^Failed to cancel 1 job$/);
		expect(error).not.toContain("Job already finished");
	});

	it("reports a failed single-row cancel as 'Failed to cancel 1 job' (C2)", async () => {
		putResponder = () =>
			json({ detail: "Job already finished", code: 409 }, 409);
		await renderLoaded();

		await button("Cancel Ingest alpha").click();

		await vi.waitFor(() =>
			expect(toastMock.error).toHaveBeenCalledTimes(1),
		);
		expect(String(toastMock.error.mock.calls[0]?.[0])).toMatch(
			/^Failed to cancel 1 job$/,
		);
		expect(toastMock.success).not.toHaveBeenCalled();
	});

	describe("selection across pages (D1)", () => {
		const pageTwo = (): JobFixture[] => [
			{ ...jobs[2]!, id: 11, name: "Page two A" },
			{ ...jobs[3]!, id: 10, name: "Page two B" },
		];

		beforeEach(() => {
			listResponder = (url) => {
				const cursor = Number(url.searchParams.get("cursor") ?? "1");
				return json(
					pageOf(cursor === 1 ? jobs : pageTwo(), {
						total: PAGE_SIZE + 2,
						total_pages: 2,
						next_cursor: cursor === 1 ? 2 : null,
						previous_cursor: cursor === 2 ? 1 : null,
					}),
				);
			};
		});

		async function goToPage(n: number, rowName: string) {
			await button(`Page ${n}`).click();
			await expect
				.element(page.getByText(rowName, { exact: true }))
				.toBeVisible();
		}

		it("Select All is unchecked, not indeterminate, on a page with no selected rows", async () => {
			await renderLoaded();
			await enterSelection();
			await checkbox("Select Ingest alpha").click();
			await expect
				.element(checkbox("Select All"))
				.toHaveAttribute("aria-checked", "mixed");

			await goToPage(2, "Page two A");

			await expect
				.element(checkbox("Select All"))
				.toHaveAttribute("aria-checked", "false");
		});

		it("Select All is indeterminate when some rows on the page are selected", async () => {
			await renderLoaded();
			await enterSelection();
			await goToPage(2, "Page two A");

			await checkbox("Select Page two A").click();

			await expect
				.element(checkbox("Select All"))
				.toHaveAttribute("aria-checked", "mixed");

			await checkbox("Select Page two B").click();
			await expect
				.element(checkbox("Select All"))
				.toHaveAttribute("aria-checked", "true");
		});

		it("keeps selections across pages and deletes jobs from both pages", async () => {
			await renderLoaded();
			await enterSelection();
			await checkbox("Select Ingest alpha").click();
			await goToPage(2, "Page two A");
			await checkbox("Select Page two A").click();

			await goToPage(1, "Ingest alpha");
			await expect.element(checkbox("Select Ingest alpha")).toBeChecked();
			await expect
				.element(checkbox("Select Ingest beta"))
				.not.toBeChecked();

			await button("Delete selected jobs").click();

			await vi.waitFor(() => expect(deleteIds).toHaveLength(2));
			expect([...deleteIds].sort((a, b) => a - b)).toEqual([4, 11]);
		});
	});
});

describe("JobTable teardown and safety (criteria 2 and 6, reviews T4, T5)", () => {
	it(
		"sends no refetch after unmount while a refetch is pending and a job is ticking (T4)",
		{ timeout: 10_000 },
		async () => {
			const screen = await renderLoaded();
			emitJobUpdate({ ...jobs[1]!, id: 99, name: "Brand new" });
			await sleep(200);
			const before = listRequests.length;

			screen.unmount();
			await sleep(1_500);

			expect(listRequests.length).toBe(before);
		},
	);

	it("renders a job name containing markup as literal text (T5)", async () => {
		const name = "<img src=x onerror=alert(1)>";
		jobs[3] = { ...jobs[3]!, name };
		await renderLoaded();

		const cell = Array.from(rowFor(name).querySelectorAll("td")).find(
			(td) => td.textContent?.trim() === name,
		);
		expect(cell).toBeDefined();
		expect(document.querySelector("table img")).toBeNull();
		expect(document.querySelector("img")).toBeNull();
	});
});

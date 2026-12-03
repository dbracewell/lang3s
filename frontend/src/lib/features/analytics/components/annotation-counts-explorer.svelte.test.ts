import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import AnnotationCountsExplorer from "#lib/features/analytics/components/annotation-counts-explorer.svelte";
import { AnnotationCountsExplorer as BarrelExplorer } from "#lib/features/analytics/index.ts";

// Story 054-analytics-counts-test-page.
//   criterion 1: the component calls GET /analytics/annotations/counts through the generated client (`fetch` is
//                stubbed so the real generated client and `#lib/api.ts` run).
//   criterion 3: group_by checkboxes, default `type` alone, last selected cannot be cleared.
//   criterion 4: `Type` and `Limit` inputs; an invalid value shows an inline alert and no request is sent
//                until it is fixed.
//   criterion 5: every change sends a new request; group_by is sent in the fixed order.
//   criterion 6: one column per selected group_by in fixed order plus `count`; API row order; null as `(none)`.
//   criterion 7: values are escaped text (no element injected).
//   criterion 8: spinner while loading, empty-state text, generic error without the response body.
//   criterion 9: the feature barrel exports the component.
// Review-driven edge cases (Phase 5): D1 refetch error on a cached combination (criterion 8), T1 clearing a filter
// (criterion 5), T2 changes made while another field is invalid (criteria 4, 5), T3 alert/input association
// and messages (criterion 4), T4 API row order with non-monotonic counts (criterion 6).
// Story 057-analytics-drop-job-id, criterion 4: the page offers `job_id` neither as a group_by checkbox nor as a
// filter, and never sends it; only the three checkboxes `type`, `mapping` and `value` remain.
// Story 067-analytics-counts-page-ontology (the API is mocked by the stubbed `fetch`).
//   criterion 1: a fourth `node` group_by checkbox (`source` is not offered); its column and group_by value come
//                after type/mapping/value; at most three options and at least one still apply.
//   criterion 2: an optional "Node" text filter sent as `node`, validated with the API path rule.
//   criterion 3: an optional "Depth" filter (1..10) sent as `node_depth`, enabled only while `node` is checked;
//                `node_depth` is never sent while `node` is unchecked, and a stale invalid depth does not block.
//   criterion 4: inline role=alert messages tied to each field (aria-invalid, aria-describedby); no request
//                while a field is invalid; fixing it sends a request.
//   criterion 5: a 404 shows "No ontology node has that path."; other errors keep the generic message.
//   criterion 6: these browser tests cover the checkbox, both fields, validation, enabling Depth and the 404.
// Review-driven edge cases (Phase 5): D2 a 404 with no Node filter keeps the generic message (criterion 5),
// T1 unchecking and re-checking node keeps the typed Depth, hides and restores an invalid-depth alert, and never
// sends an invalid node_depth (criteria 3, 4), T2 clearing Depth drops node_depth (criterion 3), T3 a plain-text
// 502 and a network failure with a Node filter keep the generic message (criterion 5).
// Story 070-analytics-node-filter-hyphen-labels: a Node path whose labels contain `-` (for example
// `ALL.Entity.Pre-Med`) is sent as `node` with no alert (criterion 1; the real generated SDK runs, so its request
// validator must accept it too); an empty label next to a hyphen is still rejected (criterion 3); the node message
// names `-`.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const COUNTS_PATH = "/api/py/analytics/annotations/counts";
const EMPTY_TEXT = "No annotations have been published yet.";
const SECRET = "SECRET-psql-password-4f9a";
const ERROR_TEXT = "Failed to load annotation counts.";
const LIMIT_MESSAGE = "Limit must be a whole number from 1 to 1000.";
const NODE_MESSAGE =
	"Node must be labels of letters, digits, _ and - separated by ., at most 255 characters.";
const DEPTH_MESSAGE = "Depth must be a whole number from 1 to 10.";
const NOT_FOUND_TEXT = "No ontology node has that path.";

type Row = Record<string, string | number | null>;

let requests: URL[] = [];
let responder: (url: URL) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

/** Default fake backend: one row per request, with a value for each requested group_by key. */
function defaultResponder(url: URL): Response {
	const groupBy = url.searchParams.getAll("group_by");
	const row: Row = Object.fromEntries(groupBy.map((g) => [g, `${g}-1`]));
	row.count = 3;
	return json({ rows: [row] });
}

function stubFetch() {
	requests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method === "GET" && url.pathname === COUNTS_PATH) {
				requests.push(url);
				return responder(url);
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const groupBys = (url: URL) => url.searchParams.getAll("group_by");
const lastRequest = () => requests[requests.length - 1];

let queryClient: QueryClient;

async function renderExplorer(component = AnnotationCountsExplorer) {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		component,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

const checkbox = (name: string) =>
	page.getByRole("checkbox", { name, exact: true });
const typeInput = () => page.getByLabelText("Type", { exact: true });
const limitInput = () => page.getByLabelText("Limit", { exact: true });
const nodeInput = () => page.getByLabelText("Node", { exact: true });
const depthInput = () => page.getByLabelText("Depth", { exact: true });

function headers(container: HTMLElement): string[] {
	return [...container.querySelectorAll("thead th")].map(
		(th) => th.textContent?.trim() ?? "",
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
	await expect.poll(() => requests.length).toBeGreaterThanOrEqual(1);
}

beforeEach(() => {
	responder = defaultResponder;
	stubFetch();
});

afterEach(() => {
	vi.unstubAllGlobals();
	queryClient?.clear();
});

describe("AnnotationCountsExplorer", () => {
	it("is exported from the analytics feature barrel", async () => {
		expect(BarrelExplorer).toBe(AnnotationCountsExplorer);
		await renderExplorer(BarrelExplorer);
		await expect.element(checkbox("type")).toBeVisible();
	});

	describe("group_by selection (criterion 3)", () => {
		it("offers the four options with only `type` checked by default (story 067 adds node)", async () => {
			await renderExplorer();
			await expect.element(checkbox("type")).toBeChecked();
			await expect.element(checkbox("mapping")).not.toBeChecked();
			await expect.element(checkbox("value")).not.toBeChecked();
			await expect.element(checkbox("node")).not.toBeChecked();
			expect(page.getByRole("checkbox").elements()).toHaveLength(4);
		});

		it("offers no job_id checkbox (story 057)", async () => {
			await renderExplorer();
			await expect.element(checkbox("type")).toBeVisible();
			expect(checkbox("job_id").elements()).toHaveLength(0);
			expect(
				page.getByRole("checkbox", { name: /job/i }).elements(),
			).toHaveLength(0);
		});

		it("sends a first request with group_by=type, limit=100 and no filters", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			const first = requests[0]!;
			expect(groupBys(first)).toEqual(["type"]);
			expect(first.searchParams.get("limit")).toBe("100");
			expect(first.searchParams.has("type")).toBe(false);
			expect(first.searchParams.has("job_id")).toBe(false);
		});

		it("does not let the last selected option be cleared", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(checkbox("type")).toBeChecked();

			// Either the checkbox is disabled or clicking it is a no-op; force the click past a disabled state.
			await checkbox("type").click({ force: true });
			await expect.element(checkbox("type")).toBeChecked();

			// Prove the UI settled by making a real change, then check no empty group_by was ever sent.
			await checkbox("value").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "value"]);
			expect(requests.every((r) => groupBys(r).length > 0)).toBe(true);
		});

		it("lets a different option become the only one once another is selected", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("mapping").click();
			await checkbox("type").click();
			await expect.element(checkbox("type")).not.toBeChecked();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["mapping"]);
		});

		it("lets all three options be selected and keeps them enabled so one can be cleared", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("mapping").click();
			await checkbox("value").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "mapping", "value"]);
			await expect.element(checkbox("type")).toBeEnabled();
			await expect.element(checkbox("mapping")).toBeEnabled();
			await expect.element(checkbox("value")).toBeEnabled();

			await checkbox("value").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "mapping"]);
			expect(requests.every((r) => groupBys(r).length <= 3)).toBe(true);
		});
	});

	describe("requests (criterion 5)", () => {
		it("sends group_by in the fixed order regardless of selection order", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("value").click();
			await checkbox("mapping").click();
			await checkbox("type").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["mapping", "value"]);
		});

		it("sends a new request with a valid type filter", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await typeInput().fill("PERSON");
			await expect
				.poll(() => lastRequest()!.searchParams.get("type"))
				.toBe("PERSON");
		});

		it("never sends a job_id param or a job_id group_by (story 057)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("mapping").click();
			await checkbox("value").click();
			await typeInput().fill("PERSON");
			await limitInput().fill("50");
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("50");
			expect(requests.length).toBeGreaterThan(1);
			expect(requests.some((r) => r.searchParams.has("job_id"))).toBe(
				false,
			);
			expect(requests.some((r) => groupBys(r).includes("job_id"))).toBe(
				false,
			);
		});

		it("sends a new request with a valid limit", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await limitInput().fill("1000");
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("1000");
		});

		it("drops the type param when Type is cleared after being set (review T1)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await typeInput().fill("PERSON");
			await expect
				.poll(() => lastRequest()!.searchParams.get("type"))
				.toBe("PERSON");
			const before = requests.length;

			await typeInput().fill("");
			await expect.poll(() => requests.length).toBeGreaterThan(before);
			expect(lastRequest()!.searchParams.has("type")).toBe(false);
			expect(groupBys(lastRequest()!)).toEqual(["type"]);
		});
	});

	describe("validation (criterion 4)", () => {
		it("renders no Job ID input (story 057)", async () => {
			const { container } = await renderExplorer();
			await expect.element(typeInput()).toBeVisible();
			await expect.element(limitInput()).toBeVisible();
			expect(page.getByLabelText("Job ID").elements()).toHaveLength(0);
			expect(container.querySelector("#counts-job-id")).toBeNull();
			expect(container.textContent).not.toContain("Job ID");
		});

		it("shows an inline message for an out-of-range limit and sends nothing until it is fixed", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await expect.poll(() => bodyRows(document.body).length).toBe(1);
			const before = requests.length;

			await limitInput().fill("1001");
			await expect.element(page.getByRole("alert")).toBeVisible();
			await typeInput().fill("PERSON");

			await limitInput().fill("50");
			await expect
				.element(page.getByRole("alert"))
				.not.toBeInTheDocument();
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("50");

			const after = requests.slice(before);
			expect(after.length).toBeGreaterThan(0);
			expect(
				after.every((r) => r.searchParams.get("limit") === "50"),
			).toBe(true);
			expect(
				requests.some((r) => r.searchParams.get("limit") === "1001"),
			).toBe(false);
		});

		it("applies a group_by change made while limit was invalid once limit is fixed (review T2)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await expect.poll(() => bodyRows(document.body).length).toBe(1);

			await limitInput().fill("0");
			await expect.element(page.getByRole("alert")).toBeVisible();
			await checkbox("value").click();
			await expect.element(checkbox("value")).toBeChecked();

			await limitInput().fill("5");
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("5");
			const last = lastRequest()!;
			expect(groupBys(last)).toEqual(["type", "value"]);
			expect(last.searchParams.get("limit")).toBe("5");
		});

		it("applies a type filter typed while limit was invalid once limit is fixed (review T2)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await expect.poll(() => bodyRows(document.body).length).toBe(1);

			await limitInput().fill("1001");
			await expect.element(page.getByRole("alert")).toBeVisible();
			await typeInput().fill("PERSON");

			await limitInput().fill("50");
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("50");
			const last = lastRequest()!;
			expect(last.searchParams.get("type")).toBe("PERSON");
			expect(last.searchParams.get("limit")).toBe("50");
		});

		it("associates the limit alert with its input and states the rule (review T3)", async () => {
			await renderExplorer();
			await waitForFirstRequest();

			await limitInput().fill("1001");
			const alert = page.getByRole("alert");
			await expect.element(alert).toHaveTextContent(LIMIT_MESSAGE);
			const alertId = alert.element().id;
			expect(alertId).not.toBe("");
			await expect
				.element(limitInput())
				.toHaveAttribute("aria-invalid", "true");
			await expect
				.element(limitInput())
				.toHaveAttribute("aria-describedby", alertId);
			await expect
				.element(limitInput())
				.toHaveAccessibleDescription(LIMIT_MESSAGE);
		});
	});

	describe("results table (criterion 6)", () => {
		it("shows one column per selected group_by in fixed order plus count, rows in API order (not sorted by count), null as (none)", async () => {
			responder = (url) => {
				if (groupBys(url).join(",") === "type,value") {
					return json({
						rows: [
							{ type: null, value: "Zed", count: 1 },
							{ type: "PERSON", value: "Alice", count: 12 },
							{ type: "ORG", value: null, count: 7 },
						],
					});
				}
				return defaultResponder(url);
			};
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await checkbox("value").click();

			await expect
				.poll(() => headers(container))
				.toEqual(["type", "value", "count"]);
			await expect
				.poll(() => bodyRows(container))
				.toEqual([
					["(none)", "Zed", "1"],
					["PERSON", "Alice", "12"],
					["ORG", "(none)", "7"],
				]);
		});

		it("orders columns by the fixed order even when selected in reverse", async () => {
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await checkbox("value").click();
			await checkbox("mapping").click();
			await expect
				.poll(() => headers(container))
				.toEqual(["type", "mapping", "value", "count"]);
		});
	});

	describe("escaping (criterion 7)", () => {
		it("renders an HTML-looking value as literal text without adding an element", async () => {
			const payload = "<img src=x onerror=alert(1)>";
			responder = () => json({ rows: [{ type: payload, count: 2 }] });
			const { container } = await renderExplorer();
			await expect.element(page.getByText(payload)).toBeVisible();
			expect(container.querySelector("img")).toBeNull();
			expect(container.querySelector("tbody img")).toBeNull();
		});
	});

	describe("loading, empty and error states (criterion 8)", () => {
		it("shows a spinner while the request is pending", async () => {
			responder = () => new Promise<Response>(() => {});
			await renderExplorer();
			await waitForFirstRequest();
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.toBeVisible();
		});

		it("shows the empty-state message when there are no rows", async () => {
			responder = () => json({ rows: [] });
			const { container } = await renderExplorer();
			await expect.element(page.getByText(EMPTY_TEXT)).toBeVisible();
			expect(bodyRows(container)).toEqual([]);
		});

		it("shows a generic error and not the response body when the request fails", async () => {
			responder = () =>
				json({ detail: SECRET, reason: SECRET, code: 500 }, 500);
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByRole("alert")).toBeVisible();
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.not.toBeInTheDocument();
			expect(container.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error when a revisited, cached request fails on refetch (review D1)", async () => {
			let typeOnlyCalls = 0;
			responder = (url) => {
				if (groupBys(url).join(",") === "type") {
					typeOnlyCalls += 1;
					if (typeOnlyCalls > 1) {
						return json(
							{ detail: SECRET, reason: SECRET, code: 500 },
							500,
						);
					}
				}
				return defaultResponder(url);
			};
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["type-1", "3"]]);

			await checkbox("value").click();
			await expect
				.poll(() => bodyRows(container))
				.toEqual([["type-1", "value-1", "3"]]);

			// Back to group_by=[type]: the cached result is stale, so it is refetched, and that refetch fails.
			await checkbox("value").click();
			await expect.poll(() => typeOnlyCalls).toBe(2);
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			await expect.element(page.getByRole("alert")).toBeVisible();
			expect(container.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(SECRET);
		});
	});

	describe("node group_by (story 067, criterion 1)", () => {
		it("renders a node checkbox with id group-by-node and no source checkbox", async () => {
			const { container } = await renderExplorer();
			await expect.element(checkbox("node")).toBeVisible();
			await expect.element(checkbox("node")).toBeEnabled();
			expect(container.querySelector("#group-by-node")).not.toBeNull();
			expect(checkbox("source").elements()).toHaveLength(0);
		});

		it("sends node after the other options, whatever the selection order", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "node"]);
			await checkbox("value").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "value", "node"]);
		});

		it("lets node be the only option", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await checkbox("type").click();
			await expect.poll(() => groupBys(lastRequest()!)).toEqual(["node"]);
			await expect.element(checkbox("node")).toBeChecked();

			// The last selected option cannot be cleared.
			await checkbox("node").click({ force: true });
			await expect.element(checkbox("node")).toBeChecked();
			expect(requests.every((r) => groupBys(r).length > 0)).toBe(true);
		});

		it("disables node once three other options are selected", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("mapping").click();
			await checkbox("value").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "mapping", "value"]);
			await expect.element(checkbox("node")).toBeDisabled();

			await checkbox("node").click({ force: true });
			await expect.element(checkbox("node")).not.toBeChecked();
			expect(requests.every((r) => groupBys(r).length <= 3)).toBe(true);
		});

		it("disables the fourth option once node and two others are selected", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await checkbox("mapping").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "mapping", "node"]);
			await expect.element(checkbox("value")).toBeDisabled();
			await expect.element(checkbox("node")).toBeEnabled();

			await checkbox("value").click({ force: true });
			await expect.element(checkbox("value")).not.toBeChecked();
			expect(requests.every((r) => groupBys(r).length <= 3)).toBe(true);

			// Clearing node frees a slot again.
			await checkbox("node").click();
			await expect.element(checkbox("value")).toBeEnabled();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "mapping"]);
		});

		it("shows the node column after the other columns", async () => {
			responder = (url) => {
				if (groupBys(url).join(",") === "value,node") {
					return json({
						rows: [
							{
								value: "Alice",
								node: "ALL.Entity.Person",
								count: 4,
							},
							{ value: "Acme", node: null, count: 2 },
						],
					});
				}
				return defaultResponder(url);
			};
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await checkbox("value").click();
			await checkbox("type").click();

			await expect
				.poll(() => headers(container))
				.toEqual(["value", "node", "count"]);
			await expect
				.poll(() => bodyRows(container))
				.toEqual([
					["Alice", "ALL.Entity.Person", "4"],
					["Acme", "(none)", "2"],
				]);
		});
	});

	describe("Node filter (story 067, criteria 2 and 4)", () => {
		it("renders an empty Node input with id counts-node and sends no node param at first", async () => {
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.element(nodeInput()).toBeVisible();
			await expect.element(nodeInput()).toHaveValue("");
			expect(container.querySelector("#counts-node")).not.toBeNull();
			expect(requests[0]!.searchParams.has("node")).toBe(false);
		});

		it("sends a valid node path as the node param", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await nodeInput().fill("ALL.Entity.Person");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node"))
				.toBe("ALL.Entity.Person");
			expect(groupBys(lastRequest()!)).toEqual(["type"]);
		});

		it("sends a trimmed node path", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await nodeInput().fill("  ALL.Entity  ");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node"))
				.toBe("ALL.Entity");
		});

		it("drops the node param when Node is cleared", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await nodeInput().fill("ALL");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node"))
				.toBe("ALL");
			const before = requests.length;

			await nodeInput().fill("");
			await expect.poll(() => requests.length).toBeGreaterThan(before);
			expect(lastRequest()!.searchParams.has("node")).toBe(false);
		});

		it.each([
			"a..b",
			"a.",
			".a",
			"Pre-Med.",
			"ALL..Pre-Med",
			"a b",
			"x".repeat(256),
		])(
			"shows the inline node message for %j and sends nothing until it is fixed",
			async (bad) => {
				const { container } = await renderExplorer();
				await waitForFirstRequest();
				await expect.poll(() => bodyRows(container).length).toBe(1);
				const before = requests.length;

				await nodeInput().fill(bad);
				const alert = page.getByRole("alert");
				await expect.element(alert).toHaveTextContent(NODE_MESSAGE);
				expect(alert.element().id).toBe("counts-node-error");
				await expect
					.element(nodeInput())
					.toHaveAttribute("aria-invalid", "true");
				await expect
					.element(nodeInput())
					.toHaveAttribute("aria-describedby", "counts-node-error");
				await expect
					.element(nodeInput())
					.toHaveAccessibleDescription(NODE_MESSAGE);

				// Other changes made while node is invalid send nothing.
				await checkbox("value").click();
				await expect.element(checkbox("value")).toBeChecked();
				await typeInput().fill("PERSON");
				expect(requests.length).toBe(before);

				await nodeInput().fill("ALL.Entity");
				await expect
					.element(page.getByRole("alert"))
					.not.toBeInTheDocument();
				await expect
					.element(nodeInput())
					.not.toHaveAttribute("aria-invalid");
				await expect
					.poll(() => lastRequest()!.searchParams.get("node"))
					.toBe("ALL.Entity");
				const last = lastRequest()!;
				expect(groupBys(last)).toEqual(["type", "value"]);
				expect(last.searchParams.get("type")).toBe("PERSON");
				expect(
					requests.some((r) => r.searchParams.get("node") === bad),
				).toBe(false);
			},
		);

		it.each([
			"ALL.Entity.Pre-Med",
			"ALL.Entity.Pre-Med.Resident",
			"a-b_c-1",
			"-",
		])(
			"sends the hyphenated node path %j with no alert (story 070, criterion 1)",
			async (path) => {
				await renderExplorer();
				await waitForFirstRequest();
				await nodeInput().fill(path);
				await expect
					.poll(() => lastRequest()!.searchParams.get("node"))
					.toBe(path);
				expect(page.getByRole("alert").elements()).toHaveLength(0);
				await expect
					.element(nodeInput())
					.not.toHaveAttribute("aria-invalid");
				expect(groupBys(lastRequest()!)).toEqual(["type"]);
			},
		);

		it("sends a 255-character hyphenated node path (story 070, criterion 1)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			const path = `${"A-".repeat(127)}A`;
			await nodeInput().fill(path);
			await expect
				.poll(() => lastRequest()!.searchParams.get("node"))
				.toBe(path);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("accepts a 255-character node path", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			const path = "n".repeat(255);
			await nodeInput().fill(path);
			await expect
				.poll(() => lastRequest()!.searchParams.get("node"))
				.toBe(path);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});
	});

	describe("Depth filter (story 067, criteria 3 and 4)", () => {
		it("renders a numeric Depth input with id counts-depth, disabled while node is unchecked", async () => {
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.element(depthInput()).toBeVisible();
			await expect
				.element(depthInput())
				.toHaveAttribute("inputmode", "numeric");
			expect(container.querySelector("#counts-depth")).not.toBeNull();
			await expect.element(depthInput()).toBeDisabled();
			expect(requests[0]!.searchParams.has("node_depth")).toBe(false);
		});

		it("is enabled while node is checked and disabled again when node is cleared", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await expect.element(depthInput()).toBeEnabled();
			await checkbox("node").click();
			await expect.element(depthInput()).toBeDisabled();
		});

		it("is not enabled by other group_by options", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("mapping").click();
			await checkbox("value").click();
			await expect.element(depthInput()).toBeDisabled();
		});

		it("sends a valid depth as node_depth while node is checked", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("2");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node_depth"))
				.toBe("2");
			expect(groupBys(lastRequest()!)).toEqual(["type", "node"]);
		});

		it.each(["1", "10"])("accepts the boundary depth %s", async (raw) => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill(raw);
			await expect
				.poll(() => lastRequest()!.searchParams.get("node_depth"))
				.toBe(raw);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("sends no node_depth while Depth is empty and node is checked", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "node"]);
			expect(lastRequest()!.searchParams.has("node_depth")).toBe(false);
		});

		it.each(["0", "11", "1.5", "-1", "abc"])(
			"shows the inline depth message for %j and sends nothing until it is fixed",
			async (bad) => {
				await renderExplorer();
				await waitForFirstRequest();
				await checkbox("node").click();
				await expect
					.poll(() => groupBys(lastRequest()!))
					.toEqual(["type", "node"]);
				const before = requests.length;

				await depthInput().fill(bad);
				const alert = page.getByRole("alert");
				await expect.element(alert).toHaveTextContent(DEPTH_MESSAGE);
				expect(alert.element().id).toBe("counts-depth-error");
				await expect
					.element(depthInput())
					.toHaveAttribute("aria-invalid", "true");
				await expect
					.element(depthInput())
					.toHaveAttribute("aria-describedby", "counts-depth-error");
				await expect
					.element(depthInput())
					.toHaveAccessibleDescription(DEPTH_MESSAGE);

				await limitInput().fill("50");
				expect(requests.length).toBe(before);

				await depthInput().fill("3");
				await expect
					.element(page.getByRole("alert"))
					.not.toBeInTheDocument();
				await expect
					.poll(() => lastRequest()!.searchParams.get("node_depth"))
					.toBe("3");
				expect(lastRequest()!.searchParams.get("limit")).toBe("50");
				expect(
					requests.some(
						(r) => r.searchParams.get("node_depth") === bad,
					),
				).toBe(false);
			},
		);

		it("stops sending node_depth when node is unchecked, even with a typed value", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("2");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node_depth"))
				.toBe("2");
			const before = requests.length;

			await checkbox("node").click();
			await expect.element(depthInput()).toBeDisabled();
			await expect.poll(() => requests.length).toBeGreaterThan(before);
			expect(groupBys(lastRequest()!)).toEqual(["type"]);
			expect(lastRequest()!.searchParams.has("node_depth")).toBe(false);

			await limitInput().fill("25");
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("25");
			expect(lastRequest()!.searchParams.has("node_depth")).toBe(false);
		});

		it("does not let an invalid depth block requests once node is unchecked", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("0");
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(DEPTH_MESSAGE);
			const before = requests.length;

			await checkbox("node").click();
			await expect.element(depthInput()).toBeDisabled();
			await expect.poll(() => requests.length).toBeGreaterThan(before);
			expect(groupBys(lastRequest()!)).toEqual(["type"]);

			await limitInput().fill("7");
			await expect
				.poll(() => lastRequest()!.searchParams.get("limit"))
				.toBe("7");
			expect(requests.some((r) => r.searchParams.has("node_depth"))).toBe(
				false,
			);
		});

		it("keeps a typed depth while node is unchecked and sends it again when node is re-checked (review T1)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("2");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node_depth"))
				.toBe("2");

			await checkbox("node").click();
			await expect.element(depthInput()).toBeDisabled();
			await expect.element(depthInput()).toHaveValue("2");
			await expect.poll(() => groupBys(lastRequest()!)).toEqual(["type"]);
			expect(lastRequest()!.searchParams.has("node_depth")).toBe(false);

			await checkbox("node").click();
			await expect.element(depthInput()).toBeEnabled();
			await expect
				.poll(() => groupBys(lastRequest()!))
				.toEqual(["type", "node"]);
			expect(lastRequest()!.searchParams.get("node_depth")).toBe("2");
		});

		it("hides an invalid-depth alert while node is unchecked and restores it on re-check without a request (review T1)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("0");
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(DEPTH_MESSAGE);
			await expect
				.element(depthInput())
				.toHaveAttribute("aria-invalid", "true");
			const beforeUncheck = requests.length;

			await checkbox("node").click();
			await expect.element(depthInput()).toBeDisabled();
			await expect
				.element(page.getByRole("alert"))
				.not.toBeInTheDocument();
			await expect
				.element(depthInput())
				.not.toHaveAttribute("aria-invalid");
			await expect
				.poll(() => requests.length)
				.toBeGreaterThan(beforeUncheck);
			expect(groupBys(lastRequest()!)).toEqual(["type"]);
			expect(lastRequest()!.searchParams.has("node_depth")).toBe(false);

			const beforeRecheck = requests.length;
			await checkbox("node").click();
			await expect.element(depthInput()).toBeEnabled();
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(DEPTH_MESSAGE);
			await expect
				.element(depthInput())
				.toHaveAttribute("aria-invalid", "true");
			await expect.element(checkbox("node")).toBeChecked();
			expect(requests.length).toBe(beforeRecheck);
			expect(
				requests.some((r) => r.searchParams.get("node_depth") === "0"),
			).toBe(false);
		});

		it("drops node_depth when Depth is cleared after being set (review T2)", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("2");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node_depth"))
				.toBe("2");
			const before = requests.length;

			await depthInput().fill("");
			await expect.poll(() => requests.length).toBeGreaterThan(before);
			expect(groupBys(lastRequest()!)).toEqual(["type", "node"]);
			expect(lastRequest()!.searchParams.has("node_depth")).toBe(false);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("never sends node_depth for requests without node in group_by", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await checkbox("node").click();
			await depthInput().fill("4");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node_depth"))
				.toBe("4");
			await checkbox("value").click();
			await checkbox("node").click();
			await nodeInput().fill("ALL");
			await expect
				.poll(() => lastRequest()!.searchParams.get("node"))
				.toBe("ALL");
			expect(
				requests
					.filter((r) => !groupBys(r).includes("node"))
					.some((r) => r.searchParams.has("node_depth")),
			).toBe(false);
		});
	});

	describe("unknown node (story 067, criterion 5)", () => {
		it("shows the not-found message for a 404", async () => {
			responder = (url) => {
				if (url.searchParams.get("node") === "ALL.Missing") {
					return json(
						{ detail: "Ontology node not found", code: 404 },
						404,
					);
				}
				return defaultResponder(url);
			};
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.poll(() => bodyRows(container).length).toBe(1);

			await nodeInput().fill("ALL.Missing");
			await expect.element(page.getByText(NOT_FOUND_TEXT)).toBeVisible();
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(NOT_FOUND_TEXT);
			expect(document.body.textContent).not.toContain(ERROR_TEXT);
			expect(document.body.textContent).not.toContain(
				"Ontology node not found",
			);

			// A known node shows results again.
			await nodeInput().fill("ALL");
			await expect.poll(() => bodyRows(container).length).toBe(1);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
		});

		it("keeps the generic message for a 500 and does not show the not-found text", async () => {
			responder = () =>
				json({ detail: SECRET, reason: SECRET, code: 500 }, 500);
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("keeps the generic message for a 400", async () => {
			responder = () => json({ detail: SECRET, code: 400 }, 400);
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
		});
		it("keeps the generic message for a 404 when no Node filter is entered (review D2)", async () => {
			responder = () => json({ detail: "Not Found", code: 404 }, 404);
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(ERROR_TEXT);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
			expect(requests[0]!.searchParams.has("node")).toBe(false);
		});

		it("keeps the generic message for a plain-text 502 with a Node filter (review T3)", async () => {
			responder = (url) =>
				url.searchParams.has("node")
					? new Response("Bad Gateway", {
							status: 502,
							headers: { "Content-Type": "text/plain" },
						})
					: defaultResponder(url);
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.poll(() => bodyRows(container).length).toBe(1);

			await nodeInput().fill("ALL.Entity");
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
			expect(document.body.textContent).not.toContain("Bad Gateway");
		});

		it("keeps the generic message for a network failure with a Node filter (review T3)", async () => {
			responder = (url) => {
				if (url.searchParams.has("node")) {
					throw new TypeError("Failed to fetch");
				}
				return defaultResponder(url);
			};
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			await expect.poll(() => bodyRows(container).length).toBe(1);

			await nodeInput().fill("ALL.Entity");
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
			expect(document.body.textContent).not.toContain("Failed to fetch");
		});
	});
});

import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import AnnotationCooccurrenceExplorer from "#lib/features/analytics/components/annotation-cooccurrence-explorer.svelte";
import { AnnotationCooccurrenceExplorer as BarrelExplorer } from "#lib/features/analytics/index.ts";

// Story 069-analytics-cooccurrence-heatmap-page.
//   criterion 1: the component calls GET /analytics/annotations/cooccurrence through the generated client and the
//                `client` from `#lib/api.ts` (`fetch` is stubbed so the real generated client and `#lib/api.ts`
//                run; the request carries the better-auth JWT that `#lib/api.ts` attaches).
//   criterion 2: a native `By` select (type, mapping, value; default value), `Top` (1..200, default 50),
//                `Min count` (at least 1, default 1) and an optional `Type` filter. An invalid value shows an
//                inline role=alert message tied to its field (aria-invalid, aria-describedby), and no request is
//                sent until it is fixed. Each valid change sends a new request with that parameter; `node` is
//                never sent.
//   criterion 3/4: with data, the heatmap renders (a cell labelled "PERSON and ORG: 12" and its mirror).
//   criterion 6: spinner while loading, "No co-occurring annotations found." with no rows, and on failure the
//                generic "Failed to load annotation co-occurrence." without the response body.
//   criterion 7: the explorer is a component in `features/analytics/components/`, exported from the barrel.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const COOCCURRENCE_PATH = "/api/py/analytics/annotations/cooccurrence";
const EMPTY_TEXT = "No co-occurring annotations found.";
const ERROR_TEXT = "Failed to load annotation co-occurrence.";
const SECRET = "SECRET-psql-password-4f9a";
const TOP_MESSAGE = "Top must be a whole number from 1 to 200.";
const MIN_COUNT_MESSAGE = "Min count must be a whole number of at least 1.";

type Row = { item_a: string; item_b: string; count: number };

let requests: URL[] = [];
let authHeaders: (string | null)[] = [];
let responder: (url: URL) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

const DEFAULT_ROWS: Row[] = [{ item_a: "ORG", item_b: "PERSON", count: 12 }];

function defaultResponder(): Response {
	return json({ rows: DEFAULT_ROWS });
}

function stubFetch() {
	requests = [];
	authHeaders = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (
				request.method === "GET" &&
				url.pathname === COOCCURRENCE_PATH
			) {
				requests.push(url);
				authHeaders.push(request.headers.get("Authorization"));
				return responder(url);
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const lastRequest = () => requests[requests.length - 1];
const param = (url: URL, name: string) => url.searchParams.get(name);
const paramNames = (url: URL) => [...url.searchParams.keys()].sort();

let queryClient: QueryClient;

async function renderExplorer(component = AnnotationCooccurrenceExplorer) {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		component,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

const bySelect = () => page.getByLabelText("By", { exact: true });
const topInput = () => page.getByLabelText("Top", { exact: true });
const minCountInput = () => page.getByLabelText("Min count", { exact: true });
const typeInput = () => page.getByLabelText("Type", { exact: true });
const cell = (text: string) => page.getByLabelText(text, { exact: true });

async function waitForFirstRequest() {
	await expect.poll(() => requests.length).toBeGreaterThanOrEqual(1);
}

/** Waits until the first response has been rendered, so later request counts are stable. */
async function waitForHeatmap() {
	await waitForFirstRequest();
	await expect.element(cell("PERSON and ORG: 12")).toBeInTheDocument();
}

beforeEach(() => {
	responder = defaultResponder;
	stubFetch();
});

afterEach(() => {
	vi.unstubAllGlobals();
	queryClient?.clear();
});

describe("AnnotationCooccurrenceExplorer", () => {
	it("is exported from the analytics feature barrel (criterion 7)", async () => {
		expect(BarrelExplorer).toBe(AnnotationCooccurrenceExplorer);
		await renderExplorer(BarrelExplorer);
		await expect.element(bySelect()).toBeVisible();
	});

	describe("API call (criterion 1)", () => {
		it("calls the co-occurrence endpoint with the JWT from #lib/api.ts", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			expect(requests[0]!.pathname).toBe(COOCCURRENCE_PATH);
			expect(requests[0]!.origin).toBe("http://backend.test");
			expect(authHeaders[0]).toBe("Bearer test-token");
		});
	});

	describe("controls and defaults (criterion 2)", () => {
		it("renders a native By select with type, mapping and value, defaulting to value", async () => {
			await renderExplorer();
			await expect.element(bySelect()).toBeVisible();
			const select = bySelect().element();
			expect(select.tagName).toBe("SELECT");
			expect(
				[...(select as HTMLSelectElement).options].map((o) => o.value),
			).toEqual(["type", "mapping", "value"]);
			await expect.element(bySelect()).toHaveValue("value");
		});

		it("defaults Top to 50, Min count to 1 and Type to empty", async () => {
			await renderExplorer();
			await expect.element(topInput()).toHaveValue("50");
			await expect.element(minCountInput()).toHaveValue("1");
			await expect.element(typeInput()).toHaveValue("");
		});

		it("offers no Node control", async () => {
			await renderExplorer();
			await expect.element(bySelect()).toBeVisible();
			expect(
				page.getByLabelText("Node", { exact: true }).elements(),
			).toHaveLength(0);
		});

		it("sends a first request with by=value, top=50, min_count=1 and nothing else", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			const first = requests[0]!;
			expect(paramNames(first)).toEqual(["by", "min_count", "top"]);
			expect(param(first, "by")).toBe("value");
			expect(param(first, "top")).toBe("50");
			expect(param(first, "min_count")).toBe("1");
		});

		it("sends only one request on first render", async () => {
			await renderExplorer();
			await waitForHeatmap();
			expect(requests).toHaveLength(1);
		});
	});

	describe("requests (criterion 2)", () => {
		it.each(["type", "mapping"])(
			"sends by=%s when it is selected",
			async (by) => {
				await renderExplorer();
				await waitForHeatmap();
				await bySelect().selectOptions(by);
				await expect.poll(() => param(lastRequest()!, "by")).toBe(by);
				expect(param(lastRequest()!, "top")).toBe("50");
				expect(param(lastRequest()!, "min_count")).toBe("1");
			},
		);

		it("sends by=value again after switching back", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await bySelect().selectOptions("type");
			await expect.poll(() => param(lastRequest()!, "by")).toBe("type");
			await bySelect().selectOptions("value");
			await expect.poll(() => param(lastRequest()!, "by")).toBe("value");
		});

		it.each(["1", "10", "200"])("sends a valid top of %s", async (raw) => {
			await renderExplorer();
			await waitForHeatmap();
			await topInput().fill(raw);
			await expect.poll(() => param(lastRequest()!, "top")).toBe(raw);
			expect(param(lastRequest()!, "by")).toBe("value");
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it.each(["2", "1000000"])(
			"sends a valid min_count of %s",
			async (raw) => {
				await renderExplorer();
				await waitForHeatmap();
				await minCountInput().fill(raw);
				await expect
					.poll(() => param(lastRequest()!, "min_count"))
					.toBe(raw);
				expect(param(lastRequest()!, "top")).toBe("50");
				expect(page.getByRole("alert").elements()).toHaveLength(0);
			},
		);

		it("sends a trimmed type filter", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await typeInput().fill("  PERSON ");
			await expect
				.poll(() => param(lastRequest()!, "type"))
				.toBe("PERSON");
			expect(paramNames(lastRequest()!)).toEqual([
				"by",
				"min_count",
				"top",
				"type",
			]);
		});

		it("drops the type param when Type is cleared", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await typeInput().fill("PERSON");
			await expect
				.poll(() => param(lastRequest()!, "type"))
				.toBe("PERSON");
			const before = requests.length;

			await typeInput().fill("");
			await expect.poll(() => requests.length).toBeGreaterThan(before);
			expect(lastRequest()!.searchParams.has("type")).toBe(false);
		});

		it("keeps every setting when several controls change", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await bySelect().selectOptions("mapping");
			await topInput().fill("20");
			await minCountInput().fill("3");
			await typeInput().fill("ORG");
			await expect.poll(() => param(lastRequest()!, "type")).toBe("ORG");
			const last = lastRequest()!;
			expect(param(last, "by")).toBe("mapping");
			expect(param(last, "top")).toBe("20");
			expect(param(last, "min_count")).toBe("3");
		});

		it("never sends a node param", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await bySelect().selectOptions("type");
			await topInput().fill("5");
			await minCountInput().fill("2");
			await typeInput().fill("PERSON");
			await expect
				.poll(() => param(lastRequest()!, "type"))
				.toBe("PERSON");
			expect(requests.length).toBeGreaterThan(1);
			expect(requests.some((r) => r.searchParams.has("node"))).toBe(
				false,
			);
		});
	});

	describe("validation (criterion 2)", () => {
		it.each(["0", "201", "1.5", "-1", "abc", ""])(
			"shows the inline top message for %j and sends nothing until it is fixed",
			async (bad) => {
				await renderExplorer();
				await waitForHeatmap();
				const before = requests.length;

				await topInput().fill(bad);
				const alert = page.getByRole("alert");
				await expect.element(alert).toHaveTextContent(TOP_MESSAGE);
				const alertId = alert.element().id;
				expect(alertId).not.toBe("");
				await expect
					.element(topInput())
					.toHaveAttribute("aria-invalid", "true");
				await expect
					.element(topInput())
					.toHaveAttribute("aria-describedby", alertId);
				await expect
					.element(topInput())
					.toHaveAccessibleDescription(TOP_MESSAGE);

				// Other changes made while top is invalid send nothing.
				await bySelect().selectOptions("type");
				await typeInput().fill("PERSON");
				expect(requests.length).toBe(before);

				await topInput().fill("7");
				await expect
					.element(page.getByRole("alert"))
					.not.toBeInTheDocument();
				await expect
					.element(topInput())
					.not.toHaveAttribute("aria-invalid");
				await expect.poll(() => param(lastRequest()!, "top")).toBe("7");
				const last = lastRequest()!;
				expect(param(last, "by")).toBe("type");
				expect(param(last, "type")).toBe("PERSON");
				expect(requests.some((r) => param(r, "top") === bad)).toBe(
					false,
				);
			},
		);

		it.each(["0", "-1", "2.5", "abc", ""])(
			"shows the inline min count message for %j and sends nothing until it is fixed",
			async (bad) => {
				await renderExplorer();
				await waitForHeatmap();
				const before = requests.length;

				await minCountInput().fill(bad);
				const alert = page.getByRole("alert");
				await expect
					.element(alert)
					.toHaveTextContent(MIN_COUNT_MESSAGE);
				const alertId = alert.element().id;
				expect(alertId).not.toBe("");
				await expect
					.element(minCountInput())
					.toHaveAttribute("aria-invalid", "true");
				await expect
					.element(minCountInput())
					.toHaveAttribute("aria-describedby", alertId);
				await expect
					.element(minCountInput())
					.toHaveAccessibleDescription(MIN_COUNT_MESSAGE);

				await topInput().fill("20");
				await bySelect().selectOptions("mapping");
				expect(requests.length).toBe(before);

				await minCountInput().fill("4");
				await expect
					.element(page.getByRole("alert"))
					.not.toBeInTheDocument();
				await expect
					.element(minCountInput())
					.not.toHaveAttribute("aria-invalid");
				await expect
					.poll(() => param(lastRequest()!, "min_count"))
					.toBe("4");
				const last = lastRequest()!;
				expect(param(last, "top")).toBe("20");
				expect(param(last, "by")).toBe("mapping");
				expect(
					requests.some((r) => param(r, "min_count") === bad),
				).toBe(false);
			},
		);

		it("ties each message to its own field when both are invalid", async () => {
			await renderExplorer();
			await waitForHeatmap();
			const before = requests.length;

			await topInput().fill("201");
			await minCountInput().fill("0");
			await expect
				.element(topInput())
				.toHaveAccessibleDescription(TOP_MESSAGE);
			await expect
				.element(minCountInput())
				.toHaveAccessibleDescription(MIN_COUNT_MESSAGE);
			expect(page.getByRole("alert").elements()).toHaveLength(2);

			// Fixing one field still leaves the other invalid, so nothing is sent.
			await topInput().fill("10");
			await expect
				.element(topInput())
				.not.toHaveAttribute("aria-invalid");
			expect(page.getByRole("alert").elements()).toHaveLength(1);
			expect(requests.length).toBe(before);

			await minCountInput().fill("2");
			await expect
				.poll(() => param(lastRequest()!, "min_count"))
				.toBe("2");
			expect(param(lastRequest()!, "top")).toBe("10");
		});

		it("does not mark valid fields invalid", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await expect
				.element(topInput())
				.not.toHaveAttribute("aria-invalid");
			await expect
				.element(minCountInput())
				.not.toHaveAttribute("aria-invalid");
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});
	});

	describe("heatmap (criteria 3 and 4)", () => {
		it("renders the heatmap for the response, with both positions labelled", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			await expect
				.element(cell("PERSON and ORG: 12"))
				.toBeInTheDocument();
			await expect
				.element(cell("ORG and PERSON: 12"))
				.toBeInTheDocument();
			expect(document.body.textContent).not.toContain(EMPTY_TEXT);
			expect(document.body.textContent).not.toContain(ERROR_TEXT);
		});

		it("renders the response for the latest request", async () => {
			responder = (url) =>
				param(url, "by") === "type"
					? json({
							rows: [{ item_a: "LOC", item_b: "ORG", count: 4 }],
						})
					: defaultResponder();
			await renderExplorer();
			await waitForHeatmap();
			await bySelect().selectOptions("type");
			await expect.element(cell("LOC and ORG: 4")).toBeInTheDocument();
			await expect
				.element(cell("PERSON and ORG: 12"))
				.not.toBeInTheDocument();
		});
	});

	describe("loading, empty and error states (criterion 6)", () => {
		it("shows a spinner while the request is pending", async () => {
			responder = () => new Promise<Response>(() => {});
			await renderExplorer();
			await waitForFirstRequest();
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.toBeVisible();
		});

		it("hides the spinner once data arrives", async () => {
			await renderExplorer();
			await waitForHeatmap();
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.not.toBeInTheDocument();
		});

		it("shows the empty-state message when there are no rows", async () => {
			responder = () => json({ rows: [] });
			await renderExplorer();
			await expect.element(page.getByText(EMPTY_TEXT)).toBeVisible();
			expect(
				page.getByLabelText(/^.+ and .+: \d+$/).elements(),
			).toHaveLength(0);
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.not.toBeInTheDocument();
		});

		it("shows a generic error and not the response body when the request fails", async () => {
			responder = () =>
				json({ detail: SECRET, reason: SECRET, code: 500 }, 500);
			const { container } = await renderExplorer();
			await waitForFirstRequest();
			const alert = page.getByRole("alert");
			await expect.element(alert).toHaveTextContent(ERROR_TEXT);
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.not.toBeInTheDocument();
			expect(container.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(EMPTY_TEXT);
		});

		it("shows the generic error for a 404 and a 422 too", async () => {
			responder = (url) =>
				param(url, "by") === "type"
					? json({ detail: SECRET, code: 422 }, 422)
					: json({ detail: SECRET, code: 404 }, 404);
			await renderExplorer();
			await waitForFirstRequest();
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(ERROR_TEXT);
			await bySelect().selectOptions("type");
			await expect.poll(() => param(lastRequest()!, "by")).toBe("type");
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(ERROR_TEXT);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error for a plain-text failure", async () => {
			responder = () =>
				new Response(`upstream ${SECRET}`, {
					status: 502,
					headers: { "Content-Type": "text/plain" },
				});
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error for a network failure", async () => {
			responder = () => Promise.reject(new TypeError(SECRET));
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
		});
	});
});

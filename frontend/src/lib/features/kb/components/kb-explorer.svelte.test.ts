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
import { KbExplorer } from "#lib/features/kb/index.ts";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/kb");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/");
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

const ONTOLOGY_PAYLOAD = {
	paths: [
		"ALL",
		"ALL.Entity",
		"ALL.Entity.Physical",
		"ALL.Entity.Physical.Person",
		"ALL.Entity.Abstract",
		"ALL.Entity.Abstract.Organization",
	],
	nodes: {
		ALL: {
			id: 1,
			name: "ALL",
			path: "ALL",
			description: "Root",
			color: "RED",
			parent_id: null,
			mappings: [],
		},
		"ALL.Entity": {
			id: 2,
			name: "Entity",
			path: "ALL.Entity",
			description: "Entity",
			color: "BLUE",
			parent_id: 1,
			mappings: [],
		},
		"ALL.Entity.Physical": {
			id: 3,
			name: "Physical",
			path: "ALL.Entity.Physical",
			description: "Physical",
			color: "BLUE",
			parent_id: 2,
			mappings: [],
		},
		"ALL.Entity.Physical.Person": {
			id: 4,
			name: "Person",
			path: "ALL.Entity.Physical.Person",
			description: "Person",
			color: "GREEN",
			parent_id: 3,
			mappings: [],
		},
		"ALL.Entity.Abstract": {
			id: 5,
			name: "Abstract",
			path: "ALL.Entity.Abstract",
			description: "Abstract",
			color: "PURPLE",
			parent_id: 2,
			mappings: [],
		},
		"ALL.Entity.Abstract.Organization": {
			id: 6,
			name: "Organization",
			path: "ALL.Entity.Abstract.Organization",
			description: "Organization",
			color: "AMBER",
			parent_id: 5,
			mappings: [],
		},
	},
};

const SAMPLE_ENTITIES = {
	items: [
		{
			id: 101,
			canonical_name: "Acme Corp",
			ontology_path: "ALL.Entity.Abstract.Organization",
			ontology_name: "Organization",
			color: "AMBER",
			aliases: ["Acme", "ACME Inc."],
			mention_count: 14,
			document_count: 5,
		},
		{
			id: 102,
			canonical_name: "Jane Doe",
			ontology_path: "ALL.Entity.Physical.Person",
			ontology_name: "Person",
			color: "GREEN",
			aliases: ["J. Doe"],
			mention_count: 7,
			document_count: 3,
		},
	],
	total: 2,
	total_pages: 1,
	next_cursor: null,
	previous_cursor: null,
};

type RecordedRequest = {
	method: string;
	path: string;
	searchParams: URLSearchParams;
};

let requests: RecordedRequest[] = [];
let listResponder: (req: RecordedRequest) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function stubFetch() {
	requests = [];
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			const recorded: RecordedRequest = {
				method: request.method,
				path: url.pathname,
				searchParams: url.searchParams,
			};
			requests.push(recorded);
			if (url.pathname.endsWith("/kb/entities")) {
				return listResponder(recorded);
			}
			if (url.pathname.endsWith("/ontology")) {
				return json(ONTOLOGY_PAYLOAD);
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

function userContext(permissions: readonly Permission[]): UserContext {
	return {
		current: {
			id: "user-1",
			name: "Analyst",
			email: "analyst@example.com",
			role: "analyst",
		} as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
}

function renderExplorer(permissions: readonly Permission[] = []) {
	const queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(QueryClientProvider, {
		props: {
			client: queryClient,
			children: KbExplorer as never,
		},
		context: new Map([[USER_CONTEXT_KEY, userContext(permissions)]]),
	});
}

describe("KbExplorer", () => {
	beforeEach(() => {
		vi.mocked(goto).mockClear();
		navState.setUrl("http://localhost/kb");
		listResponder = () => json(SAMPLE_ENTITIES);
		stubFetch();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders KB entities with canonical name, colored ontology badge, aliases, and counts", async () => {
		renderExplorer();

		await expect.element(page.getByText("Acme Corp")).toBeVisible();
		await expect.element(page.getByText("Organization")).toBeVisible();
		await expect.element(page.getByText("Acme, ACME Inc.")).toBeVisible();
		await expect.element(page.getByText("14")).toBeVisible();
		await expect.element(page.getByText("5")).toBeVisible();
		await expect.element(page.getByText("Jane Doe")).toBeVisible();
		await expect.element(page.getByText("2 total")).toBeVisible();
	});

	it("navigates to /kb/{id} when a row is clicked", async () => {
		renderExplorer();

		await expect.element(page.getByText("Acme Corp")).toBeVisible();
		await expect
			.element(page.getByRole("link", { name: "Acme Corp" }))
			.toHaveAttribute("href", "/kb/101");
		await page.getByText("Acme, ACME Inc.").click();

		await expect
			.poll(() => vi.mocked(goto).mock.calls.at(-1)?.[0])
			.toBe("/kb/101");
	});

	it("sends search query param when searching entities", async () => {
		renderExplorer();
		await expect.element(page.getByText("Acme Corp")).toBeVisible();

		const searchInput = page.getByRole("searchbox");
		await searchInput.fill("Acme");

		await expect
			.poll(() =>
				requests.some(
					(r) =>
						r.path.endsWith("/kb/entities") &&
						r.searchParams.get("search") === "Acme",
				),
			)
			.toBe(true);
	});

	it("updates order_by when sort controls are clicked", async () => {
		renderExplorer();
		await expect.element(page.getByText("Acme Corp")).toBeVisible();

		await page.getByRole("button", { name: /canonical name/i }).click();

		await expect
			.poll(() =>
				requests.some(
					(r) =>
						r.path.endsWith("/kb/entities") &&
						r.searchParams.get("order_by") === "canonical_name",
				),
			)
			.toBe(true);

		await page.getByRole("button", { name: /document count/i }).click();

		await expect
			.poll(() =>
				requests.some(
					(r) =>
						r.path.endsWith("/kb/entities") &&
						r.searchParams.get("order_by") === "document_count",
				),
			)
			.toBe(true);
	});

	it("forwards ontology branch filter nodes from URL query params", async () => {
		const encoded = encodeURIComponent(
			JSON.stringify(["ALL.Entity.Physical.Person"]),
		);
		navState.setUrl(`http://localhost/kb?nodes=${encoded}`);
		renderExplorer();

		await expect
			.poll(() =>
				requests.some(
					(r) =>
						r.path.endsWith("/kb/entities") &&
						r.searchParams
							.getAll("nodes")
							.includes("ALL.Entity.Physical.Person"),
				),
			)
			.toBe(true);
	});

	it("renders an empty state when no entities match", async () => {
		listResponder = () =>
			json({
				items: [],
				total: 0,
				total_pages: 0,
				next_cursor: null,
				previous_cursor: null,
			});
		renderExplorer();

		await expect
			.element(page.getByText(/no knowledge base entities/i))
			.toBeVisible();
	});

	it("renders a generic error alert without exposing raw backend errors", async () => {
		listResponder = () => json({ code: 500, reason: SERVER_SECRET }, 500);
		renderExplorer();

		await expect
			.element(page.getByText(/failed to load knowledge base/i))
			.toBeVisible();
		await expect
			.element(page.getByText(SERVER_SECRET))
			.not.toBeInTheDocument();
	});

	it("shows the Rebuild KB button only for users with kb:rebuild permission", async () => {
		renderExplorer(["kb:rebuild"]);
		await expect
			.element(page.getByRole("button", { name: /rebuild kb/i }))
			.toBeVisible();
	});
});

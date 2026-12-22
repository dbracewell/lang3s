import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import {
	Permissions,
	type Permission,
} from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import { KbRebuildButton } from "#lib/features/kb/index.ts";

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
const confirmMock = vi.hoisted(() => vi.fn<() => Promise<boolean>>());

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
}));

vi.mock("#lib/components/confirmation-dialog/index.ts", () => ({
	confirm: confirmMock,
}));

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");
const SERVER_SECRET = "psycopg.errors: kb_entities table locked by pid 9999";

type RecordedRequest = { method: string; path: string };

let requests: RecordedRequest[] = [];
let rebuildResponder: () => Response | Promise<Response>;

function json(body: unknown, status: number): Response {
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
			const { pathname } = new URL(request.url);
			requests.push({ method: request.method, path: pathname });
			if (request.method === "POST" && /\/kb\/rebuild$/.test(pathname)) {
				return rebuildResponder();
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
			name: "Test User",
			email: "test@example.com",
			role: "admin",
		} as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
}

function renderButton(permissions: readonly Permission[]) {
	const queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
	const view = render(QueryClientProvider, {
		props: {
			client: queryClient,
			children: KbRebuildButton as never,
		},
		context: new Map([[USER_CONTEXT_KEY, userContext(permissions)]]),
	});
	return { view, queryClient, invalidateSpy };
}

describe("KbRebuildButton", () => {
	beforeEach(() => {
		toastMock.success.mockReset();
		toastMock.error.mockReset();
		confirmMock.mockReset();
		rebuildResponder = () =>
			json(
				{
					id: 123,
					name: "Knowledge Base Rebuild",
					type_: "kbrebuild",
					status: "waiting",
					user_id: "user-1",
					total: 0,
					completed: 0,
					failed: 0,
					created_at: "2026-01-01T00:00:00",
				},
				202,
			);
		stubFetch();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders the Rebuild KB button when the user has kb:rebuild permission", async () => {
		renderButton(Permissions);
		await expect
			.element(page.getByRole("button", { name: /rebuild kb/i }))
			.toBeVisible();
	});

	it("hides the Rebuild KB button when the user lacks kb:rebuild permission", async () => {
		renderButton(["project:create", "job:list"]);
		await expect
			.element(page.getByRole("button", { name: /rebuild kb/i }))
			.not.toBeInTheDocument();
	});

	it("does not call POST /kb/rebuild when confirmation is cancelled", async () => {
		confirmMock.mockResolvedValueOnce(false);
		renderButton(["kb:rebuild"]);

		await page.getByRole("button", { name: /rebuild kb/i }).click();

		expect(confirmMock).toHaveBeenCalledOnce();
		expect(requests).toHaveLength(0);
	});

	it("calls POST /kb/rebuild on confirm, shows success toast, and invalidates queries", async () => {
		confirmMock.mockResolvedValueOnce(true);
		const { invalidateSpy } = renderButton(["kb:rebuild"]);

		await page.getByRole("button", { name: /rebuild kb/i }).click();

		await expect.poll(() => requests.length).toBe(1);
		expect(requests[0].method).toBe("POST");
		expect(requests[0].path).toMatch(/\/kb\/rebuild$/);
		await expect.poll(() => toastMock.success.mock.calls.length).toBe(1);
		expect(invalidateSpy).toHaveBeenCalled();
	});

	it("surfaces a conflict message on 409 without leaking raw server text", async () => {
		confirmMock.mockResolvedValueOnce(true);
		rebuildResponder = () =>
			json({ code: 409, reason: SERVER_SECRET }, 409);
		renderButton(["kb:rebuild"]);

		await page.getByRole("button", { name: /rebuild kb/i }).click();

		await expect.poll(() => toastMock.error.mock.calls.length).toBe(1);
		const message = String(toastMock.error.mock.calls[0][0]);
		expect(message.toLowerCase()).toContain("already");
		expect(message).not.toContain(SERVER_SECRET);
	});

	it("surfaces a generic error toast on 500 without leaking raw server text", async () => {
		confirmMock.mockResolvedValueOnce(true);
		rebuildResponder = () =>
			json({ code: 500, reason: SERVER_SECRET }, 500);
		renderButton(["kb:rebuild"]);

		await page.getByRole("button", { name: /rebuild kb/i }).click();

		await expect.poll(() => toastMock.error.mock.calls.length).toBe(1);
		const message = String(toastMock.error.mock.calls[0][0]);
		expect(message).not.toContain(SERVER_SECRET);
	});
});

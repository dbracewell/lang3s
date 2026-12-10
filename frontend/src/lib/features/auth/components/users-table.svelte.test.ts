import UsersTable from "#lib/features/auth/components/users-table.svelte";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import { createRawSnippet } from "svelte";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";

// Story 097-users-table-sorting. The admin Users table is a feature component (it imports no remote module);
// the page parses the sort from the URL, calls listUsers and passes the result in as props.
//   criterion 1: the Name, Email, Role and Created headers are sort buttons. An unsorted column sorts ascending
//                (Name, Email, Role) or descending (Created); the sorted column toggles. The sorted column shows
//                an up or down arrow and aria-sort ascending/descending; the others have aria-sort="none".
//   criterion 4: the sort lives in the `sort` and `dir` search params; changing the sort removes `offset` and
//                keeps other params; OffsetPagination page links keep sort and dir.

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/admin/users");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/admin/users");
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

type SortBy = "name" | "email" | "role" | "createdAt";
type Direction = "asc" | "desc";

type ListedUser = {
	id: string;
	name: string;
	email: string;
	emailVerified: boolean;
	image: string | null;
	role: "admin" | "user" | "analyst" | "modeller" | "dataLoader";
	createdAt: Date;
	updatedAt: Date;
};

function makeUsers(count: number): ListedUser[] {
	return Array.from({ length: count }, (_, i) => ({
		id: `u${i + 1}`,
		name: `User ${i + 1}`,
		email: `user${i + 1}@example.com`,
		emailVerified: true,
		image: null,
		role: i === 0 ? "admin" : "analyst",
		createdAt: new Date("2026-01-01T00:00:00Z"),
		updatedAt: new Date("2026-01-01T00:00:00Z"),
	}));
}

const rowActions = createRawSnippet((user: () => ListedUser) => ({
	render: () => `<button type="button">Delete ${user().name}</button>`,
}));

type Options = {
	users?: ListedUser[];
	total?: number;
	offset?: number;
	sortBy?: SortBy;
	sortDirection?: Direction;
};

async function renderTable({
	users = makeUsers(3),
	total = users.length,
	offset = 0,
	sortBy = "createdAt",
	sortDirection = "desc",
}: Options = {}) {
	const result = await render(UsersTable, {
		users,
		total,
		offset,
		sortBy,
		sortDirection,
		rowActions,
	});
	await expect
		.element(page.getByText("User 1", { exact: true }))
		.toBeVisible();
	return result;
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

const COLUMNS = ["Name", "Email", "Role", "Created"] as const;
const LABEL_FOR: Record<SortBy, (typeof COLUMNS)[number]> = {
	name: "Name",
	email: "Email",
	role: "Role",
	createdAt: "Created",
};

beforeEach(() => {
	navState.setUrl("http://localhost/admin/users");
	vi.mocked(goto).mockClear();
});

describe("UsersTable rows", () => {
	it("renders the column headers and one row per user", async () => {
		await renderTable();

		for (const column of COLUMNS) {
			await expect.element(header(column)).toBeVisible();
		}
		for (const n of [1, 2, 3]) {
			await expect
				.element(page.getByText(`user${n}@example.com`))
				.toBeVisible();
		}
		expect(document.querySelectorAll("tbody tr")).toHaveLength(3);
	});

	it("renders the rowActions snippet once per user", async () => {
		await renderTable();

		for (const n of [1, 2, 3]) {
			await expect
				.element(
					page.getByRole("button", {
						name: `Delete User ${n}`,
						exact: true,
					}),
				)
				.toBeVisible();
		}
	});

	it("shows an empty state when there are no users", async () => {
		await render(UsersTable, {
			users: [],
			total: 0,
			offset: 0,
			sortBy: "createdAt",
			sortDirection: "desc",
			rowActions,
		});

		await expect.element(page.getByText("No users found.")).toBeVisible();
	});
});

describe("UsersTable sort headers (criterion 1)", () => {
	it.each(COLUMNS)("the %s header is a button", async (column) => {
		await renderTable();

		await expect
			.element(
				header(column).getByRole("button", {
					name: column,
					exact: true,
				}),
			)
			.toBeVisible();
	});

	it.each([
		["createdAt", "desc"],
		["createdAt", "asc"],
		["name", "asc"],
		["name", "desc"],
		["email", "asc"],
		["role", "desc"],
	] as const)(
		"sortBy %s %s marks only that column as sorted, with the matching arrow",
		async (sortBy, sortDirection) => {
			await renderTable({ sortBy, sortDirection });

			const sorted = LABEL_FOR[sortBy];
			await expect
				.element(header(sorted))
				.toHaveAttribute(
					"aria-sort",
					sortDirection === "asc" ? "ascending" : "descending",
				);
			expect(arrows(sorted)).toEqual({
				up: sortDirection === "asc",
				down: sortDirection === "desc",
			});
			for (const column of COLUMNS.filter((c) => c !== sorted)) {
				await expect
					.element(header(column))
					.toHaveAttribute("aria-sort", "none");
				expect(arrows(column)).toEqual({ up: false, down: false });
			}
		},
	);

	it("follows new sort props on rerender", async () => {
		const { rerender } = await renderTable();

		await rerender({ sortBy: "email", sortDirection: "asc" });

		await expect
			.element(header("Email"))
			.toHaveAttribute("aria-sort", "ascending");
		await expect
			.element(header("Created"))
			.toHaveAttribute("aria-sort", "none");
	});

	it.each([
		["Name", "name"],
		["Email", "email"],
		["Role", "role"],
	])(
		"clicking unsorted %s navigates to sort=%s dir=asc",
		async (label, key) => {
			await renderTable();

			await sortButton(label).click();

			expect(goto).toHaveBeenCalledTimes(1);
			expect(navState.url.pathname).toBe("/admin/users");
			expect(navState.url.searchParams.get("sort")).toBe(key);
			expect(navState.url.searchParams.get("dir")).toBe("asc");
		},
	);

	it("clicking unsorted Created navigates to sort=createdAt dir=desc", async () => {
		navState.setUrl("http://localhost/admin/users?sort=name&dir=asc");
		await renderTable({ sortBy: "name", sortDirection: "asc" });

		await sortButton("Created").click();

		expect(goto).toHaveBeenCalledTimes(1);
		expect(navState.url.searchParams.get("sort")).toBe("createdAt");
		expect(navState.url.searchParams.get("dir")).toBe("desc");
	});

	it("clicking the sorted ascending column toggles it to descending", async () => {
		navState.setUrl("http://localhost/admin/users?sort=name&dir=asc");
		await renderTable({ sortBy: "name", sortDirection: "asc" });

		await sortButton("Name").click();

		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("desc");
	});

	it("clicking the sorted descending column toggles it to ascending", async () => {
		navState.setUrl("http://localhost/admin/users?sort=role&dir=desc");
		await renderTable({ sortBy: "role", sortDirection: "desc" });

		await sortButton("Role").click();

		expect(navState.url.searchParams.get("sort")).toBe("role");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
	});

	it("clicking the default Created column (no params) toggles it to ascending", async () => {
		await renderTable();

		await sortButton("Created").click();

		expect(navState.url.searchParams.get("sort")).toBe("createdAt");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
	});
});

describe("UsersTable URL state (criterion 4)", () => {
	it("changing the sort removes offset and keeps other params", async () => {
		navState.setUrl(
			`http://localhost/admin/users?offset=${PAGE_SIZE}&keep=me&sort=email&dir=asc`,
		);
		await renderTable({
			total: PAGE_SIZE * 3,
			offset: PAGE_SIZE,
			sortBy: "email",
			sortDirection: "asc",
		});

		await sortButton("Role").click();

		expect(goto).toHaveBeenCalledTimes(1);
		const url = navState.url;
		expect(url.pathname).toBe("/admin/users");
		expect(url.searchParams.get("sort")).toBe("role");
		expect(url.searchParams.get("dir")).toBe("asc");
		expect(url.searchParams.has("offset")).toBe(false);
		expect(url.searchParams.get("keep")).toBe("me");
	});

	it("toggling the direction also removes offset", async () => {
		navState.setUrl(
			`http://localhost/admin/users?offset=${2 * PAGE_SIZE}&sort=name&dir=asc`,
		);
		await renderTable({
			total: PAGE_SIZE * 3,
			offset: 2 * PAGE_SIZE,
			sortBy: "name",
			sortDirection: "asc",
		});

		await sortButton("Name").click();

		expect(navState.url.searchParams.get("dir")).toBe("desc");
		expect(navState.url.searchParams.has("offset")).toBe(false);
	});

	it("shows page links when the users need more than one page", async () => {
		await renderTable({ total: PAGE_SIZE + 1 });

		await expect
			.element(page.getByRole("button", { name: "Page 2", exact: true }))
			.toBeVisible();
	});

	it("shows no page links when all users fit on one page", async () => {
		await renderTable({ total: PAGE_SIZE });

		expect(document.querySelector('[data-slot="pagination"]')).toBeNull();
	});

	it("page links set offset and keep sort and dir", async () => {
		navState.setUrl("http://localhost/admin/users?sort=name&dir=asc");
		await renderTable({
			total: PAGE_SIZE * 3,
			sortBy: "name",
			sortDirection: "asc",
		});

		await page.getByRole("button", { name: "Page 2", exact: true }).click();

		await vi.waitFor(() =>
			expect(navState.url.searchParams.get("offset")).toBe(
				String(PAGE_SIZE),
			),
		);
		expect(navState.url.searchParams.get("sort")).toBe("name");
		expect(navState.url.searchParams.get("dir")).toBe("asc");
	});
});

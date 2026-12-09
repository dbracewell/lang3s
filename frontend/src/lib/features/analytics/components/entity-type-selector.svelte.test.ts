import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import EntityTypeSelector from "#lib/features/analytics/components/entity-type-selector.svelte";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const ONTOLOGY_PAYLOAD = {
	paths: [
		"ALL",
		"ALL.Entity",
		"ALL.Entity.Physical",
		"ALL.Entity.Physical.Person",
		"ALL.Entity.Abstract",
		"ALL.Entity.Abstract.Social_And_Collective",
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
			properties: {},
		},
		"ALL.Entity": {
			id: 2,
			name: "Entity",
			path: "ALL.Entity",
			description: "Entities",
			color: "BLUE",
			parent_id: 1,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Physical": {
			id: 3,
			name: "Physical",
			path: "ALL.Entity.Physical",
			description: "Physical entities",
			color: "GREEN",
			parent_id: 2,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Physical.Person": {
			id: 4,
			name: "Person",
			path: "ALL.Entity.Physical.Person",
			description: "People",
			color: "PURPLE",
			parent_id: 3,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Abstract": {
			id: 5,
			name: "Abstract",
			path: "ALL.Entity.Abstract",
			description: "Abstract entities",
			color: "YELLOW",
			parent_id: 2,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Abstract.Social_And_Collective": {
			id: 6,
			name: "Social_And_Collective",
			path: "ALL.Entity.Abstract.Social_And_Collective",
			description: "Social and collective entities",
			color: "ORANGE",
			parent_id: 5,
			mappings: [],
			properties: {},
		},
	},
};

function stubOntologyFetch() {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = input instanceof Request ? input.url : String(input);
			const { pathname } = new URL(url);
			if (pathname.endsWith("/ontology")) {
				return new Response(
					JSON.stringify(structuredClone(ONTOLOGY_PAYLOAD)),
					{
						status: 200,
						headers: { "Content-Type": "application/json" },
					},
				);
			}
			return new Response(JSON.stringify({ detail: "Not found" }), {
				status: 404,
				headers: { "Content-Type": "application/json" },
			});
		}),
	);
}

let queryClient: QueryClient;

async function renderSelector(nodes: string[]) {
	const onSelect = vi.fn();
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	await render(
		EntityTypeSelector,
		{
			props: {
				nodes,
				onSelect,
			},
		},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	return { onSelect };
}

describe("EntityTypeSelector", () => {
	beforeEach(() => {
		stubOntologyFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	it("is closed by default and does not rotate the chevron", async () => {
		await renderSelector([
			"ALL.Entity.Physical",
			"ALL.Entity.Abstract.Social_And_Collective",
		]);

		const typeButton = page.getByRole("button", { name: "Type" });
		await expect.element(typeButton).toBeVisible();
		await expect
			.element(page.getByText("Selected Entity Types"))
			.not.toBeInTheDocument();

		const chevron = typeButton.element().querySelector("svg");
		expect(chevron).not.toBeNull();
		expect(chevron?.getAttribute("class") ?? "").not.toContain("rotate-90");
	});

	it("toggles open/close, rotates chevron, and renders leaf names for selected nodes", async () => {
		await renderSelector([
			"ALL.Entity.Physical",
			"ALL.Entity.Abstract.Social_And_Collective",
		]);

		const typeButton = page.getByRole("button", { name: "Type" });
		await typeButton.click();

		await expect
			.element(page.getByText("Selected Entity Types"))
			.toBeVisible();
		await expect.element(page.getByText("Physical")).toBeVisible();
		await expect
			.element(page.getByText("Social_And_Collective"))
			.toBeVisible();
		await expect
			.element(page.getByRole("button", { name: "Select..." }))
			.toBeVisible();

		const chevron = typeButton.element().querySelector("svg");
		expect(chevron?.getAttribute("class") ?? "").toContain("rotate-90");

		await typeButton.click();
		await expect
			.element(page.getByText("Selected Entity Types"))
			.not.toBeInTheDocument();
		const closedChevron = typeButton.element().querySelector("svg");
		expect(closedChevron?.getAttribute("class") ?? "").not.toContain(
			"rotate-90",
		);
	});

	it("renders empty selected list when nodes is empty", async () => {
		await renderSelector([]);

		await page.getByRole("button", { name: "Type" }).click();
		await expect
			.element(page.getByText("Selected Entity Types"))
			.toBeVisible();
		await expect
			.element(page.getByRole("button", { name: "Select..." }))
			.toBeVisible();
		await expect
			.element(page.getByText("Physical"))
			.not.toBeInTheDocument();
	});

	it("opens OntologySelectorDialog rooted at ALL.Entity and forwards updated selection", async () => {
		const { onSelect } = await renderSelector(["ALL.Entity.Physical"]);

		await page.getByRole("button", { name: "Type" }).click();
		await page.getByRole("button", { name: "Select..." }).click();

		const dialog = page.getByRole("dialog");
		await expect.element(dialog.getByText("Physical")).toBeVisible();
		await expect.element(dialog.getByText("Abstract")).toBeVisible();

		// Section 1 checkboxes: 0 Select All, 1 Abstract, 2 Physical
		const checkboxes = dialog.getByRole("checkbox");
		await expect.element(checkboxes.nth(1)).not.toBeChecked();
		await expect.element(checkboxes.nth(2)).toBeChecked();

		await checkboxes.nth(1).click();
		await expect.element(checkboxes.nth(1)).toBeChecked();

		await dialog
			.getByRole("button", { name: "Select", exact: true })
			.click();
		expect(onSelect).toHaveBeenCalledWith([
			"ALL.Entity.Physical",
			"ALL.Entity.Abstract",
		]);
	});
});

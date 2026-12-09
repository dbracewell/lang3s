import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import OntologySelectorDialog from "#lib/components/ontology-selector/ontology-selector-dialog.svelte";

// `#lib/api.ts` reads the backend URL from SvelteKit's env module, which is not available in browser tests.
vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

// `#lib/api.ts` asks better-auth for a JWT before every request; keep that offline.
vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

type Node = {
	id: number;
	name: string;
	path: string;
	description: string;
	color: string;
	parent_id: number | null;
	mappings: { id?: number | null; mapping: string }[];
	properties: Record<string, unknown>;
};

const ONTOLOGY_NODES: Record<string, Node> = {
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
	"ALL.Entity.Org": {
		id: 3,
		name: "Org",
		path: "ALL.Entity.Org",
		description: "Organizations",
		color: "GREEN",
		parent_id: 2,
		mappings: [],
		properties: {},
	},
	"ALL.Entity.Per": {
		id: 4,
		name: "Per",
		path: "ALL.Entity.Per",
		description: "Short prefix",
		color: "YELLOW",
		parent_id: 2,
		mappings: [],
		properties: {},
	},
	"ALL.Entity.Person": {
		id: 5,
		name: "Person",
		path: "ALL.Entity.Person",
		description: "People",
		color: "PURPLE",
		parent_id: 2,
		mappings: [],
		properties: {},
	},
	"ALL.Entity.Person.Actor": {
		id: 6,
		name: "Actor",
		path: "ALL.Entity.Person.Actor",
		description: "Actors",
		color: "ORANGE",
		parent_id: 5,
		mappings: [],
		properties: {},
	},
};

function stubOntologyFetch() {
	const payload = {
		paths: Object.keys(OntologyNodes()),
		nodes: OntologyNodes(),
	};
	const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
		const url = input instanceof Request ? input.url : String(input);
		const { pathname } = new URL(url);
		if (pathname.endsWith("/ontology")) {
			return new Response(JSON.stringify(payload), {
				status: 200,
				headers: { "Content-Type": "application/json" },
			});
		}
		return new Response(JSON.stringify({ detail: "Not found" }), {
			status: 404,
			headers: { "Content-Type": "application/json" },
		});
	});
	vi.stubGlobal("fetch", fetchMock);
}

function OntologyNodes() {
	return structuredClone(ONTOLOGY_NODES);
}

async function renderSelectorDialog(defaultCheckedNodes: string[]) {
	const onSelect = vi.fn();
	const queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	await render(
		OntologySelectorDialog,
		{
			props: {
				open: true,
				rootNode: "ALL.Entity",
				defaultCheckedNodes,
				onSelect,
			},
		},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	await expect.element(page.getByText("Org")).toBeVisible();
	return { onSelect };
}

describe("OntologySelectorDialog selection with rootNode checked", () => {
	beforeEach(() => {
		stubOntologyFetch();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("enables top-level checkboxes when defaultCheckedNodes contains rootNode and expands on uncheck", async () => {
		const { onSelect } = await renderSelectorDialog(["ALL.Entity"]);

		const checkboxes = page.getByRole("checkbox");
		// 0: Select All, 1: Org, 2: Per, 3: Person
		await expect.element(checkboxes.nth(0)).toBeEnabled();
		await expect.element(checkboxes.nth(0)).toBeChecked();
		await expect.element(checkboxes.nth(1)).toBeEnabled();
		await expect.element(checkboxes.nth(1)).toBeChecked();
		await expect.element(checkboxes.nth(2)).toBeEnabled();
		await expect.element(checkboxes.nth(2)).toBeChecked();
		await expect.element(checkboxes.nth(3)).toBeEnabled();
		await expect.element(checkboxes.nth(3)).toBeChecked();

		await checkboxes.nth(3).click();
		await expect.element(checkboxes.nth(3)).not.toBeChecked();
		await expect.element(checkboxes.nth(0)).not.toBeChecked();
		await expect.element(checkboxes.nth(1)).toBeChecked();
		await expect.element(checkboxes.nth(2)).toBeChecked();

		await page.getByRole("button", { name: "Select", exact: true }).click();
		expect(onSelect).toHaveBeenCalledWith([
			"ALL.Entity.Org",
			"ALL.Entity.Per",
		]);
	});

	it("unchecks all via Select All and allows picking a single item afterward", async () => {
		const { onSelect } = await renderSelectorDialog(["ALL.Entity"]);

		const checkboxes = page.getByRole("checkbox");
		await checkboxes.nth(0).click();
		await expect.element(checkboxes.nth(0)).not.toBeChecked();
		await expect.element(checkboxes.nth(1)).not.toBeChecked();
		await expect.element(checkboxes.nth(2)).not.toBeChecked();
		await expect.element(checkboxes.nth(3)).not.toBeChecked();

		await checkboxes.nth(2).click();
		await expect.element(checkboxes.nth(2)).toBeChecked();
		// Sibling prefix ALL.Entity.Person must remain unchecked
		await expect.element(checkboxes.nth(3)).not.toBeChecked();

		await page.getByRole("button", { name: "Select", exact: true }).click();
		expect(onSelect).toHaveBeenCalledWith(["ALL.Entity.Per"]);
	});

	it("does not treat sibling prefix ALL.Entity.Per as ancestor of ALL.Entity.Person", async () => {
		await renderSelectorDialog(["ALL.Entity.Per"]);

		const checkboxes = page.getByRole("checkbox");
		await expect.element(checkboxes.nth(2)).toBeChecked();
		await expect.element(checkboxes.nth(3)).not.toBeChecked();

		// Drill into Person -> Actor; Actor must remain enabled and unchecked
		await page.getByRole("button", { name: "Person" }).click();
		await expect.element(page.getByText("Actor")).toBeVisible();
		const updatedCheckboxes = page.getByRole("checkbox");
		// Section 1: 0 Select All, 1 Org, 2 Per, 3 Person; Section 2: 4 Select All, 5 Actor
		await expect.element(updatedCheckboxes.nth(5)).toBeEnabled();
		await expect.element(updatedCheckboxes.nth(5)).not.toBeChecked();
	});
});

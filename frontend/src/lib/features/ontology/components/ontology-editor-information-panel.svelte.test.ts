import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import OntologyEditor from "#lib/features/ontology/components/ontology-editor.svelte";

// Story 029-ontology-update-concept, frontend half.
//   criterion 3: `ontology-editor-information-panel.svelte` calls the regenerated API client
//                (PATCH /ontology/concepts/{id}) instead of `features/ontology/stubs.ts`. After a save and a page
//                reload, the panel shows the saved values.
//   criterion 4: a failed save shows an error toast and leaves the form values in place.
//   criterion 6: frontend tests cover the success and failure paths of the panel.
//   criterion 2 (via the panel): only the concept's own properties are editable, new properties carry no
//                `definedBy`, and number/boolean values are sent as real JSON types.
//
// The panel is rendered through the real `OntologyEditor`, so the `useOntology` context comes from the real
// `OntologySelector.Provider` (GET /ontology). `fetch` is stubbed so the real generated client runs; a tiny fake
// backend applies each PATCH, so a refetch (or a fresh render, standing in for a page reload) shows what was saved.

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
}));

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

// The panel mirrors the selected node into `?path=` with a shallow `goto`; there is no SvelteKit router here.
vi.mock("$app/navigation", () => ({
	goto: vi.fn(async () => {}),
}));

vi.mock("$app/state", () => ({
	page: {
		url: new URL(
			"http://localhost/system/ontology/editor?path=ALL.Entity.Person",
		),
		state: {},
		shallow: undefined,
	},
}));

type RecordedRequest = {
	method: string;
	path: string;
	body: unknown;
};

type Mapping = { id?: number | null; mapping: string };
type Property = {
	value: string | boolean | number | string[];
	dataType: "string" | "boolean" | "number" | "metadata";
	inherit?: boolean;
	display?: boolean;
	definedBy?: string | null;
};
type Node = {
	id: number;
	name: string;
	path: string;
	description: string;
	color: string;
	parent_id: number | null;
	mappings: Mapping[];
	properties: Record<string, Property>;
};

const CONCEPT_ID = 7;
const CONCEPT_PATH = "ALL.Entity.Person";
const PARENT_PATH = "ALL.Entity";
const GENERIC_ERROR = "Failed to update ontology";

const INHERITED_PROPERTY: Property = {
	value: "thing",
	dataType: "string",
	inherit: true,
	display: false,
	definedBy: PARENT_PATH,
};

function initialNodes(): Record<string, Node> {
	return {
		ALL: {
			id: 1,
			name: "ALL",
			path: "ALL",
			description: "ALL",
			color: "RED",
			parent_id: null,
			mappings: [],
			properties: {},
		},
		[PARENT_PATH]: {
			id: 2,
			name: "Entity",
			path: PARENT_PATH,
			description: "Things",
			color: "BLUE",
			parent_id: 1,
			mappings: [],
			properties: { category: { ...INHERITED_PROPERTY } },
		},
		[CONCEPT_PATH]: {
			id: CONCEPT_ID,
			name: "Person",
			path: CONCEPT_PATH,
			description: "A person",
			color: "BLUE",
			parent_id: 2,
			mappings: [{ id: 11, mapping: "ner:person" }],
			properties: {
				gender: {
					value: "any",
					dataType: "string",
					inherit: true,
					display: false,
					definedBy: CONCEPT_PATH,
				},
				category: { ...INHERITED_PROPERTY },
			},
		},
	};
}

let serverNodes: Record<string, Node>;
let requests: RecordedRequest[] = [];
let updateResponder: (
	body: Record<string, unknown>,
) => Response | Promise<Response>;
let runningCountResponder: () => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function ontologyPayload() {
	return {
		paths: Object.keys(serverNodes),
		nodes: structuredClone(serverNodes),
	};
}

/** Mirrors the backend's `_value_matches`: a property value must match its `dataType`, or the PATCH is a 422. */
function valueMatches(p: Property): boolean {
	switch (p.dataType) {
		case "string":
			return typeof p.value === "string";
		case "boolean":
			return typeof p.value === "boolean";
		case "number":
			return typeof p.value === "number" && Number.isFinite(p.value);
		case "metadata":
			return (
				typeof p.value === "string" ||
				(Array.isArray(p.value) &&
					p.value.every((v) => typeof v === "string"))
			);
		default:
			return false;
	}
}

/** The backend's mapping normalisation: lower-case, and trim each side of the first `:`. */
function normaliseMapping(mapping: string): string {
	const lowered = mapping.trim().toLowerCase();
	const at = lowered.indexOf(":");
	return `${lowered.slice(0, at).trim()}:${lowered.slice(at + 1).trim()}`;
}

/**
 * What the real backend does on a PATCH: validate, then apply only the supplied fields.
 *
 * Properties: a property is the concept's own only when `definedBy` is absent/null or the concept's path; anything
 * else (including `""`) is treated as inherited and dropped, so a client that sends `definedBy: ""` for a new row
 * loses it here. Own properties are stored without `definedBy`, and GET /ontology reports them with
 * `definedBy` = the concept's path, as the real ontology build does.
 */
function applyUpdate(body: Record<string, unknown>): Response {
	const node = serverNodes[CONCEPT_PATH]!;
	if ("properties" in body) {
		const props = Object.values(
			body.properties as Record<string, Property>,
		);
		if (!props.every(valueMatches)) {
			return json({ detail: "Invalid input", code: 422 }, 422);
		}
	}
	if ("color" in body) node.color = body.color as string;
	if ("mapping" in body) {
		node.mappings = (body.mapping as string[]).map((mapping, i) => ({
			id: 100 + i,
			mapping: normaliseMapping(mapping),
		}));
	}
	if ("properties" in body) {
		const own = Object.fromEntries(
			Object.entries(body.properties as Record<string, Property>)
				.filter(
					([, p]) =>
						p.definedBy === undefined ||
						p.definedBy === null ||
						p.definedBy === CONCEPT_PATH,
				)
				.map(([k, p]) => [
					k,
					{
						value: p.value,
						dataType: p.dataType,
						inherit: p.inherit ?? false,
						display: p.display ?? false,
						definedBy: CONCEPT_PATH,
					},
				]),
		);
		node.properties = { ...own, category: { ...INHERITED_PROPERTY } };
	}
	return json(structuredClone(node));
}

const isUpdatePath = (pathname: string) =>
	new RegExp(`/ontology/concepts/${CONCEPT_ID}$`).test(pathname);
const isRunningCountPath = (pathname: string) =>
	/\/jobs?\/running\/analyticsupdate$/.test(pathname);

function stubFetch() {
	requests = [];
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const { pathname } = new URL(request.url);
			const text = await request.clone().text();
			const body = text ? JSON.parse(text) : undefined;
			requests.push({ method: request.method, path: pathname, body });

			if (request.method === "GET" && pathname.endsWith("/ontology")) {
				return json(ontologyPayload());
			}
			if (request.method === "GET" && isRunningCountPath(pathname)) {
				return runningCountResponder();
			}
			if (request.method === "PATCH" && isUpdatePath(pathname)) {
				return updateResponder(body as Record<string, unknown>);
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

const updateRequests = () =>
	requests.filter((r) => r.method === "PATCH" && isUpdatePath(r.path));
const ontologyGets = () =>
	requests.filter((r) => r.method === "GET" && r.path.endsWith("/ontology"));
const runningCountGets = () =>
	requests.filter((r) => r.method === "GET" && isRunningCountPath(r.path));

const firstArgs = (mock: ReturnType<typeof vi.fn>) =>
	mock.mock.calls.map((call) => call[0]);

let queryClient: QueryClient;
let unmountCurrent: (() => PromiseLike<void>) | undefined;

async function renderPanel() {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
	const screen = await render(
		OntologyEditor,
		{ props: { selectedNode: CONCEPT_PATH } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	unmountCurrent = screen.unmount;
	// The information panel only renders once the ontology has loaded.
	await expect
		.element(page.getByRole("button", { name: "Edit properties" }))
		.toBeVisible();
	return { invalidateSpy };
}

/** Stand-in for a page reload: throw away the component tree and the query cache, then render again. */
async function reloadPanel() {
	await unmountCurrent?.();
	queryClient.clear();
	return renderPanel();
}

const dialog = () => page.getByRole("dialog");

async function saveColor(color: string) {
	await page
		.getByRole("button", { name: "Choose visualization color" })
		.click();
	await expect.element(dialog()).toBeVisible();
	await dialog().getByRole("button", { name: color, exact: true }).click();
	await dialog().getByRole("button", { name: "Save", exact: true }).click();
}

async function saveNewProperty(name: string, value: string) {
	await page.getByRole("button", { name: "Edit properties" }).click();
	await expect.element(dialog()).toBeVisible();
	await dialog().getByRole("button", { name: "Add Row" }).click();
	await dialog().getByPlaceholder("Property Name").last().fill(name);
	await dialog().getByLabelText("Value").last().fill(value);
	await dialog().getByRole("button", { name: "Save", exact: true }).click();
}

async function saveNewMapping(type: string, value: string) {
	await page
		.getByRole("button", { name: "Edit annotation mappings" })
		.click();
	await expect.element(dialog()).toBeVisible();
	await dialog().getByRole("button", { name: "Add Mapping" }).click();
	await dialog().getByPlaceholder("Annotation Type").last().fill(type);
	await dialog().getByPlaceholder("Annotation Value").last().fill(value);
	await dialog().getByRole("button", { name: "Save", exact: true }).click();
}

/** Give a stray request or toast time to happen before asserting that none did. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 100));

beforeEach(async () => {
	// The editor shows the information panel only from the `sm` breakpoint up.
	await page.viewport(1280, 900);
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	serverNodes = initialNodes();
	updateResponder = (body) => applyUpdate(body);
	runningCountResponder = () => json(0);
	stubFetch();
});

afterEach(() => {
	queryClient?.clear();
	unmountCurrent = undefined;
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

// --------------------------------------------------------------------------------------------------------------------
// Success paths (criteria 3, 6)
// --------------------------------------------------------------------------------------------------------------------

describe("information panel saves through the API client (criteria 3, 6)", () => {
	it("criterion 3: picking a color sends one PATCH /ontology/concepts/{id} whose body is only the color", async () => {
		await renderPanel();
		await saveColor("TEAL");

		await vi.waitFor(() => expect(updateRequests()).toHaveLength(1));
		expect(updateRequests()[0]!.body).toEqual({ color: "TEAL" });
	});

	it("criterion 3: a successful color save toasts, invalidates, closes the dialog and shows the saved color", async () => {
		const { invalidateSpy } = await renderPanel();
		const getsBefore = ontologyGets().length;
		await saveColor("TEAL");

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(toastMock.error).not.toHaveBeenCalled();
		await vi.waitFor(() => expect(invalidateSpy).toHaveBeenCalled());
		await expect.element(dialog()).not.toBeInTheDocument();
		// The invalidation refetches the ontology, so the panel shows what the server saved.
		await vi.waitFor(() =>
			expect(ontologyGets().length).toBeGreaterThan(getsBefore),
		);
		await expect
			.element(page.getByText("TEAL", { exact: true }))
			.toBeVisible();
	});

	it("criterion 3: saving properties sends one PATCH whose body is only the properties", async () => {
		await renderPanel();
		await saveNewProperty("flag", "hello");

		await vi.waitFor(() => expect(updateRequests()).toHaveLength(1));
		const body = updateRequests()[0]!.body as Record<string, unknown>;
		expect(Object.keys(body)).toEqual(["properties"]);
		const properties = body.properties as Record<string, Property>;
		expect(properties.flag).toMatchObject({
			value: "hello",
			dataType: "string",
		});
		expect(properties.gender).toMatchObject({
			value: "any",
			dataType: "string",
		});
	});

	it("criterion 3: a successful property save toasts, invalidates, closes the dialog and shows the saved property", async () => {
		const { invalidateSpy } = await renderPanel();
		await saveNewProperty("flag", "hello");

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(toastMock.error).not.toHaveBeenCalled();
		await vi.waitFor(() => expect(invalidateSpy).toHaveBeenCalled());
		await expect.element(dialog()).not.toBeInTheDocument();
		await expect
			.element(page.getByRole("rowheader", { name: "flag" }))
			.toBeVisible();
	});

	it("criterion 3: saving mappings sends one PATCH whose body is only the full mapping list", async () => {
		await renderPanel();
		await saveNewMapping("spacy", "PERSON");

		await vi.waitFor(() => expect(updateRequests()).toHaveLength(1));
		expect(updateRequests()[0]!.body).toEqual({
			mapping: ["ner:person", "spacy:PERSON"],
		});
	});

	it("criterion 3: a successful mapping save toasts, invalidates, closes the dialog and shows the saved mapping", async () => {
		const { invalidateSpy } = await renderPanel();
		await saveNewMapping("spacy", "PERSON");

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(toastMock.error).not.toHaveBeenCalled();
		await vi.waitFor(() => expect(invalidateSpy).toHaveBeenCalled());
		await expect.element(dialog()).not.toBeInTheDocument();
		await expect
			.element(page.getByRole("rowheader", { name: "spacy" }))
			.toBeVisible();
	});

	it("criterion 3: after a save and a page reload, the panel shows the saved values", async () => {
		await renderPanel();
		await saveColor("TEAL");
		await vi.waitFor(() =>
			expect(toastMock.success).toHaveBeenCalledTimes(1),
		);
		await saveNewMapping("spacy", "PERSON");
		await vi.waitFor(() =>
			expect(toastMock.success).toHaveBeenCalledTimes(2),
		);
		expect(updateRequests()).toHaveLength(2);
		await saveNewProperty("flag", "hello");
		await vi.waitFor(() =>
			expect(toastMock.success).toHaveBeenCalledTimes(3),
		);
		expect(updateRequests()).toHaveLength(3);

		await reloadPanel();

		await expect
			.element(page.getByRole("rowheader", { name: "flag" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("cell", { name: "hello", exact: true }))
			.toBeVisible();
		await expect
			.element(page.getByRole("rowheader", { name: "gender" }))
			.toBeVisible();

		await expect
			.element(page.getByText("TEAL", { exact: true }))
			.toBeVisible();
		await expect
			.element(page.getByRole("rowheader", { name: "spacy" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("rowheader", { name: "ner" }))
			.toBeVisible();
	});
});

// --------------------------------------------------------------------------------------------------------------------
// Failure paths (criteria 4, 6)
// --------------------------------------------------------------------------------------------------------------------

const FAILURES: Array<[string, () => Response | Promise<Response>]> = [
	[
		"a JSON 409",
		() =>
			json(
				{ detail: "Mapping is used by another concept", code: 409 },
				409,
			),
	],
	["a JSON 422", () => json({ detail: "Invalid input", code: 422 }, 422)],
	[
		"a JSON 500",
		() => json({ detail: "Internal Server Error", code: 500 }, 500),
	],
	[
		"a plain-text 500",
		() =>
			new Response("Internal Server Error", {
				status: 500,
				headers: { "Content-Type": "text/plain" },
			}),
	],
	[
		"a network error",
		() => {
			throw new TypeError("Failed to fetch");
		},
	],
];

async function expectFailedSave(
	invalidateSpy: ReturnType<typeof vi.spyOn>,
	message: string | RegExp,
) {
	await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
	expect(updateRequests()).toHaveLength(1);
	if (typeof message === "string") {
		expect(firstArgs(toastMock.error)).toEqual([message]);
	} else {
		expect(firstArgs(toastMock.error)).toContainEqual(
			expect.stringMatching(message),
		);
	}
	await settle();
	expect(toastMock.success).not.toHaveBeenCalled();
	expect(invalidateSpy).not.toHaveBeenCalled();
	await expect.element(dialog()).toBeVisible();
}

describe("information panel color save failures (criteria 4, 6)", () => {
	it.each(FAILURES)(
		"criterion 4: %s shows an error toast and keeps the dialog open with the picked color selected",
		async (_label, responder) => {
			updateResponder = responder;
			const { invalidateSpy } = await renderPanel();
			await saveColor("TEAL");

			await expectFailedSave(invalidateSpy, GENERIC_ERROR);

			// The picked color is still selected: saving again sends it again.
			updateResponder = (body) => applyUpdate(body);
			await dialog()
				.getByRole("button", { name: "Save", exact: true })
				.click();
			await vi.waitFor(() => expect(updateRequests()).toHaveLength(2));
			expect(updateRequests()[1]!.body).toEqual({ color: "TEAL" });
		},
	);
});

describe("information panel property save failures (criteria 4, 6)", () => {
	it.each(FAILURES)(
		"criterion 4: %s shows an error toast and keeps the dialog open with the edited properties",
		async (_label, responder) => {
			updateResponder = responder;
			const { invalidateSpy } = await renderPanel();
			await saveNewProperty("flag", "hello");

			await expectFailedSave(invalidateSpy, GENERIC_ERROR);

			await expect
				.element(dialog().getByPlaceholder("Property Name").last())
				.toHaveValue("flag");
			await expect
				.element(dialog().getByLabelText("Value").last())
				.toHaveValue("hello");
		},
	);
});

describe("information panel mapping save failures (criteria 4, 6)", () => {
	it("criterion 4: a 409 on a mapping save says the mapping is used by another concept", async () => {
		updateResponder = () =>
			json(
				{ detail: "Mapping is used by another concept", code: 409 },
				409,
			);
		const { invalidateSpy } = await renderPanel();
		await saveNewMapping("spacy", "PERSON");

		await expectFailedSave(invalidateSpy, /another concept/i);
		expect(firstArgs(toastMock.error)).not.toContain(GENERIC_ERROR);
		await expect
			.element(dialog().getByPlaceholder("Annotation Type").last())
			.toHaveValue("spacy");
		await expect
			.element(dialog().getByPlaceholder("Annotation Value").last())
			.toHaveValue("PERSON");
	});

	it.each(FAILURES.filter(([label]) => label !== "a JSON 409"))(
		"criterion 4: %s shows 'Failed to update ontology' and keeps the dialog open with the edited mappings",
		async (_label, responder) => {
			updateResponder = responder;
			const { invalidateSpy } = await renderPanel();
			await saveNewMapping("spacy", "PERSON");

			await expectFailedSave(invalidateSpy, GENERIC_ERROR);

			await expect
				.element(dialog().getByPlaceholder("Annotation Type").last())
				.toHaveValue("spacy");
			await expect
				.element(dialog().getByPlaceholder("Annotation Value").last())
				.toHaveValue("PERSON");
		},
	);
});

// --------------------------------------------------------------------------------------------------------------------
// Publish button and the running analytics-update count (criterion 3: the panel no longer uses the stubs)
// --------------------------------------------------------------------------------------------------------------------

const publishButton = () =>
	page.getByRole("button", { name: "Publish changes to analytics" });

describe("information panel publish button (criterion 3)", () => {
	it("criterion 3: the running count comes from GET /job/running/analyticsupdate and a count above 0 disables publishing", async () => {
		runningCountResponder = () => json(2);
		await renderPanel();

		await vi.waitFor(() =>
			expect(runningCountGets().length).toBeGreaterThan(0),
		);
		await expect.element(publishButton()).toBeDisabled();
	});

	it("criterion 3: a running count of 0 leaves publishing enabled", async () => {
		runningCountResponder = () => json(0);
		await renderPanel();

		await vi.waitFor(() =>
			expect(runningCountGets().length).toBeGreaterThan(0),
		);
		await expect.element(publishButton()).toBeEnabled();
	});

	it("criterion 3: a failed running-count request (403) is treated as 0, so publishing stays enabled", async () => {
		runningCountResponder = () =>
			json({ detail: "Forbidden", code: 403 }, 403);
		await renderPanel();

		await vi.waitFor(() =>
			expect(runningCountGets().length).toBeGreaterThan(0),
		);
		await settle();
		await expect.element(publishButton()).toBeEnabled();
	});

	it("criterion 3: clicking publish sends no request and disables the button", async () => {
		await renderPanel();
		await vi.waitFor(() =>
			expect(runningCountGets().length).toBeGreaterThan(0),
		);
		await expect.element(publishButton()).toBeEnabled();
		await settle();
		const before = requests.length;

		await publishButton().click();

		await expect.element(publishButton()).toBeDisabled();
		await settle();
		expect(requests).toHaveLength(before);
		expect(updateRequests()).toHaveLength(0);
	});
});

// --------------------------------------------------------------------------------------------------------------------
// Review fixes: own properties only, typed values, targeted refetch, toast after refetch (criteria 2, 3)
// --------------------------------------------------------------------------------------------------------------------

const DATA_TYPE_LABELS = {
	string: "String",
	boolean: "Boolean",
	number: "Number",
	metadata: "Metadata",
} as const;

async function saveNewTypedProperty(
	name: string,
	value: string,
	dataType: keyof typeof DATA_TYPE_LABELS,
) {
	await page.getByRole("button", { name: "Edit properties" }).click();
	await expect.element(dialog()).toBeVisible();
	await dialog().getByRole("button", { name: "Add Row" }).click();
	await dialog().getByPlaceholder("Property Name").last().fill(name);
	await dialog().getByLabelText("Value").last().fill(value);
	await dialog().getByLabelText("Data Type").last().click();
	await page
		.getByRole("option", { name: DATA_TYPE_LABELS[dataType], exact: true })
		.click();
	await dialog().getByRole("button", { name: "Save", exact: true }).click();
}

const sentProperties = (index = 0) =>
	(updateRequests()[index]!.body as { properties: Record<string, Property> })
		.properties;

describe("information panel own properties (criterion 2)", () => {
	it("criterion 2: the property dialog offers only own properties; the inherited one stays in the panel table", async () => {
		await renderPanel();

		// The panel table shows both the own and the inherited property.
		await expect
			.element(page.getByRole("rowheader", { name: "gender" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("rowheader", { name: "category" }))
			.toBeVisible();

		await page.getByRole("button", { name: "Edit properties" }).click();
		await expect.element(dialog()).toBeVisible();
		const names = dialog()
			.getByPlaceholder("Property Name")
			.elements()
			.map((el) => (el as HTMLInputElement).value);
		expect(names).toEqual(["gender"]);
	});

	it("criterion 2: saving properties sends only own properties and never an empty definedBy", async () => {
		await renderPanel();
		await saveNewProperty("flag", "hello");

		await vi.waitFor(() => expect(updateRequests()).toHaveLength(1));
		const properties = sentProperties();
		expect(Object.keys(properties).sort()).toEqual(["flag", "gender"]);
		expect(properties).not.toHaveProperty("category");
		for (const prop of Object.values(properties)) {
			expect(prop.definedBy).not.toBe("");
		}
		expect(properties.flag!.definedBy ?? undefined).toBeUndefined();

		// The inherited property is still shown after the save.
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		await expect
			.element(page.getByRole("rowheader", { name: "category" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("rowheader", { name: "flag" }))
			.toBeVisible();
	});
});

describe("information panel typed property values (criterion 2)", () => {
	it("criterion 2: a number property is sent as a JSON number and shown after the save", async () => {
		await renderPanel();
		await saveNewTypedProperty("count", "42", "number");

		await vi.waitFor(() => expect(updateRequests()).toHaveLength(1));
		expect(sentProperties().count).toMatchObject({
			value: 42,
			dataType: "number",
		});
		expect(typeof sentProperties().count!.value).toBe("number");
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(toastMock.error).not.toHaveBeenCalled();
		await expect
			.element(page.getByRole("rowheader", { name: "count" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("cell", { name: "42", exact: true }))
			.toBeVisible();
	});

	it("criterion 2: a boolean property is sent as a JSON boolean and shown after the save", async () => {
		await renderPanel();
		await saveNewTypedProperty("active", "true", "boolean");

		await vi.waitFor(() => expect(updateRequests()).toHaveLength(1));
		expect(sentProperties().active).toMatchObject({
			value: true,
			dataType: "boolean",
		});
		expect(typeof sentProperties().active!.value).toBe("boolean");
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(toastMock.error).not.toHaveBeenCalled();
		await expect
			.element(page.getByRole("rowheader", { name: "active" }))
			.toBeVisible();
	});
});

describe("information panel refetch after a save (criterion 3)", () => {
	it("criterion 3: a successful save refetches the ontology but not the running analytics-update count", async () => {
		await renderPanel();
		await vi.waitFor(() =>
			expect(runningCountGets().length).toBeGreaterThan(0),
		);
		await settle();
		const ontologyBefore = ontologyGets().length;
		const runningBefore = runningCountGets().length;

		await saveColor("TEAL");
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		await vi.waitFor(() =>
			expect(ontologyGets().length).toBeGreaterThan(ontologyBefore),
		);
		await settle();

		expect(runningCountGets()).toHaveLength(runningBefore);
	});

	it("criterion 3: after publishing, a concept save keeps the Publish button disabled", async () => {
		await renderPanel();
		await vi.waitFor(() =>
			expect(runningCountGets().length).toBeGreaterThan(0),
		);
		await expect.element(publishButton()).toBeEnabled();
		await publishButton().click();
		await expect.element(publishButton()).toBeDisabled();

		await saveColor("TEAL");
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		await expect.element(dialog()).not.toBeInTheDocument();
		await settle();

		await expect.element(publishButton()).toBeDisabled();
	});

	it("criterion 3: the success toast is shown only after the ontology has been refetched", async () => {
		await renderPanel();
		await settle();
		const ontologyBefore = ontologyGets().length;
		const getsAtToast: number[] = [];
		toastMock.success.mockImplementation(() => {
			getsAtToast.push(ontologyGets().length);
		});

		await saveColor("TEAL");
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());

		expect(getsAtToast).toHaveLength(1);
		expect(getsAtToast[0]).toBeGreaterThan(ontologyBefore);
	});
});

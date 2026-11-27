import { afterEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import type { OntologyProperty } from "#lib/clients/core/types.gen.ts";
import AddPropertyDialog from "#lib/features/ontology/components/add-property-dialog.svelte";

// Story 029-ontology-update-concept.
//   criterion 2: the backend rejects a property whose value does not match its `dataType` with 422, and treats a
//                property with a `definedBy` other than the concept's own path as inherited. So the dialog never
//                sends `definedBy: ""`, and it coerces the typed value to the selected `dataType` before saving.
//   criterion 4: a failed save leaves the form values in place: when `onSelect` returns a Promise, the dialog
//                closes and resets only once it resolves, and stays open with the edited rows when it rejects.

type OnSelect = (
	value: Record<string, OntologyProperty>,
) => void | Promise<void>;

const DEFAULTS: Record<string, OntologyProperty> = {
	gender: { value: "any", dataType: "string", inherit: true, display: false },
};

const dialog = () => page.getByRole("dialog");

async function renderDialog(onSelect: OnSelect) {
	await render(AddPropertyDialog, {
		props: { title: "Properties", defaultValues: DEFAULTS, onSelect },
	});
}

async function openDialog() {
	await page.getByRole("button", { name: "Edit properties" }).click();
	await expect.element(dialog()).toBeVisible();
}

async function addProperty(name: string, value: string) {
	await dialog().getByRole("button", { name: "Add Row" }).click();
	await dialog().getByPlaceholder("Property Name").last().fill(name);
	await dialog().getByLabelText("Value").last().fill(value);
}

async function save() {
	await dialog().getByRole("button", { name: "Save", exact: true }).click();
}

function deferred() {
	let resolve!: () => void;
	const promise = new Promise<void>((res) => {
		resolve = res;
	});
	return { promise, resolve };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

afterEach(() => {
	vi.restoreAllMocks();
});

describe("AddPropertyDialog save (criterion 4)", () => {
	it("criterion 4: a plain void onSelect still closes the dialog with the edited properties", async () => {
		const onSelect = vi.fn<OnSelect>();
		await renderDialog(onSelect);
		await openDialog();
		await addProperty("flag", "hello");
		await save();

		expect(onSelect).toHaveBeenCalledTimes(1);
		const sent = onSelect.mock.calls[0]![0];
		expect(sent.flag).toMatchObject({ value: "hello", dataType: "string" });
		expect(sent.gender).toMatchObject({ value: "any", dataType: "string" });
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: the dialog stays open until the onSelect Promise resolves, then closes and resets", async () => {
		const pending = deferred();
		const onSelect = vi.fn<OnSelect>(() => pending.promise);
		await renderDialog(onSelect);
		await openDialog();
		await addProperty("flag", "hello");
		await save();

		expect(onSelect).toHaveBeenCalledTimes(1);
		await settle();
		await expect.element(dialog()).toBeVisible();
		await expect
			.element(dialog().getByPlaceholder("Property Name").last())
			.toHaveValue("flag");

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();

		// Reopening shows the defaults again, not the row that was just saved.
		await openDialog();
		await expect
			.element(dialog().getByPlaceholder("Property Name"))
			.toHaveValue("gender");
	});

	it("criterion 4: a rejected onSelect keeps the dialog open with the edited rows", async () => {
		const onSelect = vi
			.fn<OnSelect>()
			.mockRejectedValueOnce(new Error("save failed"));
		await renderDialog(onSelect);
		await openDialog();
		await addProperty("flag", "hello");
		await save();

		await vi.waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
		await settle();
		await expect.element(dialog()).toBeVisible();
		await expect
			.element(dialog().getByPlaceholder("Property Name").first())
			.toHaveValue("gender");
		await expect
			.element(dialog().getByPlaceholder("Property Name").last())
			.toHaveValue("flag");
		await expect
			.element(dialog().getByLabelText("Value").last())
			.toHaveValue("hello");
	});
});

const DATA_TYPE_LABELS = {
	string: "String",
	boolean: "Boolean",
	number: "Number",
	metadata: "Metadata",
} as const;

type DataType = keyof typeof DATA_TYPE_LABELS;

async function chooseDataType(dataType: DataType) {
	await dialog().getByLabelText("Data Type").last().click();
	await page
		.getByRole("option", { name: DATA_TYPE_LABELS[dataType], exact: true })
		.click();
}

async function addTypedProperty(
	name: string,
	value: string,
	dataType: DataType,
) {
	await addProperty(name, value);
	await chooseDataType(dataType);
}

const theForm = () =>
	dialog().element().querySelector("form") as HTMLFormElement;

describe("AddPropertyDialog definedBy (criterion 2)", () => {
	it("criterion 2: a newly added property is sent without a definedBy, never an empty string", async () => {
		const onSelect = vi.fn<OnSelect>();
		await renderDialog(onSelect);
		await openDialog();
		await addProperty("flag", "hello");
		await save();

		expect(onSelect).toHaveBeenCalledTimes(1);
		const sent = onSelect.mock.calls[0]![0];
		expect(sent.flag!.definedBy).not.toBe("");
		expect(sent.flag!.definedBy).toBeUndefined();
	});

	it("criterion 2: an existing own property with no definedBy is still sent without one", async () => {
		const onSelect = vi.fn<OnSelect>();
		await renderDialog(onSelect);
		await openDialog();
		await save();

		expect(onSelect).toHaveBeenCalledTimes(1);
		const sent = onSelect.mock.calls[0]![0];
		expect(sent.gender).toMatchObject({ value: "any", dataType: "string" });
		expect(sent.gender!.definedBy).not.toBe("");
		expect(sent.gender!.definedBy).toBeUndefined();
	});
});

describe("AddPropertyDialog value coercion by dataType (criterion 2)", () => {
	it.each([
		["42", 42],
		["3.5", 3.5],
		["0", 0],
		["-7", -7],
	])(
		"criterion 2: a number property typed as %j is sent as the number %d",
		async (typed, expected) => {
			const onSelect = vi.fn<OnSelect>();
			await renderDialog(onSelect);
			await openDialog();
			await addTypedProperty("count", typed, "number");
			await save();

			await vi.waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
			const sent = onSelect.mock.calls[0]![0];
			expect(sent.count!.dataType).toBe("number");
			expect(typeof sent.count!.value).toBe("number");
			expect(sent.count!.value).toBe(expected);
			await expect.element(dialog()).not.toBeInTheDocument();
		},
	);

	it.each([
		["true", true],
		["false", false],
		["TRUE", true],
		["False", false],
	])(
		"criterion 2: a boolean property typed as %j is sent as the boolean %s",
		async (typed, expected) => {
			const onSelect = vi.fn<OnSelect>();
			await renderDialog(onSelect);
			await openDialog();
			await addTypedProperty("flag", typed, "boolean");
			await save();

			await vi.waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
			const sent = onSelect.mock.calls[0]![0];
			expect(sent.flag!.dataType).toBe("boolean");
			expect(typeof sent.flag!.value).toBe("boolean");
			expect(sent.flag!.value).toBe(expected);
			await expect.element(dialog()).not.toBeInTheDocument();
		},
	);

	it("criterion 2: a string property stays a string even when it looks like a number", async () => {
		const onSelect = vi.fn<OnSelect>();
		await renderDialog(onSelect);
		await openDialog();
		await addTypedProperty("code", "42", "string");
		await save();

		await vi.waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
		const sent = onSelect.mock.calls[0]![0];
		expect(sent.code).toMatchObject({ value: "42", dataType: "string" });
		expect(sent.gender).toMatchObject({ value: "any", dataType: "string" });
	});

	it.each([
		["number", "abc"],
		["number", ""],
		["boolean", "maybe"],
		["boolean", "1"],
	] as const)(
		"criterion 2: a %s property typed as %j shows a field error, does not save and stays open",
		async (dataType, typed) => {
			const onSelect = vi.fn<OnSelect>();
			await renderDialog(onSelect);
			await openDialog();
			await addTypedProperty("bad", typed, dataType);
			await save();

			await expect
				.element(dialog().getByRole("alert"), { timeout: 2000 })
				.toBeVisible();
			await settle();
			expect(onSelect).not.toHaveBeenCalled();
			await expect.element(dialog()).toBeVisible();
			await expect
				.element(dialog().getByPlaceholder("Property Name").last())
				.toHaveValue("bad");
		},
	);
});

describe("AddPropertyDialog while a save is pending (criterion 4)", () => {
	it("criterion 4: Escape and the close button do not close the dialog while the save is pending; it closes once it resolves", async () => {
		const pending = deferred();
		const onSelect = vi.fn<OnSelect>(() => pending.promise);
		await renderDialog(onSelect);
		await openDialog();
		await addProperty("flag", "hello");
		await save();
		expect(onSelect).toHaveBeenCalledTimes(1);

		await userEvent.keyboard("{Escape}");
		await settle();
		await expect.element(dialog(), { timeout: 2000 }).toBeVisible();

		const close = dialog().getByRole("button", { name: "Close" }).query();
		(close as HTMLElement | null)?.click();
		await settle();
		await expect.element(dialog(), { timeout: 2000 }).toBeVisible();
		await expect
			.element(dialog().getByPlaceholder("Property Name").last())
			.toHaveValue("flag");

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: a second submit while the save is pending does not call onSelect again", async () => {
		const pending = deferred();
		const onSelect = vi.fn<OnSelect>(() => pending.promise);
		await renderDialog(onSelect);
		await openDialog();
		await addProperty("flag", "hello");
		await save();
		expect(onSelect).toHaveBeenCalledTimes(1);

		theForm().requestSubmit();
		theForm().requestSubmit();
		await settle();
		expect(onSelect).toHaveBeenCalledTimes(1);

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
		expect(onSelect).toHaveBeenCalledTimes(1);
	});
});

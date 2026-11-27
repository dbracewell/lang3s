import { afterEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import AnnotationTypeValueFormDialog from "#lib/features/ontology/components/annotation-type-value-form-dialog.svelte";

// Story 029-ontology-update-concept.
//   criterion 4: a failed save leaves the form values in place: when `onSelectAction` returns a Promise, the dialog
//                closes and resets only once it resolves, and stays open with the edited rows when it rejects.

type OnSelectAction = (mappings: string[]) => void | Promise<void>;

const DEFAULTS = ["ner:person"];

const dialog = () => page.getByRole("dialog");

async function renderDialog(onSelectAction: OnSelectAction) {
	await render(AnnotationTypeValueFormDialog, {
		props: { title: "Mappings", defaultValues: DEFAULTS, onSelectAction },
	});
}

async function openDialog() {
	await page
		.getByRole("button", { name: "Edit annotation mappings" })
		.click();
	await expect.element(dialog()).toBeVisible();
}

async function addMapping(type: string, value: string) {
	await dialog().getByRole("button", { name: "Add Mapping" }).click();
	await dialog().getByPlaceholder("Annotation Type").last().fill(type);
	await dialog().getByPlaceholder("Annotation Value").last().fill(value);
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

describe("AnnotationTypeValueFormDialog save (criterion 4)", () => {
	it("criterion 4: a plain void onSelectAction still closes the dialog with the full mapping list", async () => {
		const onSelectAction = vi.fn<OnSelectAction>();
		await renderDialog(onSelectAction);
		await openDialog();
		await addMapping("spacy", "PERSON");
		await save();

		expect(onSelectAction).toHaveBeenCalledWith([
			"ner:person",
			"spacy:PERSON",
		]);
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: the dialog stays open until the onSelectAction Promise resolves, then closes and resets", async () => {
		const pending = deferred();
		const onSelectAction = vi.fn<OnSelectAction>(() => pending.promise);
		await renderDialog(onSelectAction);
		await openDialog();
		await addMapping("spacy", "PERSON");
		await save();

		expect(onSelectAction).toHaveBeenCalledTimes(1);
		await settle();
		await expect.element(dialog()).toBeVisible();
		await expect
			.element(dialog().getByPlaceholder("Annotation Type").last())
			.toHaveValue("spacy");

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();

		// Reopening shows the defaults again, not the row that was just saved.
		await openDialog();
		await expect
			.element(dialog().getByPlaceholder("Annotation Type"))
			.toHaveValue("ner");
	});

	it("criterion 4: a rejected onSelectAction keeps the dialog open with the edited rows", async () => {
		const onSelectAction = vi
			.fn<OnSelectAction>()
			.mockRejectedValueOnce(new Error("save failed"));
		await renderDialog(onSelectAction);
		await openDialog();
		await addMapping("spacy", "PERSON");
		await save();

		await vi.waitFor(() => expect(onSelectAction).toHaveBeenCalledTimes(1));
		await settle();
		await expect.element(dialog()).toBeVisible();
		await expect
			.element(dialog().getByPlaceholder("Annotation Type").first())
			.toHaveValue("ner");
		await expect
			.element(dialog().getByPlaceholder("Annotation Type").last())
			.toHaveValue("spacy");
		await expect
			.element(dialog().getByPlaceholder("Annotation Value").last())
			.toHaveValue("PERSON");
	});
});

const theForm = () =>
	dialog().element().querySelector("form") as HTMLFormElement;

describe("AnnotationTypeValueFormDialog while a save is pending (criterion 4)", () => {
	it("criterion 4: Escape and the close button do not close the dialog while the save is pending; it closes once it resolves", async () => {
		const pending = deferred();
		const onSelectAction = vi.fn<OnSelectAction>(() => pending.promise);
		await renderDialog(onSelectAction);
		await openDialog();
		await addMapping("spacy", "PERSON");
		await save();
		expect(onSelectAction).toHaveBeenCalledTimes(1);

		await userEvent.keyboard("{Escape}");
		await settle();
		await expect.element(dialog(), { timeout: 2000 }).toBeVisible();

		const close = dialog().getByRole("button", { name: "Close" }).query();
		(close as HTMLElement | null)?.click();
		await settle();
		await expect.element(dialog(), { timeout: 2000 }).toBeVisible();
		await expect
			.element(dialog().getByPlaceholder("Annotation Type").last())
			.toHaveValue("spacy");

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: a second submit while the save is pending does not call onSelectAction again", async () => {
		const pending = deferred();
		const onSelectAction = vi.fn<OnSelectAction>(() => pending.promise);
		await renderDialog(onSelectAction);
		await openDialog();
		await addMapping("spacy", "PERSON");
		await save();
		expect(onSelectAction).toHaveBeenCalledTimes(1);

		theForm().requestSubmit();
		theForm().requestSubmit();
		await settle();
		expect(onSelectAction).toHaveBeenCalledTimes(1);

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
		expect(onSelectAction).toHaveBeenCalledTimes(1);
	});
});

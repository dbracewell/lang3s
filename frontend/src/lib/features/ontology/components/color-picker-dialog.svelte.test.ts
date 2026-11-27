import { afterEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import ColorPickerDialog from "#lib/features/ontology/components/color-picker-dialog.svelte";

// Story 029-ontology-update-concept.
//   criterion 2: the backend rejects any color outside `lang3s.core.constants.COLOR_NAMES` with 422, so the picker
//                must only offer those colors (`SKY` is a frontend-only alias in `AnnotationColors`).
//   criterion 4: a failed save leaves the form values in place: when `onSelect` returns a Promise, the dialog
//                closes only once it resolves and stays open, with the picked color selected, when it rejects.

// Copied from backend/packages/core/src/lang3s/core/constants.py (`COLOR_NAMES`).
const BACKEND_COLOR_NAMES = [
	"BLUE",
	"RED",
	"GREEN",
	"YELLOW",
	"GRAY",
	"INDIGO",
	"PURPLE",
	"SLATE",
	"PINK",
	"LIME",
	"SKYBLUE",
	"AMBER",
	"ORANGE",
	"CYAN",
	"EMERALD",
	"FUCHSIA",
	"TEAL",
	"ROSE",
	"STONE",
];

const dialog = () => page.getByRole("dialog");

async function renderPicker(
	onSelect: (color: string) => void | Promise<void>,
	defaultColor = "BLUE",
) {
	await render(ColorPickerDialog, {
		props: { title: "Pick a color", defaultColor, onSelect },
	});
	await page
		.getByRole("button", { name: "Choose visualization color" })
		.click();
	await expect.element(dialog()).toBeVisible();
}

function offeredColors(): string[] {
	const root = dialog().element();
	return Array.from(root.querySelectorAll("button"))
		.map((b) => b.textContent?.trim() ?? "")
		.filter((text) => text !== "" && text !== "Save" && text !== "Close");
}

async function pick(color: string) {
	await dialog().getByRole("button", { name: color, exact: true }).click();
}

async function save() {
	await dialog().getByRole("button", { name: "Save", exact: true }).click();
}

function deferred() {
	let resolve!: () => void;
	let reject!: (reason?: unknown) => void;
	const promise = new Promise<void>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

afterEach(() => {
	vi.restoreAllMocks();
});

describe("ColorPickerDialog options (criterion 2)", () => {
	it("criterion 2: offers exactly the backend COLOR_NAMES", async () => {
		await renderPicker(vi.fn());

		const offered = offeredColors();
		expect([...offered].sort()).toEqual([...BACKEND_COLOR_NAMES].sort());
		expect(offered).toHaveLength(BACKEND_COLOR_NAMES.length);
	});

	it("criterion 2: does not offer the SKY alias but does offer SKYBLUE", async () => {
		await renderPicker(vi.fn());

		expect(offeredColors()).not.toContain("SKY");
		expect(offeredColors()).toContain("SKYBLUE");
		await expect
			.element(dialog().getByRole("button", { name: "SKY", exact: true }))
			.not.toBeInTheDocument();
	});
});

describe("ColorPickerDialog save (criterion 4)", () => {
	it("criterion 4: a plain void onSelect still closes the dialog", async () => {
		const onSelect = vi.fn();
		await renderPicker(onSelect);
		await pick("TEAL");
		await save();

		expect(onSelect).toHaveBeenCalledWith("TEAL");
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: the dialog stays open until the onSelect Promise resolves, then closes", async () => {
		const pending = deferred();
		const onSelect = vi.fn(() => pending.promise);
		await renderPicker(onSelect);
		await pick("TEAL");
		await save();

		expect(onSelect).toHaveBeenCalledWith("TEAL");
		await settle();
		await expect.element(dialog()).toBeVisible();

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: a rejected onSelect keeps the dialog open with the picked color still selected", async () => {
		const onSelect = vi
			.fn<(color: string) => Promise<void>>()
			.mockRejectedValueOnce(new Error("save failed"))
			.mockResolvedValueOnce(undefined);
		await renderPicker(onSelect);
		await pick("TEAL");
		await save();

		await vi.waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
		await settle();
		await expect.element(dialog()).toBeVisible();

		// Saving again sends the same color, so the pick survived the failure.
		await save();
		await vi.waitFor(() => expect(onSelect).toHaveBeenCalledTimes(2));
		expect(onSelect).toHaveBeenLastCalledWith("TEAL");
		await expect.element(dialog()).not.toBeInTheDocument();
	});
});

type OnSelect = (color: string) => void | Promise<void>;

const saveButton = () =>
	dialog().getByRole("button", { name: "Save", exact: true });

describe("ColorPickerDialog while a save is pending (criterion 4)", () => {
	it("criterion 4: Escape and the close button do not close the dialog while the save is pending; it closes once it resolves", async () => {
		const pending = deferred();
		const onSelect = vi.fn<OnSelect>(() => pending.promise);
		await renderPicker(onSelect);
		await pick("TEAL");
		await save();
		expect(onSelect).toHaveBeenCalledTimes(1);

		await userEvent.keyboard("{Escape}");
		await settle();
		await expect.element(dialog(), { timeout: 2000 }).toBeVisible();

		const close = dialog().getByRole("button", { name: "Close" }).query();
		(close as HTMLElement | null)?.click();
		await settle();
		await expect.element(dialog(), { timeout: 2000 }).toBeVisible();
		expect(onSelect).toHaveBeenCalledWith("TEAL");

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("criterion 4: a second submit while the save is pending does not call onSelect again", async () => {
		const pending = deferred();
		const onSelect = vi.fn<OnSelect>(() => pending.promise);
		await renderPicker(onSelect);
		await pick("TEAL");
		await save();
		expect(onSelect).toHaveBeenCalledTimes(1);

		// Bypass Playwright's actionability wait: a disabled Save must not save again, and an enabled one must not either.
		const button = saveButton().element() as HTMLButtonElement;
		button.click();
		button.click();
		await userEvent.keyboard("{Enter}");
		await settle();
		expect(onSelect).toHaveBeenCalledTimes(1);

		pending.resolve();
		await expect.element(dialog()).not.toBeInTheDocument();
		expect(onSelect).toHaveBeenCalledTimes(1);
	});
});

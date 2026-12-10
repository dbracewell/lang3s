import { afterEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import JobFilterDialog from "#lib/features/jobs/components/job-filter-dialog.svelte";
import type { JobFilters } from "#lib/features/jobs/schemas.ts";

// Story 095-job-tracker-page, criterion 3: a Filter dialog (Job Name, Status, Clear, Ok) filters the job list.
// `JobFilterDialog` takes the current `filters` and reports the chosen ones through `onApply`; the table turns
// them into server-side query params and resets to page 1 (covered in job-table.svelte.test.ts).

const EMPTY: JobFilters = { name: "", status: null };

async function renderDialog(filters: JobFilters = EMPTY) {
	const onApply = vi.fn<(filters: JobFilters) => void>();
	await render(JobFilterDialog, { props: { filters, onApply } });
	return { onApply };
}

const trigger = () => page.getByRole("button", { name: /Filter/ });
const dialog = () => page.getByRole("dialog");
const nameInput = () => dialog().getByLabelText("Job Name");
const statusSelect = () => dialog().getByLabelText("Status");

async function openDialog() {
	await trigger().click();
	await expect.element(dialog()).toBeVisible();
}

afterEach(() => {
	vi.restoreAllMocks();
});

describe("JobFilterDialog (criterion 3)", () => {
	it("opens a dialog titled Job Tracker Filters with Job Name, Status, Clear and Ok", async () => {
		await renderDialog();
		await openDialog();

		await expect
			.element(dialog().getByText("Job Tracker Filters"))
			.toBeVisible();
		await expect.element(nameInput()).toBeVisible();
		await expect.element(statusSelect()).toBeVisible();
		await expect
			.element(dialog().getByRole("button", { name: "Clear" }))
			.toBeVisible();
		await expect
			.element(dialog().getByRole("button", { name: "Ok" }))
			.toBeVisible();
	});

	it("offers Any plus the five job statuses", async () => {
		await renderDialog();
		await openDialog();

		const select = statusSelect().element() as HTMLSelectElement;
		expect(select.tagName).toBe("SELECT");
		const options = Array.from(select.options).map((o) => o.value);
		expect(options).toEqual([
			"",
			"waiting",
			"running",
			"completed",
			"cancelled",
			"failed",
		]);
		expect(select.options[0]!.textContent?.trim()).toBe("Any");
	});

	it("shows the number of active filters on the trigger", async () => {
		await renderDialog({ name: "corpus", status: "running" });
		await expect.element(trigger()).toHaveAccessibleName(/2/);
	});

	it("counts a single active filter", async () => {
		await renderDialog({ name: "", status: "failed" });
		await expect.element(trigger()).toHaveAccessibleName(/1/);
	});

	it("populates the fields from the current filters when opened", async () => {
		await renderDialog({ name: "corpus", status: "running" });
		await openDialog();

		await expect.element(nameInput()).toHaveValue("corpus");
		await expect.element(statusSelect()).toHaveValue("running");
	});

	it("starts with an empty name and Any status when no filters are set", async () => {
		await renderDialog();
		await openDialog();

		await expect.element(nameInput()).toHaveValue("");
		await expect.element(statusSelect()).toHaveValue("");
	});

	it("Ok applies the trimmed name and chosen status, then closes", async () => {
		const { onApply } = await renderDialog();
		await openDialog();

		await nameInput().fill("  corpus  ");
		await statusSelect().selectOptions("failed");
		await dialog().getByRole("button", { name: "Ok" }).click();

		await vi.waitFor(() => expect(onApply).toHaveBeenCalledTimes(1));
		expect(onApply).toHaveBeenCalledWith({
			name: "corpus",
			status: "failed",
		});
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("Ok sends status null when Any is selected", async () => {
		const { onApply } = await renderDialog({
			name: "corpus",
			status: "running",
		});
		await openDialog();

		await statusSelect().selectOptions("");
		await dialog().getByRole("button", { name: "Ok" }).click();

		await vi.waitFor(() => expect(onApply).toHaveBeenCalledTimes(1));
		expect(onApply).toHaveBeenCalledWith({ name: "corpus", status: null });
	});

	it("Clear applies empty filters and closes", async () => {
		const { onApply } = await renderDialog({
			name: "corpus",
			status: "running",
		});
		await openDialog();

		await dialog().getByRole("button", { name: "Clear" }).click();

		await vi.waitFor(() => expect(onApply).toHaveBeenCalledTimes(1));
		expect(onApply).toHaveBeenCalledWith({ name: "", status: null });
		await expect.element(dialog()).not.toBeInTheDocument();
	});

	it("does not apply anything until Ok or Clear is pressed", async () => {
		const { onApply } = await renderDialog();
		await openDialog();

		await nameInput().fill("corpus");
		await statusSelect().selectOptions("running");

		expect(onApply).not.toHaveBeenCalled();
	});

	it.each([
		[
			"Escape",
			async () => {
				await userEvent.keyboard("{Escape}");
			},
		],
		[
			"the close button",
			async () => {
				await dialog().getByRole("button", { name: "Close" }).click();
			},
		],
	])(
		"closing with %s discards edits and reopening shows the current filters",
		async (_label, close) => {
			const { onApply } = await renderDialog({
				name: "corpus",
				status: "running",
			});
			await openDialog();

			await nameInput().fill("something else");
			await statusSelect().selectOptions("failed");
			await close();
			await expect.element(dialog()).not.toBeInTheDocument();

			await openDialog();
			await expect.element(nameInput()).toHaveValue("corpus");
			await expect.element(statusSelect()).toHaveValue("running");
			expect(onApply).not.toHaveBeenCalled();
		},
	);
});

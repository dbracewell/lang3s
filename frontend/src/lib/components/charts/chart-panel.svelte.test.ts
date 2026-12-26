import { createRawSnippet } from "svelte";
import { describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import ChartPanel from "#lib/components/charts/chart-panel.svelte";

const CHART_TEXT = "The chart";
const EMPTY_TEXT = "No entities yet";
const ERROR_TEXT = "Could not load entities";

const STATUSES = ["loading", "empty", "error", "ready"] as const;

const baseProps = {
	title: "Top entities",
	description: "Most mentioned",
	children: createRawSnippet(() => ({
		render: () => `<p>${CHART_TEXT}</p>`,
	})),
};

/** Names of the states whose content is currently on the page. */
function shownStates(container: Element): string[] {
	const text = container.textContent ?? "";
	return [
		container.querySelector('[data-slot="skeleton"]') && "loading",
		text.includes(EMPTY_TEXT) && "empty",
		text.includes(ERROR_TEXT) && "error",
		text.includes(CHART_TEXT) && "ready",
	].filter((state): state is string => Boolean(state));
}

describe("ChartPanel", () => {
	it.each(STATUSES)(
		"shows the heading text and only the %s state",
		async (status) => {
			const { container } = await render(ChartPanel, {
				...baseProps,
				status,
				emptyMessage: EMPTY_TEXT,
				errorMessage: ERROR_TEXT,
				onRetry: vi.fn(),
			});

			await expect
				.element(page.getByText("Top entities", { exact: true }))
				.toBeVisible();
			await expect
				.element(page.getByText("Most mentioned", { exact: true }))
				.toBeVisible();
			expect(shownStates(container)).toEqual([status]);
			expect(
				page.getByRole("button", { name: "Retry" }).elements(),
			).toHaveLength(status === "error" ? 1 : 0);
		},
	);

	it("replaces the previous state when the status changes", async () => {
		const props = {
			...baseProps,
			emptyMessage: EMPTY_TEXT,
			errorMessage: ERROR_TEXT,
		};
		const { container, rerender } = await render(ChartPanel, {
			...props,
			status: "loading",
		});

		for (const status of ["error", "loading", "ready", "empty"] as const) {
			await rerender({ ...props, status });
			await expect.poll(() => shownStates(container)).toEqual([status]);
		}
	});

	it("calls onRetry once per click on Retry", async () => {
		const onRetry = vi.fn();
		await render(ChartPanel, { ...baseProps, status: "error", onRetry });
		expect(onRetry).not.toHaveBeenCalled();

		await page.getByRole("button", { name: "Retry" }).click();

		expect(onRetry).toHaveBeenCalledTimes(1);
	});

	it.each(["empty", "error"] as const)(
		"has a default message and no Retry button in the %s state without optional props",
		async (status) => {
			const { container } = await render(ChartPanel, {
				...baseProps,
				status,
			});

			const message = (container.textContent ?? "")
				.replace(baseProps.title, "")
				.replace(baseProps.description, "")
				.trim();
			expect(message).not.toBe("");
			expect(message).not.toContain("undefined");
			expect(
				page.getByRole("button", { name: "Retry" }).elements(),
			).toHaveLength(0);
		},
	);

	it("shows markup in the title and description literally", async () => {
		const title = '<img src="x" alt="title">';
		const description = '<img src="x" alt="description">';
		const { container } = await render(ChartPanel, {
			...baseProps,
			title,
			description,
			status: "ready",
		});

		await expect
			.element(page.getByText(title, { exact: true }))
			.toBeVisible();
		await expect
			.element(page.getByText(description, { exact: true }))
			.toBeVisible();
		expect(container.querySelector("img")).toBeNull();
	});
});

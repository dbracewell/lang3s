import { createRawSnippet } from "svelte";
import { describe, expect, it } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import HelpTooltip from "#lib/components/help-tooltip.svelte";

describe("HelpTooltip", () => {
	it("renders trigger with default aria-label and reveals popover content on click", async () => {
		const children = createRawSnippet(() => ({
			render: () => "<p>Helpful explanation text</p>",
		}));

		render(HelpTooltip, { children });

		const icon = page.getByLabelText("More Information");
		await expect.element(icon).toBeVisible();
		await expect
			.element(page.getByText("Helpful explanation text"))
			.not.toBeInTheDocument();

		await icon.click();

		await expect
			.element(page.getByText("Helpful explanation text"))
			.toBeVisible();
	});

	it("supports custom label and class props on the trigger icon", async () => {
		const children = createRawSnippet(() => ({
			render: () => "<span>Custom tip</span>",
		}));

		render(HelpTooltip, {
			label: "Metric details",
			class: "text-primary",
			children,
		});

		const icon = page.getByLabelText("Metric details");
		await expect.element(icon).toBeVisible();
		await expect.element(icon).toHaveClass("text-primary");

		await icon.click();
		await expect.element(page.getByText("Custom tip")).toBeVisible();
	});
});

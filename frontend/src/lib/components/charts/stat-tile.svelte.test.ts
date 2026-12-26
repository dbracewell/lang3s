import { describe, expect, it } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import StatTile from "#lib/components/charts/stat-tile.svelte";

describe("StatTile", () => {
	it.each([
		[0, "0", undefined],
		[999, "999", undefined],
		[1234567, "1,234,567", undefined],
		[12, "12", ""],
	])(
		"shows the label and %d as %s, with no link when href is %j",
		async (value, text, href) => {
			const { container } = await render(StatTile, {
				label: "Documents",
				value,
				href,
			});

			await expect
				.element(page.getByText("Documents", { exact: true }))
				.toBeVisible();
			await expect
				.element(page.getByText(text, { exact: true }))
				.toBeVisible();
			expect(container.querySelector("a")).toBeNull();
			expect(container.textContent).not.toContain("undefined");
		},
	);

	it("shows the secondary text", async () => {
		await render(StatTile, {
			label: "Documents",
			value: 12,
			secondary: "3 added today",
		});

		await expect.element(page.getByText("3 added today")).toBeVisible();
	});

	it("is one link covering the whole tile when given an href", async () => {
		const { container } = await render(StatTile, {
			label: "Documents",
			value: 1234567,
			secondary: "3 added today",
			href: "/documents",
		});

		const link = page.getByRole("link");
		await expect.element(link).toHaveAttribute("href", "/documents");
		await expect.element(link).toHaveAccessibleName(/Documents/);
		await expect.element(link).toHaveAccessibleName(/1,234,567/);
		await expect.element(link).toHaveTextContent("3 added today");
		expect(container.querySelectorAll("a")).toHaveLength(1);
		expect(link.element().textContent?.trim()).toBe(
			container.textContent?.trim(),
		);
	});

	it("shows markup in the label and secondary text literally", async () => {
		const label = '<img src="x" alt="label">';
		const secondary = '<img src="x" alt="secondary">';
		const { container } = await render(StatTile, {
			label,
			value: 1,
			secondary,
		});

		await expect
			.element(page.getByText(label, { exact: true }))
			.toBeVisible();
		await expect
			.element(page.getByText(secondary, { exact: true }))
			.toBeVisible();
		expect(container.querySelector("img")).toBeNull();
	});
});

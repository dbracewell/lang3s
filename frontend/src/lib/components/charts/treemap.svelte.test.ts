import { afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { cdp, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { Treemap, type TreemapNode } from "#lib/components/charts/index.ts";
import { conceptColor } from "#lib/features/common/concept-colors.ts";
import { CONCEPT_COLORS } from "#lib/features/common/constants.ts";

const LIST_LABEL = "Entity types";

// Tailwind is not loaded in component tests. These are its resets for the elements in a cell, and
// the utilities that a chart may use to size itself and to place or hide things.
const TAILWIND_CSS = `
	*, ::before, ::after { box-sizing: border-box; margin: 0; padding: 0; border: 0 solid; }
	ul, ol { list-style: none; }
	a { color: inherit; text-decoration: inherit; }
	button { font: inherit; color: inherit; background-color: transparent; }
	.relative { position: relative; }
	.absolute { position: absolute; }
	.inset-0 { inset: 0; }
	.block { display: block; }
	.flex { display: flex; }
	.w-full { width: 100%; }
	.h-full { height: 100%; }
	.size-full { width: 100%; height: 100%; }
	.h-64 { height: 16rem; }
	.h-72 { height: 18rem; }
	.h-80 { height: 20rem; }
	.h-96 { height: 24rem; }
	.overflow-hidden { overflow: hidden; }
	.whitespace-nowrap { white-space: nowrap; }
	.hidden { display: none; }
	.invisible { visibility: hidden; }
	.sr-only {
		position: absolute; width: 1px; height: 1px; margin: -1px;
		overflow: hidden; clip-path: inset(50%); white-space: nowrap;
	}
`;

// The 500 shades of Tailwind's default theme, by the name used in `--color-<name>-500`.
const TAILWIND_500: Record<string, string> = {
	blue: "oklch(62.3% 0.214 259.815)",
	red: "oklch(63.7% 0.237 25.331)",
	green: "oklch(72.3% 0.219 149.579)",
	yellow: "oklch(79.5% 0.184 86.047)",
	gray: "oklch(55.1% 0.027 264.364)",
	indigo: "oklch(58.5% 0.233 277.117)",
	purple: "oklch(62.7% 0.265 303.9)",
	slate: "oklch(55.4% 0.046 257.417)",
	pink: "oklch(65.6% 0.241 354.308)",
	lime: "oklch(76.8% 0.233 130.85)",
	sky: "oklch(68.5% 0.169 237.323)",
	amber: "oklch(76.9% 0.188 70.08)",
	orange: "oklch(70.5% 0.213 47.604)",
	cyan: "oklch(71.5% 0.143 215.221)",
	emerald: "oklch(69.6% 0.17 162.48)",
	fuchsia: "oklch(66.7% 0.295 322.15)",
	teal: "oklch(70.4% 0.14 182.503)",
	rose: "oklch(64.5% 0.246 16.439)",
	stone: "oklch(55.3% 0.013 58.071)",
};

// The colours in layout.css that a cell without a `color` could reasonably use.
const THEME_CSS = `
	:root {
		${Object.entries(TAILWIND_500)
			.map(([name, value]) => `--color-${name}-500: ${value};`)
			.join("\n")}
		--background: oklch(0.98 0 0);
		--foreground: oklch(0.145 0 0);
		--primary: #1e88e5;
		--muted: oklch(0.97 0 0);
		--muted-foreground: oklch(0.556 0 0);
		--chart-1: oklch(0.646 0.222 41.116);
		--chart-2: oklch(0.6 0.118 184.704);
		--chart-3: oklch(0.398 0.07 227.392);
		--chart-4: oklch(0.828 0.189 84.429);
		--chart-5: oklch(0.769 0.188 70.08);
	}
	.dark {
		--background: #18181b;
		--foreground: #e4e4e7;
		--muted: oklch(0.269 0 0);
		--muted-foreground: oklch(0.708 0 0);
		--chart-1: oklch(0.488 0.243 264.376);
		--chart-2: oklch(0.696 0.17 162.48);
		--chart-3: oklch(0.769 0.188 70.08);
		--chart-4: oklch(0.627 0.265 303.9);
		--chart-5: oklch(0.645 0.246 16.439);
	}
	body { background-color: var(--background); color: var(--foreground); }
`;

/** Nodes below one root without a value of its own. */
function tree(
	...children: (Omit<TreemapNode, "id" | "parentId"> & {
		parentId?: string;
	})[]
): TreemapNode[] {
	return [
		{ id: "root", parentId: null, label: "Entity", value: 0 },
		...children.map((child) => ({
			parentId: "root",
			...child,
			id: child.label,
		})),
	];
}

async function renderTreemap(nodes: TreemapNode[], width = 600) {
	const { container, rerender } = await render(Treemap, {
		nodes,
		label: LIST_LABEL,
	});
	container.style.width = `${width}px`;
	return { container, rerender };
}

const list = () => page.getByRole("list", { name: LIST_LABEL, exact: true });
const cells = () => [
	...document.querySelectorAll<HTMLElement>('[data-slot="treemap-cell"]'),
];

/** The link or button whose accessible name contains both `label` and `count`. */
const control = (role: "link" | "button", label: string, count: string) =>
	list()
		.getByRole(role, { name: label })
		.and(list().getByRole(role, { name: count }));

/** The label element of `cell`, or `undefined` while it is hidden or not there. */
function shownLabel(cell: Element): HTMLElement | undefined {
	const label = cell.querySelector<HTMLElement>(
		'[data-slot="treemap-label"]',
	);
	return label?.checkVisibility({
		visibilityProperty: true,
		opacityProperty: true,
	})
		? label
		: undefined;
}
const shownLabels = () =>
	cells().flatMap((cell) => shownLabel(cell)?.textContent?.trim() ?? []);

/** The shown labels whose text, including any clipped part, leaves its cell. */
function clippedLabels(): string[] {
	return cells().flatMap((cell) => {
		const label = shownLabel(cell);
		if (!label) return [];
		const box = cell.getBoundingClientRect();
		const range = document.createRange();
		range.selectNodeContents(label);
		const fits = [...range.getClientRects()].every(
			(rect) =>
				rect.left >= box.left - 0.5 &&
				rect.right <= box.right + 0.5 &&
				rect.top >= box.top - 0.5 &&
				rect.bottom <= box.bottom + 0.5,
		);
		return fits ? [] : [label.textContent ?? ""];
	});
}

/** Each cell's share of the area that the cells span together, largest first, and that area's width. */
function drawnLayout() {
	const boxes = cells().map((cell) => cell.getBoundingClientRect());
	const span = (start: "left" | "top", end: "right" | "bottom") =>
		Math.max(...boxes.map((box) => box[end])) -
		Math.min(...boxes.map((box) => box[start]));
	const width = span("left", "right");
	const area = width * span("top", "bottom");
	return {
		width: Math.round(width),
		shares: boxes
			.map((box) => Math.round(((box.width * box.height) / area) * 100))
			.sort((a, b) => b - a),
	};
}

const tooltipText = () =>
	document.querySelector('[data-slot="tooltip-content"]')?.textContent ?? "";

/** The `href` of every click during `action`, and whether its default was prevented. */
async function recordOpened(action: () => Promise<void>) {
	const opened: [href: string | null | undefined, prevented: boolean][] = [];
	const onClick = (event: MouseEvent) => {
		const link = (event.target as Element).closest("a");
		opened.push([link?.getAttribute("href"), event.defaultPrevented]);
		// Stop the test page from navigating.
		event.preventDefault();
	};
	window.addEventListener("click", onClick);
	try {
		await action();
	} finally {
		window.removeEventListener("click", onClick);
	}
	return opened;
}

/** Resolves once the browser has handled a real tap on `element`, up to and including its click. */
async function tap(element: Element) {
	// CDP uses the coordinates of the whole page, which shows the tests in an iframe.
	const frame = window.frameElement?.getBoundingClientRect();
	const scale = frame ? frame.width / window.innerWidth : 1;
	const box = element.getBoundingClientRect();
	const x = (frame?.x ?? 0) + (box.x + box.width / 2) * scale;
	const y = (frame?.y ?? 0) + (box.y + box.height / 2) * scale;

	const clicked = new Promise<PointerEvent>((resolve) =>
		window.addEventListener("click", resolve, {
			capture: true,
			once: true,
		}),
	);
	await cdp().send("Input.dispatchTouchEvent", {
		type: "touchStart",
		touchPoints: [{ x, y }],
	});
	await cdp().send("Input.dispatchTouchEvent", {
		type: "touchEnd",
		touchPoints: [],
	});
	const click = await clicked;
	expect(click.pointerType).toBe("touch");
	expect(element.contains(click.target as Node)).toBe(true);
}

const pointerParking = document.createElement("div");

beforeAll(() => {
	const style = document.createElement("style");
	style.textContent = TAILWIND_CSS + THEME_CSS;
	document.head.append(style);
	pointerParking.style.cssText =
		"position: fixed; right: 0; bottom: 0; width: 8px; height: 8px;";
	document.body.append(pointerParking);
});

afterEach(async () => {
	// A pointer left over the next test's chart would open tooltips there.
	await userEvent.hover(pointerParking);
	document.documentElement.classList.remove("dark");
});

describe("Treemap cells", () => {
	it("draws a list item per value, sized by it, and follows its container and nodes", async () => {
		const { container, rerender } = await renderTreemap(
			tree(
				{ label: "Organization", value: 30 },
				{ label: "Company", value: 50, parentId: "Organization" },
				{ label: "Person", value: 20 },
			),
		);

		const shares = [50, 30, 20];
		await expect.poll(drawnLayout).toEqual({ width: 600, shares });
		const items = list().getByRole("listitem").elements();
		expect(new Set(items)).toEqual(new Set(cells()));

		for (const width of [280, 900]) {
			container.style.width = `${width}px`;
			await expect.poll(drawnLayout).toEqual({ width, shares });
		}

		await rerender({
			nodes: tree(
				{ label: "Person", value: 3 },
				{ label: "Place", value: 1 },
			),
			label: LIST_LABEL,
		});
		await expect
			.poll(drawnLayout)
			.toEqual({ width: 900, shares: [75, 25] });
	});

	it("shows an empty list without nodes", async () => {
		await renderTreemap([]);

		await expect.element(list()).toBeInTheDocument();
		expect(cells()).toEqual([]);
	});
});

describe("Treemap labels", () => {
	it("shows labels that fit, and hides the others until their cell is large enough", async () => {
		const { container } = await renderTreemap(
			tree({ label: "Organization", value: 1 }),
		);
		await expect.poll(shownLabels).toEqual(["Organization"]);
		expect(clippedLabels()).toEqual([]);

		container.style.width = "30px";
		await expect.poll(shownLabels).toEqual([]);

		container.style.width = "600px";
		await expect.poll(shownLabels).toEqual(["Organization"]);
	});

	it("never cuts off a label it shows, whatever the cell sizes", async () => {
		const { container } = await renderTreemap(
			tree(
				...Array.from({ length: 30 }, (_, index) => ({
					label: `Social and collective type ${index}`.slice(
						0,
						6 + index,
					),
					value: (30 - index) ** 2,
				})),
			),
		);

		for (const width of [600, 420, 1000]) {
			container.style.width = `${width}px`;
			await expect.poll(() => drawnLayout().width).toBe(width);
			// Some labels fit and some don't, so both outcomes are checked.
			await expect
				.poll(() => {
					const shown = shownLabels().length;
					return shown > 0 && shown < 30 ? clippedLabels() : shown;
				})
				.toEqual([]);
		}
	});

	it.each([
		[
			"a cell too small for its label",
			"Company",
			"1,234",
			["Entity", "Organization"],
		],
		[
			"a parent's own mentions",
			"Organization (general)",
			"2,000,000",
			["Entity"],
		],
	])(
		"names %s and shows its label, parents and count on hover",
		async (_name, label, count, parents) => {
			await renderTreemap(
				tree(
					{ label: "Organization", value: 2_000_000 },
					{ label: "Company", value: 1234, parentId: "Organization" },
				),
			);
			await expect.poll(shownLabels).toEqual(["Organization (general)"]);
			expect(tooltipText()).toBe("");

			await control("button", label, count).hover();

			for (const part of [label, count, ...parents]) {
				await expect.poll(tooltipText).toContain(part);
			}
		},
	);
});

describe("Treemap keyboard use", () => {
	it("tabs through every cell, showing its tooltip, with links only for nodes with an href", async () => {
		const nodes = tree(
			{ label: "Person", value: 4000, href: "/person" },
			{ label: "Place", value: 3000 },
			{ label: "Date", value: 2000, href: "/date" },
			{ label: "Money", value: 1 },
		);
		await renderTreemap(nodes);
		await expect.poll(cells).toHaveLength(4);

		const reached: Record<string, string | null> = {};
		for (let tab = 0; tab < 4; tab++) {
			await userEvent.keyboard("{Tab}");
			const focused = document.activeElement;
			const node = nodes.find(
				({ label, value, href }) =>
					control(
						href ? "link" : "button",
						label,
						value.toLocaleString(),
					).query() === focused,
			);
			expect(node, `Tab ${tab + 1} reached no cell`).toBeDefined();
			reached[node!.label] = focused!.getAttribute("href");
			await expect.poll(tooltipText).toContain(node!.label);
			expect(tooltipText()).toContain(node!.value.toLocaleString());
		}

		expect(reached).toEqual({
			Person: "/person",
			Place: null,
			Date: "/date",
			Money: null,
		});
		expect(list().getByRole("link").elements()).toHaveLength(2);
	});

	it("opens a linked cell with Enter", async () => {
		await renderTreemap(
			tree({ label: "Person", value: 1, href: "/kb?nodes=person" }),
		);
		await expect.element(list().getByRole("link")).toBeVisible();

		const opened = await recordOpened(async () => {
			await userEvent.keyboard("{Tab}");
			await userEvent.keyboard("{Enter}");
		});

		expect(opened).toEqual([["/kb?nodes=person", false]]);
	});
});

describe("Treemap touch use", () => {
	beforeEach(async () => {
		await cdp().send("Emulation.setTouchEmulationEnabled", {
			enabled: true,
		});
	});
	afterEach(async () => {
		await cdp().send("Emulation.setTouchEmulationEnabled", {
			enabled: false,
		});
	});

	// Narrower than the window, because a tap outside the window reaches nothing.
	const CHART_WIDTH = 360;

	/** Long enough for a tooltip that only flashes open, or comes back, to be noticed. */
	const settle = () => new Promise((resolve) => setTimeout(resolve, 400));

	it("shows the tooltip of the tapped cell until a tap elsewhere", async () => {
		await renderTreemap(
			tree(
				{ label: "Company", value: 4321, parentId: "Organization" },
				{ label: "Organization", value: 0 },
				{ label: "Place", value: 3210 },
			),
			CHART_WIDTH,
		);
		const company = control("button", "Company", "4,321");
		const place = control("button", "Place", "3,210");
		await expect.poll(() => drawnLayout().width).toBe(CHART_WIDTH);

		await tap(company.element());
		await expect.poll(tooltipText).toContain("Company");
		await settle();
		for (const part of ["Company", "4,321", "Entity", "Organization"]) {
			expect(tooltipText()).toContain(part);
		}

		await tap(place.element());
		await expect.poll(tooltipText).toContain("Place");
		await settle();
		for (const part of ["Place", "3,210", "Entity"]) {
			expect(tooltipText()).toContain(part);
		}
		expect(
			document.querySelectorAll('[data-slot="tooltip-content"]'),
		).toHaveLength(1);

		await tap(pointerParking);
		await expect.poll(tooltipText).toBe("");
		await settle();
		expect(tooltipText()).toBe("");
	});

	it("follows the link of a tapped cell", async () => {
		await renderTreemap(
			tree({ label: "Person", value: 1, href: "/kb?nodes=person" }),
			CHART_WIDTH,
		);
		const link = control("link", "Person", "1");
		await expect.poll(() => drawnLayout().width).toBe(CHART_WIDTH);

		const opened = await recordOpened(() => tap(link.element()));

		expect(opened).toEqual([["/kb?nodes=person", false]]);
	});
});

describe("Treemap colours", () => {
	it("ignores a color that would add another declaration", async () => {
		await renderTreemap(
			tree(
				{ label: "Default", value: 1 },
				{ label: "Unsafe", value: 1, color: "red; opacity: 0.5" },
			),
		);
		await expect.poll(cells).toHaveLength(2);

		const styles = cells().map((cell) => {
			const { backgroundColor, opacity } = getComputedStyle(cell);
			return { backgroundColor, opacity };
		});
		// The default is --chart-1, not transparent, which an invalid colour would give.
		expect(styles[0]).toEqual({
			backgroundColor: "oklch(0.646 0.222 41.116)",
			opacity: "1",
		});
		expect(styles[1]).toEqual(styles[0]);
	});
});

describe("Treemap label contrast", () => {
	type Rgb = [number, number, number];

	const context = document
		.createElement("canvas")
		.getContext("2d", { willReadFrequently: true })!;

	/** The sRGB colour that results from painting CSS colours over each other, first one lowest. */
	function paint(colors: string[]): Rgb {
		context.clearRect(0, 0, 1, 1);
		for (const color of colors) {
			context.fillStyle = color;
			context.fillRect(0, 0, 1, 1);
		}
		const [red, green, blue] = context.getImageData(0, 0, 1, 1).data;
		return [red, green, blue];
	}

	function luminance(rgb: Rgb): number {
		const [red, green, blue] = rgb.map((channel) => {
			const c = channel / 255;
			return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
		});
		return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
	}

	/** The WCAG 2 contrast ratio. */
	function contrast(a: Rgb, b: Rgb): number {
		const [dark, light] = [luminance(a), luminance(b)].sort(
			(x, y) => x - y,
		);
		return (light + 0.05) / (dark + 0.05);
	}

	const BLACK: Rgb = [0, 0, 0];
	const WHITE: Rgb = [255, 255, 255];

	/** Every shown label that is hard to read, or not in the better one of black and white. */
	function contrastProblems(): string[] {
		return cells().flatMap((cell) => {
			const label = shownLabel(cell);
			if (!label) return [];
			const backgrounds: string[] = [];
			for (
				let element: Element | null = label;
				element;
				element = element.parentElement
			) {
				backgrounds.unshift(getComputedStyle(element).backgroundColor);
			}
			const background = paint(backgrounds);
			const color = paint([
				...backgrounds,
				getComputedStyle(label).color,
			]);
			const ratio = contrast(color, background);
			const best = Math.max(
				contrast(BLACK, background),
				contrast(WHITE, background),
			);
			// The slack covers rounding when black and white contrast almost equally.
			return ratio >= 4.5 && best - ratio < 0.1
				? []
				: [
						`${label.textContent?.trim()}: ${color} on ${background} is ${ratio.toFixed(2)}`,
					];
		});
	}

	it("keeps every label readable in light and dark mode, also when the mode changes", async () => {
		const names = [...CONCEPT_COLORS, "No colour"];
		await renderTreemap(
			tree(
				...CONCEPT_COLORS.map((name) => ({
					label: name,
					value: 1,
					color: conceptColor(name),
				})),
				{ label: "No colour", value: 1 },
			),
			1000,
		);
		await expect
			.poll(() => shownLabels().sort())
			.toEqual([...names].sort());

		// The cells must have their own colours, or the contrast says nothing about them.
		const colorOf = (name: string) => {
			let element: Element | null | undefined = cells()
				.map(shownLabel)
				.find((label) => label?.textContent?.trim() === name);
			while (element && element.getAttribute("role") !== "list") {
				const color = getComputedStyle(element).backgroundColor;
				if (color !== "rgba(0, 0, 0, 0)") return paint([color]);
				element = element.parentElement;
			}
			return null;
		};
		for (const name of CONCEPT_COLORS) {
			const hue = conceptColor(name).slice("var(--color-".length, -5);
			expect(colorOf(name), name).toEqual(paint([TAILWIND_500[hue]]));
		}
		expect(colorOf("No colour")).not.toBeNull();

		await expect.poll(contrastProblems).toEqual([]);
		document.documentElement.classList.add("dark");
		await expect.poll(contrastProblems).toEqual([]);
		document.documentElement.classList.remove("dark");
		await expect.poll(contrastProblems).toEqual([]);
	});
});

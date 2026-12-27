import { afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { cdp, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import {
	Heatmap,
	type HeatmapAxisItem,
	type HeatmapCell,
} from "#lib/components/charts/index.ts";

const LABEL = "Topics and entities";
const EMPTY_LABEL = "Nothing shared";

/** The utilities that take a step of Tailwind's spacing scale, with what they set. */
const SPACING = {
	w: ["width"],
	h: ["height"],
	size: ["width", "height"],
	"min-w": ["min-width"],
	"max-w": ["max-width"],
	"min-h": ["min-height"],
	"max-h": ["max-height"],
	p: ["padding"],
	px: ["padding-inline"],
	py: ["padding-block"],
	gap: ["gap"],
	left: ["left"],
	top: ["top"],
	"scroll-pl": ["scroll-padding-left"],
	"scroll-ml": ["scroll-margin-left"],
};
const spacingRules = Object.entries(SPACING).flatMap(([name, properties]) =>
	Array.from({ length: 97 }, (_, step) => {
		const body = properties.map((item) => `${item}: ${step / 4}rem;`);
		return `.${name}-${step} { ${body.join(" ")} }`;
	}),
);
const COLORS = [
	"background",
	"border",
	"card",
	"chart-1",
	"foreground",
	"muted",
	"muted-foreground",
	"primary",
];
const colorRules = COLORS.map(
	(name) => `
	.bg-${name} { background-color: var(--${name}); }
	.text-${name} { color: var(--${name}); }
	.border-${name} { border-color: var(--${name}); }`,
);

// Tailwind is not loaded in component tests. These are its resets for the elements in a table, the
// theme colours, and the utilities that a chart may use to size, place, scroll, paint or hide things.
const TAILWIND_CSS = `
	*, ::before, ::after { box-sizing: border-box; margin: 0; padding: 0; border: 0 solid; }
	table { border-collapse: collapse; text-indent: 0; border-color: inherit; }
	a { color: inherit; text-decoration: inherit; }
	button { font: inherit; color: inherit; background-color: transparent; }
	:root {
		--background: oklch(0.98 0 0); --foreground: oklch(0.145 0 0);
		--card: oklch(0.985 0 0); --border: oklch(0.871 0.006 286.286);
		--muted: oklch(0.97 0 0); --muted-foreground: oklch(0.556 0 0);
		--primary: #1e88e5; --chart-1: oklch(0.646 0.222 41.116);
	}
	.dark {
		--background: #18181b; --foreground: #e4e4e7;
		--card: oklch(0.205 0 0); --border: #414144;
		--muted: oklch(0.269 0 0); --muted-foreground: oklch(0.708 0 0);
		--chart-1: oklch(0.488 0.243 264.376);
	}
	body { background-color: var(--background); color: var(--foreground); }
	${spacingRules.join("\n")}
	${colorRules.join("\n")}
	.w-full, .size-full { width: 100%; }
	.h-full, .size-full { height: 100%; }
	.w-max { width: max-content; }
	.min-w-full { min-width: 100%; }
	.max-w-full { max-width: 100%; }
	.table-fixed { table-layout: fixed; }
	.border-separate { border-collapse: separate; }
	.border-spacing-0 { border-spacing: 0; }
	.border { border-width: 1px; }
	.border-dashed { border-style: dashed; }
	.relative { position: relative; }
	.absolute { position: absolute; }
	.sticky { position: sticky; }
	.inset-0 { inset: 0; }
	.isolate { isolation: isolate; }
	.z-10 { z-index: 10; }
	.z-20 { z-index: 20; }
	.block { display: block; }
	.inline-block { display: inline-block; }
	.flex { display: flex; }
	.flex-col { flex-direction: column; }
	.items-center { align-items: center; }
	.justify-center { justify-content: center; }
	.overflow-hidden { overflow: hidden; }
	.overflow-auto { overflow: auto; }
	.overflow-x-auto { overflow-x: auto; }
	.whitespace-nowrap { white-space: nowrap; }
	.truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.text-left { text-align: left; }
	.text-xs { font-size: 0.75rem; line-height: 1rem; }
	.pointer-events-none { pointer-events: none; }
	.hidden { display: none; }
	.invisible { visibility: hidden; }
	.sr-only {
		position: absolute; width: 1px; height: 1px; margin: -1px;
		overflow: hidden; clip-path: inset(50%); white-space: nowrap;
	}
`;

type Props = {
	rows: HeatmapAxisItem[];
	columns: HeatmapAxisItem[];
	cells: HeatmapCell[];
};
type Position = [row: number, column: number];

const axis = (...labels: string[]): HeatmapAxisItem[] =>
	labels.map((label) => ({ id: label.toLowerCase(), label }));

// By row: a link, nothing, a value / a value, a link, nothing / nothing, nothing, a link.
const DATA: Props = {
	rows: axis("Trade", "Climate", "Health"),
	columns: axis("Acme", "Berlin", "Clara"),
	cells: [
		{ row: "health", column: "clara", value: 910, href: "/health-clara" },
		{ row: "trade", column: "acme", value: 1234, href: "/trade-acme" },
		{ row: "climate", column: "berlin", value: 56, href: "/climate" },
		{ row: "climate", column: "acme", value: 78 },
		{ row: "trade", column: "clara", value: 3 },
	],
};

// The chart is rendered between two buttons, which are the Tab stops before and after it.
let frame: HTMLElement;
let before: HTMLButtonElement;
let after: HTMLButtonElement;

async function renderHeatmap(data: Props = DATA) {
	const props = { label: LABEL, emptyLabel: EMPTY_LABEL };
	const screen = await render(
		Heatmap,
		{ ...props, ...data },
		{ baseElement: frame },
	);
	return {
		rerender: (next: Props) => screen.rerender({ ...props, ...next }),
	};
}

const table = () => page.getByRole("table", { name: LABEL, exact: true });
/** The controls of the body cells, by row. */
const grid = () =>
	[...frame.querySelectorAll("tr")]
		.map((row) => [
			...row.querySelectorAll<HTMLElement>('[data-slot="heatmap-cell"]'),
		])
		.filter((controls) => controls.length > 0);
const cellAt = ([row, column]: Position) => grid()[row][column];
const isMissing = (control: Element) =>
	control.closest('[data-missing="true"]') !== null;

/** Where the focused cell is, or `null` when the focus is not on a cell. */
function focusedPosition(): Position | null {
	for (const [row, controls] of grid().entries()) {
		const column = controls.indexOf(document.activeElement as HTMLElement);
		if (column >= 0) return [row, column];
	}
	return null;
}

async function press(...keys: string[]) {
	for (const key of keys) await userEvent.keyboard(`{${key}}`);
}

/** Tabs into the chart and moves to `position`, from wherever the chart puts the focus first. */
async function focusCell([row, column]: Position) {
	before.focus();
	await press("Tab");
	expect(focusedPosition(), "Tab reached no cell").not.toBeNull();
	const times = (key: string, count: number) =>
		Array<string>(count).fill(key);
	const controls = grid();
	await press(
		...times("ArrowUp", controls.length),
		...times("ArrowLeft", controls[0].length),
	);
	await press(...times("ArrowDown", row), ...times("ArrowRight", column));
	expect(focusedPosition()).toEqual([row, column]);
}

const tooltips = () => [
	...document.querySelectorAll('[data-slot="tooltip-content"]'),
];
const tooltipText = () => tooltips()[0]?.textContent ?? "";

/** One row with a value, nothing and a link. A tooltip covers cells in other rows, but not in its own. */
const ONE_OF_EACH: Position[] = [
	[1, 0],
	[1, 2],
	[1, 1],
];

/** What a cell of `DATA` must say: its row, its column and its value or that it has none. */
function partsOf([row, column]: Position): [string, string, string] {
	const [rowItem, columnItem] = [DATA.rows[row], DATA.columns[column]];
	const cell = DATA.cells.find(
		(item) => item.row === rowItem.id && item.column === columnItem.id,
	);
	return [
		rowItem.label,
		columnItem.label,
		cell?.value.toLocaleString() ?? EMPTY_LABEL,
	];
}

async function expectTooltipOf(position: Position) {
	for (const part of partsOf(position)) {
		await expect.poll(tooltipText).toContain(part);
	}
	await expect.poll(tooltips).toHaveLength(1);
}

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

/** The box of `element` for CDP, which uses the whole page. That shows the tests in a scaled iframe. */
function pageBox(element: Element) {
	const outer = window.frameElement?.getBoundingClientRect();
	const scale = outer ? outer.width / window.innerWidth : 1;
	const box = element.getBoundingClientRect();
	return {
		x: (outer?.x ?? 0) + box.x * scale,
		y: (outer?.y ?? 0) + box.y * scale,
		width: box.width * scale,
		height: box.height * scale,
	};
}

/** Resolves once the browser has handled a real tap on `element`, up to and including its click. */
async function tap(element: Element) {
	const box = pageBox(element);
	const x = box.x + box.width / 2;
	const y = box.y + box.height / 2;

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

type Color = [number, number, number];
const PICTURE_SIZE = 64;
type Picture = { colors: Color[]; dominant: Color };

/** What the browser paints for `element`. */
async function pictureOf(element: Element): Promise<Picture> {
	const image = new Image();
	// Large enough to be sharp, however small the iframe is shown.
	const { data } = await cdp().send("Page.captureScreenshot", {
		clip: { ...pageBox(element), scale: 8 },
	});
	image.src = `data:image/png;base64,${data}`;
	await image.decode();
	// All pictures get one size, so that they can be compared pixel by pixel.
	const size = PICTURE_SIZE;
	const canvas = document.createElement("canvas");
	[canvas.width, canvas.height] = [size, size];
	const context = canvas.getContext("2d")!;
	context.imageSmoothingEnabled = false;
	context.drawImage(image, 0, 0, size, size);
	const pixels = context.getImageData(0, 0, size, size);
	const colors: Color[] = [];
	const counts = new Map<string, number>();
	for (let index = 0; index < pixels.data.length; index += 4) {
		const [red, green, blue] = pixels.data.slice(index, index + 3);
		colors.push([red, green, blue]);
		const key = `${red},${green},${blue}`;
		counts.set(key, (counts.get(key) ?? 0) + 1);
	}
	const [key] = [...counts].sort((a, b) => b[1] - a[1])[0];
	return { colors, dominant: key.split(",").map(Number) as Color };
}

function oklab(color: Color): Color {
	const [r, g, b] = color.map((channel) => {
		const c = channel / 255;
		return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	const l = Math.cbrt(0.4122 * r + 0.5363 * g + 0.0514 * b);
	const m = Math.cbrt(0.2119 * r + 0.6807 * g + 0.1074 * b);
	const s = Math.cbrt(0.0883 * r + 0.2817 * g + 0.63 * b);
	return [
		0.2105 * l + 0.7936 * m - 0.0041 * s,
		1.978 * l - 2.4286 * m + 0.4506 * s,
		0.0259 * l + 0.7828 * m - 0.8087 * s,
	];
}
const distance = (a: Color, b: Color) =>
	Math.hypot(...oklab(a).map((value, index) => value - oklab(b)[index]));

/**
 * The share of pixels that stand out from the main colour in only one of the two pictures. Pixels
 * closer than `margin` to the edge are left out.
 */
function shapeDifference(a: Picture, b: Picture, margin = 0): number {
	const isInside = (position: number) =>
		position >= margin && position < PICTURE_SIZE - margin;
	const standsOut = ({ colors, dominant }: Picture, index: number) =>
		distance(colors[index], dominant) > 0.04;
	const differing = a.colors.filter(
		(_, index) =>
			isInside(index % PICTURE_SIZE) &&
			isInside(Math.floor(index / PICTURE_SIZE)) &&
			standsOut(a, index) !== standsOut(b, index),
	);
	return differing.length / a.colors.length;
}

/** The colours of the legend's swatch, from left to right. */
async function swatchColors(legend: Element): Promise<Color[]> {
	// The mark of a missing cell has no text either, but is smaller.
	const [swatch] = [...legend.querySelectorAll("*")]
		.filter((element) => !element.textContent?.trim())
		.sort((a, b) => b.clientWidth - a.clientWidth);
	const { colors } = await pictureOf(swatch);
	const middle = (PICTURE_SIZE / 2) * PICTURE_SIZE;
	// A picture may include a line of what is next to the swatch.
	return colors.slice(middle + 3, middle + PICTURE_SIZE - 3);
}

const pointerParking = document.createElement("div");

beforeAll(() => {
	const style = document.createElement("style");
	style.textContent = TAILWIND_CSS;
	document.head.append(style);
	pointerParking.style.cssText =
		"position: fixed; right: 0; bottom: 0; width: 8px; height: 8px;";
	document.body.append(pointerParking);
});

beforeEach(() => {
	frame = document.createElement("div");
	frame.style.backgroundColor = "var(--card)";
	[before, after] = ["Before", "After"].map((name) => {
		const button = document.createElement("button");
		button.textContent = name;
		return button;
	});
	document.body.append(before, frame, after);
});

afterEach(async () => {
	// A pointer left over the next test's chart would open tooltips there.
	await userEvent.hover(pointerParking);
	for (const element of [before, frame, after]) element.remove();
});

describe("Heatmap table", () => {
	it("is one named table with row and column headers and each value in its own cell", async () => {
		// Labels may repeat, ids may join to the same text, and a topic can have any name.
		const rows = [
			{ id: "Area 1", label: "Area" },
			{ id: "Area 11", label: "Area" },
			{ id: "constructor", label: "constructor" },
		];
		const columns = [
			{ id: "12", label: "Acme" },
			{ id: "2", label: "Berlin" },
		];
		await renderHeatmap({
			rows,
			columns,
			cells: [
				{ row: "Area 11", column: "2", value: 4000 },
				{ row: "Area 1", column: "2", value: 25 },
				{ row: "Area 1", column: "12", value: 317, href: "/a" },
			],
		});

		await expect.element(table()).toBeInTheDocument();
		expect(frame.querySelectorAll("table")).toHaveLength(1);
		const texts = (role: "rowheader" | "columnheader") =>
			table()
				.getByRole(role)
				.elements()
				.map((header) => header.textContent?.trim());
		expect(texts("rowheader")).toEqual(["Area", "Area", "constructor"]);
		// There may be a header above the row headers too.
		expect(texts("columnheader").slice(-2)).toEqual(["Acme", "Berlin"]);

		const expected = [
			["317", "25"],
			[EMPTY_LABEL, "4,000"],
			[EMPTY_LABEL, EMPTY_LABEL],
		];
		expect(grid().map((controls) => controls.length)).toEqual([2, 2, 2]);
		for (const [row, names] of expected.entries()) {
			for (const [column, name] of names.entries()) {
				const control = cellAt([row, column]);
				await expect
					.element(control)
					.toHaveAccessibleName(expect.stringContaining(name));
				expect(isMissing(control)).toBe(name === EMPTY_LABEL);
				const cell = control.closest("td")!;
				expect(cell.querySelectorAll("a, button")).toHaveLength(1);
			}
		}
		expect(table().getByRole("link").elements()).toEqual([cellAt([0, 0])]);
	});

	it("shows labels as text, never as markup", async () => {
		const unsafe = (name: string) =>
			`<img src="x" onerror="alert('${name}')">`;
		await renderHeatmap({
			rows: [{ id: "r", label: unsafe("row") }],
			columns: [{ id: "c", label: unsafe("column") }],
			cells: [{ row: "r", column: "c", value: 5 }],
		});

		await userEvent.hover(cellAt([0, 0]));

		for (const name of ["row", "column"]) {
			await expect.poll(tooltipText).toContain(unsafe(name));
			expect(frame.textContent).toContain(unsafe(name));
		}
		expect(document.querySelector('img[src="x"]')).toBeNull();
	});
});

describe("Heatmap shades", () => {
	afterEach(() => document.documentElement.classList.remove("dark"));

	/** The hue in degrees, or nothing for a colour that is almost grey. */
	function hueOf(color: Color): number[] {
		const [, a, b] = oklab(color);
		if (Math.hypot(a, b) < 0.04) return [];
		return [(Math.atan2(b, a) * 180) / Math.PI];
	}

	it.each(["light", "dark"])(
		"shades higher values more, in one hue, and marks a missing cell with more than colour, in %s mode",
		async (mode) => {
			document.documentElement.classList.toggle("dark", mode === "dark");
			// The lowest and the missing cell have the same neighbours, whose edges a picture may include.
			const values = [40, 1, 40, null, 40, 70, 100];
			await renderHeatmap({
				rows: axis("Trade"),
				columns: axis("A", "B", "C", "D", "E", "F", "G"),
				cells: values.flatMap((value, index) =>
					value === null
						? []
						: [{ row: "trade", column: "abcdefg"[index], value }],
				),
			});
			expect(grid()[0]).toHaveLength(7);
			const picture = (column: number) =>
				pictureOf(cellAt([0, column]).closest("td")!);

			const [middle, lowest, missing, high, highest] = [
				await picture(0),
				await picture(1),
				await picture(3),
				await picture(5),
				await picture(6),
			];

			const swatch = document.createElement("div");
			swatch.style.cssText = "width: 20px; height: 20px";
			frame.append(swatch);
			const { dominant: background } = await pictureOf(swatch);
			const ordered = [lowest, middle, high, highest].map(
				({ dominant }) => dominant,
			);
			const strengths = ordered.map((color) =>
				distance(color, background),
			);
			for (const index of [1, 2, 3]) {
				expect(
					strengths[index] - strengths[index - 1],
					`${strengths}`,
				).toBeGreaterThan(0.02);
			}
			const hues = ordered.flatMap(hueOf);
			for (const hue of hues) {
				const apart = Math.abs(hue - hues.at(-1)!);
				expect(Math.min(apart, 360 - apart), `${hues}`).toBeLessThan(
					40,
				);
			}
			// A picture may include a line of the cell next to it, so a mark at the edge must be larger.
			const [inside, anywhere] = [3, 0].map((margin) =>
				shapeDifference(missing, lowest, margin),
			);
			expect(
				inside > 0.003 || anywhere > 0.025,
				`differs by ${inside} and ${anywhere}`,
			).toBe(true);
		},
	);

	it.each<[string, number[], number[]]>([
		[
			"the lowest and highest value and a gradient",
			[56, 1234, 3],
			[3, 1234],
		],
		["the only value and its one colour", [1500, 1500], [1500, 1500]],
	])("has a legend with %s", async (_name, values, range) => {
		await renderHeatmap({
			...DATA,
			cells: values.map((value, index) => ({
				row: "trade",
				column: DATA.columns[index].id,
				value,
			})),
		});

		const legend = frame.querySelector('[data-slot="heatmap-legend"]')!;
		const numbers = legend.textContent?.match(/\d[\d,]*/g) ?? [];
		for (const value of range) {
			expect(numbers).toContain(value.toLocaleString());
		}
		const read = numbers.map((item) => Number(item.replaceAll(",", "")));
		expect([Math.min(...read), Math.max(...read)]).toEqual(range);

		const [lowest, highest] = range;
		const strongest = await pictureOf(cellAt([0, values.indexOf(highest)]));
		const distances = (await swatchColors(legend)).map((color) =>
			distance(color, strongest.dominant),
		);
		expect(Math.min(...distances)).toBeLessThan(0.02);
		const furthest = expect(Math.max(...distances));
		if (lowest === highest) furthest.toBeLessThan(0.02);
		else furthest.toBeGreaterThan(0.1);
	});

	it("shows only missing cells without values, and none without rows and columns", async () => {
		const { rerender } = await renderHeatmap({ ...DATA, cells: [] });
		expect(grid().flat().map(isMissing)).toEqual(Array(9).fill(true));
		expect(frame.innerHTML).not.toMatch(/NaN|Infinity/);

		await rerender({ rows: [], columns: [], cells: [] });
		expect(grid()).toEqual([]);
		await expect.element(table()).toBeInTheDocument();
	});
});

describe("Heatmap pointer use", () => {
	it("shows the row, column and value of a hovered cell, also of a missing one", async () => {
		await renderHeatmap();
		expect(tooltipText()).toBe("");

		for (const position of ONE_OF_EACH) {
			await userEvent.hover(cellAt(position));
			await expectTooltipOf(position);
		}

		await userEvent.hover(pointerParking);
		await expect.poll(tooltipText).toBe("");
	});

	it("opens only cells with a link", async () => {
		await renderHeatmap();

		const opened = await recordOpened(async () => {
			for (const position of ONE_OF_EACH) {
				await userEvent.click(cellAt(position));
			}
		});

		expect(opened.map(([href]) => href)).toEqual([
			undefined,
			undefined,
			"/climate",
		]);
		expect(opened[2]).toEqual(["/climate", false]);
	});
});

describe("Heatmap keyboard use", () => {
	it("moves by one cell with the arrow keys, stops at the edges and shows each tooltip", async () => {
		await renderHeatmap();
		await focusCell([0, 0]);

		const steps: [key: string, row: number, column: number][] = [
			["ArrowLeft", 0, 0],
			["ArrowUp", 0, 0],
			["ArrowRight", 0, 1],
			["ArrowRight", 0, 2],
			["ArrowRight", 0, 2],
			["ArrowDown", 1, 2],
			["ArrowLeft", 1, 1],
			["ArrowLeft", 1, 0],
			["ArrowLeft", 1, 0],
			["ArrowDown", 2, 0],
			["ArrowDown", 2, 0],
			["ArrowRight", 2, 1],
			["ArrowRight", 2, 2],
			["ArrowRight", 2, 2],
			["ArrowDown", 2, 2],
			["ArrowUp", 1, 2],
		];
		for (const [index, [key, ...position]] of steps.entries()) {
			await press(key);
			expect(focusedPosition(), `step ${index + 1}`).toEqual(position);
			await expectTooltipOf(position);
		}
	});

	it("is one Tab stop that keeps its place, also one chosen with the pointer", async () => {
		await renderHeatmap();
		await focusCell([1, 2]);

		await press("Tab");
		expect(document.activeElement).toBe(after);
		await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
		expect(focusedPosition()).toEqual([1, 2]);
		await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
		expect(document.activeElement).toBe(before);

		await userEvent.click(cellAt([1, 0]));
		await press("Tab");
		expect(document.activeElement).toBe(after);
		await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
		expect(focusedPosition()).toEqual([1, 0]);
		await press("ArrowDown");
		expect(focusedPosition()).toEqual([2, 0]);
	});

	it.each(["outside", "inside"])(
		"stays reachable when the last cell goes away while the focus is %s the chart",
		async (place) => {
			const { rerender } = await renderHeatmap();
			await focusCell([2, 2]);
			if (place === "outside") await press("Tab");

			await rerender({
				rows: DATA.rows.slice(0, 2),
				columns: DATA.columns.slice(0, 2),
				cells: DATA.cells.filter(
					({ row, column }) => row !== "health" && column !== "clara",
				),
			});

			await focusCell([0, 0]);
			await press("ArrowRight", "ArrowRight", "ArrowDown", "ArrowDown");
			expect(focusedPosition()).toEqual([1, 1]);
			await press("Tab");
			expect(document.activeElement).toBe(after);
		},
	);

	it("opens a linked cell with Enter", async () => {
		await renderHeatmap();
		await focusCell([1, 1]);

		const opened = await recordOpened(() => press("Enter"));

		expect(opened).toEqual([["/climate", false]]);
	});
});

describe("Heatmap touch use", () => {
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

	/** Long enough for a tooltip that only flashes open, or comes back, to be noticed. */
	const settle = () => new Promise((resolve) => setTimeout(resolve, 400));

	it("shows the tooltip of a tapped cell without a link until a tap elsewhere", async () => {
		await renderHeatmap();

		for (const position of ONE_OF_EACH.slice(0, 2)) {
			await tap(cellAt(position));
			await expectTooltipOf(position);
			await settle();
			await expectTooltipOf(position);
		}

		await tap(pointerParking);
		await expect.poll(tooltipText).toBe("");
		await settle();
		expect(tooltipText()).toBe("");
	});

	it("follows the link of a tapped cell", async () => {
		await renderHeatmap();

		const opened = await recordOpened(() => tap(cellAt([0, 0])));

		expect(opened).toEqual([["/trade-acme", false]]);
	});
});

describe("Heatmap on a narrow screen", () => {
	beforeEach(() => page.viewport(375, 800));
	afterEach(() => page.viewport(414, 896));

	const long = (kind: string) =>
		Array.from({ length: 20 }, (_, index) => ({
			id: `${index}`,
			label: `${kind} ${index} ${"with a long name ".repeat(4)}${"x".repeat(60)}`,
		}));

	/** Whether the middle of `element` is on the screen with nothing over it. */
	function isUncovered(element: Element): boolean {
		const box = element.getBoundingClientRect();
		const hit = document.elementFromPoint(
			box.x + box.width / 2,
			box.y + box.height / 2,
		);
		return element.contains(hit);
	}

	it("scrolls inside itself, keeping the row headers and the focused cell in view", async () => {
		const [rows, columns] = [long("Topic"), long("Entity")];
		await renderHeatmap({
			rows,
			columns,
			cells: rows.flatMap((row) =>
				columns.map((column) => ({
					row: row.id,
					column: column.id,
					// The first row has the strongest shade.
					value: 400 - Number(row.id) * Number(column.id),
				})),
			),
		});
		expect(grid().map((controls) => controls.length)).toEqual(
			Array(20).fill(20),
		);

		const scrollers = [frame, ...frame.querySelectorAll("*")].filter(
			(element) =>
				element.contains(frame.querySelector("table")) &&
				element.scrollWidth > element.clientWidth + 1 &&
				["auto", "scroll"].includes(
					getComputedStyle(element).overflowX,
				),
		);
		expect(scrollers).toHaveLength(1);
		const [scroller] = scrollers;
		const root = document.documentElement;
		expect(root.scrollWidth).toBeLessThanOrEqual(root.clientWidth);

		const header = table().getByRole("rowheader").first().element();
		const last = cellAt([0, 19]);
		expect(isUncovered(header)).toBe(true);
		expect(isUncovered(last)).toBe(false);
		const unscrolled = await pictureOf(header);
		scroller.scrollLeft = scroller.scrollWidth;
		await expect.poll(() => isUncovered(last)).toBe(true);
		expect(isUncovered(header)).toBe(true);
		// The cells must not show through the header either.
		const scrolled = await pictureOf(header);
		expect(distance(scrolled.dominant, unscrolled.dominant)).toBeLessThan(
			0.01,
		);

		// Going back, the focused cell must not end up under the row headers.
		await focusCell([0, 0]);
		await press(...Array<string>(19).fill("ArrowRight"));
		for (let column = 18; column >= 0; column--) {
			await press("ArrowLeft");
			expect(focusedPosition()).toEqual([0, column]);
			await expect
				.poll(() => isUncovered(cellAt([0, column])), {
					message: `${column}`,
				})
				.toBe(true);
		}
	});
});

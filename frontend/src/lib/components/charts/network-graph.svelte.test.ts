import { afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { cdp, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import {
	NetworkGraph,
	type NetworkEdge,
	type NetworkNode,
} from "#lib/components/charts/index.ts";

const LABEL = "Connected entities";

const TRANSITIONS = {
	transition: "all",
	"transition-all": "all",
	"transition-colors": "color, background-color, fill, stroke",
	"transition-opacity": "opacity",
	"transition-transform": "transform, translate, scale",
};
const transitionRules = (prefix: string) =>
	Object.entries(TRANSITIONS)
		.map(
			([name, properties]) =>
				`.${prefix}${name} { transition: 150ms; transition-property: ${properties}; }`,
		)
		.join("\n");

// Tailwind is not loaded in component tests. These are its resets for the elements in a chart, and
// the utilities that a chart may use to size itself, to place, hide, fade or animate things.
const TAILWIND_CSS = `
	*, ::before, ::after { box-sizing: border-box; margin: 0; padding: 0; border: 0 solid; }
	ul, ol { list-style: none; }
	a { color: inherit; text-decoration: inherit; }
	button { font: inherit; color: inherit; background-color: transparent; }
	svg { display: block; vertical-align: middle; }
	:root { --chart-1: rgb(200, 80, 20); --border: rgb(220, 220, 220); }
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
	.rounded-full { border-radius: 9999px; }
	.overflow-hidden { overflow: hidden; }
	.whitespace-nowrap { white-space: nowrap; }
	.text-xs { font-size: 0.75rem; line-height: 1rem; }
	.pointer-events-none { pointer-events: none; }
	.hidden { display: none; }
	.invisible { visibility: hidden; }
	.opacity-5 { opacity: 0.05; }
	.opacity-20 { opacity: 0.2; }
	.opacity-60 { opacity: 0.6; }
	.sr-only {
		position: absolute; width: 1px; height: 1px; margin: -1px;
		overflow: hidden; clip-path: inset(50%); white-space: nowrap;
	}
	${transitionRules("")}
	@media (prefers-reduced-motion: no-preference) {
		${transitionRules("motion-safe\\:")}
	}
	@media (prefers-reduced-motion: reduce) {
		.motion-reduce\\:transition-none { transition: none; }
	}
`;

function node(
	id: string,
	value: number,
	extra: Partial<NetworkNode> = {},
): NetworkNode {
	return { id, label: id, value, ...extra };
}

// Acme, Berlin and Clara form a triangle, Dora hangs on Clara, and Emil has no edges.
const NODES = [
	node("Acme", 1234, { group: "Organization", href: "/kb/1" }),
	node("Berlin", 800, { group: "Place", href: "/kb/2" }),
	node("Clara", 500, { group: "Person" }),
	node("Dora", 300, { group: "Person", href: "/kb/4" }),
	node("Emil", 200, { group: "Person", href: "/kb/5" }),
];
const EDGES: NetworkEdge[] = [
	{ source: "Clara", target: "Dora", weight: 41 },
	{ source: "Acme", target: "Berlin", weight: 1500 },
	{ source: "Berlin", target: "Clara", weight: 7 },
	{ source: "Acme", target: "Clara", weight: 230 },
];
const NEIGHBOURS: Record<string, string[]> = {
	Acme: ["Acme", "Berlin", "Clara"],
	Berlin: ["Acme", "Berlin", "Clara"],
	Clara: ["Acme", "Berlin", "Clara", "Dora"],
	Dora: ["Clara", "Dora"],
	Emil: ["Emil"],
};

/** What the chart highlights while the node called `label` is active, or without an active node. */
function highlightOf(label?: string) {
	return {
		nodes: label ? NEIGHBOURS[label] : [],
		weights: EDGES.filter(
			({ source, target }) => source === label || target === label,
		)
			.map(({ weight }) => weight)
			.sort((a, b) => a - b),
	};
}

// The chart is rendered into a frame that already has its width, as on a page.
let frame: HTMLElement;

async function renderGraph(
	nodes: NetworkNode[] = NODES,
	edges: NetworkEdge[] = EDGES,
	width = 600,
) {
	frame.style.width = `${width}px`;
	const screen = await render(
		NetworkGraph,
		{ nodes, edges, label: LABEL },
		{ baseElement: frame },
	);
	await expect.poll(nodeElements).toHaveLength(nodes.length);
	// Before the chart knows its size, all nodes may be in one place.
	await expect
		.poll(() => spread("x") + spread("y"))
		.toBeGreaterThan(nodes.length > 1 ? 10 : -1);
	return screen;
}

const slots = (name: string) => [
	...frame.querySelectorAll<HTMLElement | SVGElement>(
		`[data-slot="${name}"]`,
	),
];
const nodeElements = () => slots("network-node");

const CONTROL = "a, button, [tabindex]";
/** What takes the focus for `element`: the node itself, or something around it or in it. */
const controlOf = (element: Element) =>
	element.closest(CONTROL) ?? element.querySelector(CONTROL);

/** Whether the text or accessible name of a node contains `label`. */
function isNodeOf(element: Element, label: string): boolean {
	const named = [
		element,
		controlOf(element),
		...element.querySelectorAll("[aria-label]"),
	];
	return named.some(
		(item) =>
			item?.textContent?.includes(label) ||
			item?.getAttribute("aria-label")?.includes(label),
	);
}

function nodeElement(label: string): Element {
	const found = nodeElements().filter((item) => isNodeOf(item, label));
	expect(found, `nodes called ${label}`).toHaveLength(1);
	return found[0];
}

/** The painted width of an edge. */
const edgeWidth = (edge: Element) =>
	Math.max(
		...[edge, ...edge.querySelectorAll("*")].map((element) =>
			parseFloat(getComputedStyle(element).strokeWidth),
		),
	);

/** The highlighted nodes and the weights of the highlighted edges, which are told apart by width. */
function highlighted() {
	const isOn = (element: Element) =>
		element.getAttribute("data-highlighted") === "true";
	const edges = slots("network-edge").sort(
		(a, b) => edgeWidth(a) - edgeWidth(b),
	);
	const weights = EDGES.map(({ weight }) => weight).sort((a, b) => a - b);
	return {
		nodes: NODES.map(({ label }) => label).filter((label) =>
			isOn(nodeElement(label)),
		),
		weights: weights.filter((_, index) => isOn(edges[index])),
	};
}

const centre = (element: Element) => {
	const box = element.getBoundingClientRect();
	return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
};

/** How far the drawn nodes are apart along an axis. */
function spread(axis: "x" | "y"): number {
	const values = nodeElements().map((element) => centre(element)[axis]);
	return Math.max(...values) - Math.min(...values);
}

const positions = () =>
	nodeElements().map((element) => {
		const { x, y } = centre(element);
		return `${x.toFixed(2)},${y.toFixed(2)}`;
	});

/** A point, relative to the node's box, where the node or its control is on top. */
function visiblePoint(element: Element) {
	const box = element.getBoundingClientRect();
	const control = controlOf(element);
	const steps = [0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9];
	for (const x of steps.map((step) => step * box.width)) {
		for (const y of steps.map((step) => step * box.height)) {
			const hit = document.elementFromPoint(box.x + x, box.y + y);
			if (hit && (element.contains(hit) || control?.contains(hit))) {
				return { x, y };
			}
		}
	}
	throw new Error("The node can't be pointed at");
}

const hoverNode = (label: string) => {
	const element = nodeElement(label);
	return userEvent.hover(element, { position: visiblePoint(element) });
};

const tooltipText = () =>
	document.querySelector('[data-slot="tooltip-content"]')?.textContent ?? "";

async function expectTooltipOf(label: string) {
	const { group, value } = NODES.find((item) => item.label === label)!;
	for (const part of [label, group!, value.toLocaleString()]) {
		await expect.poll(tooltipText).toContain(part);
	}
}

const isShown = (element: Element) =>
	element.checkVisibility({
		visibilityProperty: true,
		opacityProperty: true,
	});
const shownLabels = () => slots("network-label").filter(isShown);

/** The area that the text of a label takes up, also where it runs out of the label's own box. */
function labelBox(label: Element) {
	const range = document.createRange();
	range.selectNodeContents(label);
	const boxes = [label.getBoundingClientRect()];
	if (getComputedStyle(label).overflowX === "visible") {
		boxes.push(...range.getClientRects());
	}
	return {
		left: Math.min(...boxes.map((box) => box.left)),
		top: Math.min(...boxes.map((box) => box.top)),
		right: Math.max(...boxes.map((box) => box.right)),
		bottom: Math.max(...boxes.map((box) => box.bottom)),
	};
}

/** Every node or shown label that leaves the chart, and all shown labels that overlap. */
function layoutProblems(): string[] {
	const chart = frame.getBoundingClientRect();
	const labels = shownLabels().map((label) => ({
		text: label.textContent?.trim(),
		...labelBox(label),
	}));
	const boxes = [
		...labels,
		...nodeElements().map((element) => {
			const { left, top, right, bottom } =
				element.getBoundingClientRect();
			return { text: "a node", left, top, right, bottom };
		}),
	];
	return [
		...boxes
			.filter(
				(box) =>
					box.left < chart.left - 0.5 ||
					box.top < chart.top - 0.5 ||
					box.right > chart.right + 0.5 ||
					box.bottom > chart.bottom + 0.5,
			)
			.map(({ text }) => `${text} leaves the chart`),
		...labels.flatMap((a, index) =>
			labels
				.slice(index + 1)
				.filter(
					(b) =>
						Math.min(a.right, b.right) - Math.max(a.left, b.left) >
							0.5 &&
						Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) >
							0.5,
				)
				.map((b) => `${a.text} overlaps ${b.text}`),
		),
	];
}

/** Every different result of `read` in the frames of the next half second. */
async function framesOf(read: () => unknown): Promise<string[]> {
	const seen = new Set<string>();
	const end = performance.now() + 500;
	while (performance.now() < end) {
		await new Promise(requestAnimationFrame);
		seen.add(JSON.stringify(read()));
	}
	return [...seen];
}

const emulateMotion = (value: "reduce" | "no-preference" | "") =>
	cdp().send("Emulation.setEmulatedMedia", {
		features: [{ name: "prefers-reduced-motion", value }],
	});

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
async function tap(element: Element, point = visiblePoint(element)) {
	// CDP uses the coordinates of the whole page, which shows the tests in an iframe.
	const outer = window.frameElement?.getBoundingClientRect();
	const scale = outer ? outer.width / window.innerWidth : 1;
	const box = element.getBoundingClientRect();
	const x = (outer?.x ?? 0) + (box.x + point.x) * scale;
	const y = (outer?.y ?? 0) + (box.y + point.y) * scale;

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
	expect((await clicked).pointerType).toBe("touch");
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
	document.body.append(frame);
});

afterEach(async () => {
	// A pointer left over the next test's chart would highlight a node there.
	await userEvent.hover(pointerParking);
	frame.remove();
});

describe("NetworkGraph drawing", () => {
	it("draws nodes sized by value and edges by weight, in a chart named by its label", async () => {
		// Without labels, which could make a node's box wider than the node.
		const nodes = [
			node("low", 10, { label: "" }),
			node("high", 1000, { label: "", href: "/high" }),
			node("middle", 200, { label: "" }),
		];
		await renderGraph(nodes, [
			{ source: "high", target: "low", weight: 40 },
			{ source: "high", target: "middle", weight: 2 },
		]);

		const chart = page.getByLabelText(LABEL, { exact: true }).elements();
		expect(
			chart.some((element) =>
				nodeElements().every((item) => element.contains(item)),
			),
		).toBe(true);
		// The largest node is the only one with a link.
		const isHigh = (element: Element) =>
			controlOf(element)?.getAttribute("href") === "/high";
		const width = (element: Element) =>
			element.getBoundingClientRect().width;
		const sizes = nodeElements()
			.map(width)
			.sort((a, b) => a - b);
		expect(sizes[0]).toBeGreaterThan(0);
		expect(sizes[1]).toBeGreaterThan(sizes[0]);
		expect(sizes[2]).toBeGreaterThan(sizes[1]);
		expect(width(nodeElements().find(isHigh)!)).toBe(sizes[2]);

		const edges = slots("network-edge").map(edgeWidth);
		expect(edges).toHaveLength(2);
		expect(Math.min(...edges)).toBeGreaterThan(0);
		expect(Math.max(...edges)).toBeGreaterThan(Math.min(...edges));
	});

	it("shows the name of the largest node, and never lets names overlap or leave the chart", async () => {
		const screen = await renderGraph();
		await expect
			.poll(() => shownLabels().map((label) => label.textContent?.trim()))
			.toContain("Acme");

		await screen.rerender({
			nodes: Array.from({ length: 50 }, (_, index) =>
				node(`${index}`, 1000 - index, {
					// The largest node has a name that fits nowhere.
					label: `${index} ${"Long name ".repeat(index ? index % 5 : 40)}`,
				}),
			),
			edges: Array.from({ length: 49 }, (_, index) => ({
				source: `${index % 7}`,
				target: `${index + 1}`,
				weight: 2 + index,
			})).filter(({ source, target }) => source !== target),
			label: LABEL,
		});
		for (const width of [280, 900, 420]) {
			frame.style.width = `${width}px`;
			// The layout for the previous width is off to one side.
			await expect
				.poll(() => {
					const xs = nodeElements().map((item) => centre(item).x);
					const middle = (Math.min(...xs) + Math.max(...xs)) / 2;
					return Math.abs(middle - centre(frame).x);
				})
				.toBeLessThan(width / 6);
			// Some nodes must be named, or this says nothing about their names.
			await expect
				.poll(() => {
					const { length } = shownLabels();
					return length > 0 ? layoutProblems() : "no names";
				})
				.toEqual([]);
			expect(nodeElements()).toHaveLength(50);
		}
	});

	it("shows names, types and colours as they are, never as markup or styles", async () => {
		const label = '<img src="x" onerror="alert(1)">';
		const group = "<b>Type</b>";
		await renderGraph(
			[
				node("Unsafe", 9, {
					label,
					group,
					color: "red; --injected: 1",
				}),
				node("Default", 9),
				node("Own", 9, { color: "rgb(1, 2, 3)" }),
			],
			[{ source: "Default", target: "Unsafe", weight: 5 }],
		);

		await hoverNode(label);

		await expect.poll(tooltipText).toContain(label);
		expect(tooltipText()).toContain(group);
		expect(document.querySelector('img[src="x"]')).toBeNull();
		await userEvent.hover(pointerParking);
		await expect.poll(tooltipText).toBe("");

		const parts = (element: Element) => [
			element,
			...element.querySelectorAll("*"),
		];
		const injected = parts(frame).filter((element) =>
			getComputedStyle(element).getPropertyValue("--injected"),
		);
		expect(injected).toEqual([]);
		const paints = (name: string) =>
			new Set(
				parts(nodeElement(name)).flatMap((element) => {
					const style = getComputedStyle(element);
					return [style.fill, style.backgroundColor];
				}),
			);
		// The colour that replaces an unsafe one is the default, not none.
		await expect.poll(() => paints(label)).toEqual(paints("Default"));
		expect(paints("Own")).toContain("rgb(1, 2, 3)");
		expect(paints("Own")).not.toEqual(paints("Default"));
	});
});

describe("NetworkGraph motion", () => {
	afterEach(() => emulateMotion(""));

	it.each(["no-preference", "reduce"] as const)(
		"puts nodes in their final place at once, the same on every load, with motion %s",
		async (motion) => {
			await emulateMotion(motion);
			const screen = await renderGraph();
			const first = positions();
			expect(await framesOf(positions)).toEqual([JSON.stringify(first)]);

			// Another value moves or resizes nodes, which must not be animated either.
			const [largest, ...others] = NODES;
			await screen.rerender({
				nodes: [...others, { ...largest, value: 1 }],
				edges: EDGES.slice(1),
				label: LABEL,
			});
			expect(await framesOf(positions)).toHaveLength(1);

			await screen.unmount();
			await renderGraph();
			expect(positions()).toEqual(first);
		},
	);

	it("does not fade the highlight with reduced motion", async () => {
		await emulateMotion("reduce");
		await renderGraph();
		const animations = () =>
			document
				.getAnimations()
				.map(({ effect }) => (effect as KeyframeEffect).target)
				.filter((target) => frame.contains(target)).length;
		// Also for a fade that does not use a CSS or web animation.
		const opacities = () =>
			[...frame.querySelectorAll("*")].map(
				(element) => getComputedStyle(element).opacity,
			);
		const before = JSON.stringify(opacities());

		const frames = framesOf(() => [animations(), opacities()]);
		await hoverNode("Dora");
		const seen = (await frames).map(
			(item) => JSON.parse(item) as [number, string[]],
		);

		expect(highlighted()).toEqual(highlightOf("Dora"));
		expect(seen.map(([running]) => running).filter(Boolean)).toEqual([]);
		// Only the states before and after, and nothing in between.
		const after = JSON.stringify(opacities());
		expect(after).not.toBe(before);
		for (const [, item] of seen) {
			expect([before, after]).toContain(JSON.stringify(item));
		}
	});
});

describe("NetworkGraph highlight", () => {
	it("highlights a hovered node, its neighbours and its own edges, and shows its tooltip", async () => {
		await renderGraph();
		expect(highlighted()).toEqual(highlightOf());
		expect(tooltipText()).toBe("");

		for (const { label } of NODES) {
			await hoverNode(label);
			await expect.poll(highlighted).toEqual(highlightOf(label));
			await expectTooltipOf(label);
		}

		await userEvent.hover(pointerParking);
		await expect.poll(highlighted).toEqual(highlightOf());
		await expect.poll(tooltipText).toBe("");
	});

	it("reaches every linked node with Tab, highlighting it and showing its tooltip", async () => {
		await renderGraph();

		const reached: Record<string, string | null> = {};
		for (let tab = 0; tab < 10; tab++) {
			await userEvent.keyboard("{Tab}");
			const { activeElement } = document;
			const label = NODES.find(
				(item) => controlOf(nodeElement(item.label)) === activeElement,
			)?.label;
			if (!label) break;
			reached[label] = activeElement!.getAttribute("href");
			await expect.poll(highlighted).toEqual(highlightOf(label));
			await expectTooltipOf(label);
		}

		expect(reached).toMatchObject({
			Acme: "/kb/1",
			Berlin: "/kb/2",
			Dora: "/kb/4",
			Emil: "/kb/5",
		});
		// Clara has no link, but may be reachable.
		expect(reached.Clara ?? null).toBeNull();
		(document.activeElement as HTMLElement | null)?.blur();
		await expect.poll(highlighted).toEqual(highlightOf());
		await expect.poll(tooltipText).toBe("");
	});

	it("opens a linked node with Enter", async () => {
		await renderGraph([node("Acme", 5, { href: "/kb/1" })], []);
		const link = page.getByRole("link", { name: "Acme" });
		await expect.element(link).toBeInTheDocument();

		const opened = await recordOpened(async () => {
			await userEvent.keyboard("{Tab}");
			await userEvent.keyboard("{Enter}");
		});

		expect(opened).toEqual([["/kb/1", false]]);
	});
});

describe("NetworkGraph connections", () => {
	it("lists each connection with both names and the number of shared sentences", async () => {
		await renderGraph();

		const items = (["listitem", "row"] as const)
			.flatMap((role) => page.getByRole(role).elements())
			.map((element) => element.textContent ?? "");
		const connections = items.flatMap((text) => {
			const names = NODES.map(({ label }) => label).filter((label) =>
				text.includes(label),
			);
			// A list of the nodes themselves names one node per item.
			if (names.length < 2) return [];
			return [`${names.join(" ")} ${text.match(/\d[\d,]*/)?.[0]}`];
		});
		expect(connections.sort()).toEqual([
			"Acme Berlin 1,500",
			"Acme Clara 230",
			"Berlin Clara 7",
			"Clara Dora 41",
		]);
	});
});

describe("NetworkGraph touch use", () => {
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

	it("shows the tooltip of a tapped node without a link until a tap elsewhere", async () => {
		await renderGraph(
			NODES.map((item) => ({ ...item, href: undefined })),
			EDGES,
			CHART_WIDTH,
		);

		for (const label of ["Clara", "Acme"]) {
			await tap(nodeElement(label));
			await expect.poll(tooltipText).toContain(label);
			await settle();
			await expectTooltipOf(label);
			expect(
				document.querySelectorAll('[data-slot="tooltip-content"]'),
			).toHaveLength(1);
		}

		await tap(pointerParking, { x: 4, y: 4 });
		await expect.poll(tooltipText).toBe("");
		await settle();
		expect(tooltipText()).toBe("");
		expect(highlighted()).toEqual(highlightOf());
	});

	it("follows the link of a tapped node", async () => {
		await renderGraph(NODES, EDGES, CHART_WIDTH);

		const opened = await recordOpened(() => tap(nodeElement("Berlin")));

		expect(opened).toEqual([["/kb/2", false]]);
	});
});

import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import { page as appPage } from "$app/state";
import type { Document, TextAnnotation } from "#lib/clients/core/types.gen.ts";
import DocumentView from "#lib/features/documents/components/document-view.svelte";
// The utility classes, because these tests measure what is visible and where it is.
import "./document-view.test.css";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

vi.mock("$app/state", async () => {
	const { SvelteURL } = await import("svelte/reactivity");
	return { page: { url: new SvelteURL("http://localhost/documents/d1") } };
});

vi.mock("$app/navigation", () => ({
	goto: vi.fn(async (href: string) => {
		appUrl.search = new URL(href, appUrl).search;
	}),
}));

/** The URL that the component sees, which SvelteKit types as read-only. */
const appUrl = appPage.url as unknown as URL;

const annotation = (
	content: string,
	start: number,
	end: number,
	type_: string,
	value: string,
): TextAnnotation => ({
	id: `${type_}-${start}`,
	document_id: "d1",
	sentence_index: 0,
	source: "test",
	content,
	start,
	end,
	type_,
	value,
});

const CONTENT = "Ada Lovelace joined Acme Corp last May";
const DOCUMENT: Document = {
	id: "d1",
	title: "Report",
	text: {
		id: "t1",
		document_id: "d1",
		start: 0,
		end: 7,
		content: CONTENT,
		annotations: [
			annotation(CONTENT, 0, 7, "sentence", "sentence"),
			...CONTENT.split(" ").map((word, index) =>
				annotation(word, index, index + 1, "token", "token"),
			),
			annotation(
				"Ada Lovelace",
				0,
				2,
				"entity",
				"ALL.Entity.Physical.Person",
			),
			annotation(
				"Acme Corp",
				3,
				5,
				"entity",
				"ALL.Entity.Abstract.Social_And_Collective.Organization",
			),
			annotation("last May", 5, 7, "entity", "ALL.Entity.Abstract.Time"),
		],
	},
};

const HTML = "<img/src=x/onerror=alert(1)>";

/** The first word of a sentence of `longDocument`, which no other sentence has. */
const firstWord = (index: number) => `Fact-${index}`;
/** Not safe in a URL as it is. */
const sentenceId = (index: number) => `s&${index} #+é`;
/** Sixty sentences, each with the same words and its own extra text at the end. */
const longDocument = (
	extra: (index: number) => string = () => "",
): Document => {
	let end = 0;
	const annotations = Array.from({ length: 60 }, (_, index) => {
		const content = `${firstWord(index)} Ada Lovelace joined Acme Corp ${HTML}${extra(index)}`;
		const words = content.split(" ");
		const start = end;
		end += words.length;
		return [
			{
				...annotation(content, start, end, "sentence", "sentence"),
				id: sentenceId(index),
			},
			...words.map((word, offset) =>
				annotation(
					word,
					start + offset,
					start + offset + 1,
					"token",
					"token",
				),
			),
			annotation(
				"Ada Lovelace",
				start + 1,
				start + 3,
				"entity",
				"ALL.Entity.Physical.Person",
			),
			annotation(
				"Acme Corp",
				start + 4,
				start + 6,
				"entity",
				"ALL.Entity.Abstract.Social_And_Collective.Organization",
			),
		];
	}).flat();
	return {
		id: "d1",
		title: "Long report",
		text: {
			id: "t1",
			document_id: "d1",
			start: 0,
			end,
			content: "",
			annotations,
		},
	};
};

let queryClient: QueryClient;

const sentenceQuery = (id: string) =>
	`?${new URLSearchParams({ sentence: id })}`;

function renderAt(search: string, documentData = DOCUMENT) {
	appUrl.search = search;
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		DocumentView,
		{ props: { documentData } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

/** Shows the long document in a box that has space for only a few sentences. */
async function renderLongAt(search: string, documentData = longDocument()) {
	const { container } = await renderAt(search, documentData);
	container.style.cssText = "display: flex; width: 380px; height: 300px";
	// From layout.css, which code in src/lib may not import.
	const style = document.createElement("style");
	style.textContent = ".scrollable { min-height: 0; overflow-y: auto; }";
	container.append(style);
	return container;
}

/** A token, or the text of a shown annotation. */
const piece = (text: string) =>
	page.getByRole("button", { name: text, exact: true });

/** Whether the user can see the start of a sentence, which may be scrolled out of its box. */
function isInView(index: number): boolean {
	const element = piece(firstWord(index)).query();
	if (!element) return false;
	const { left, top, width, height } = element.getBoundingClientRect();
	const hit = document.elementFromPoint(left + width / 2, top + height / 2);
	return element.contains(hit);
}

/** The first words of the sentences that are marked as the current one. */
const marked = () =>
	[...document.querySelectorAll('[aria-current="true"]')].map(
		(element) => /Fact-\d+(?=Ada)/.exec(squash(element.textContent))?.[0],
	);
const squash = (text: string | null) => (text ?? "").replace(/\s/g, "");

const findSimilar = (text: string | RegExp = "") =>
	page
		.getByRole("link", { name: /similar/i })
		.and(page.getByRole("link", { name: text }));

/** The text in display order, where a shown annotation is one piece and other text is one piece per token. */
const shownPieces = () =>
	page
		.getByRole("button")
		.elements()
		.map((element) => element.textContent?.trim())
		.filter((text) => text !== "Select annotations to view");

const BODIES: Record<string, unknown> = {
	"/api/py/ontology/mappings": { mapping: {} },
	// Without organizations, so the dialog that selects annotations leaves them out.
	"/api/py/ontology": { paths: ["ALL", "ALL.Entity.Physical"], nodes: {} },
};

beforeEach(() => {
	vi.mocked(goto).mockClear();
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const { pathname } = new URL(new Request(input, init).url);
			const body = BODIES[pathname];
			return new Response(JSON.stringify(body ?? {}), {
				status: body ? 200 : 404,
				headers: { "Content-Type": "application/json" },
			});
		}),
	);
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("DocumentView", () => {
	it.each([
		[
			"the default annotation types without tags in the URL",
			"",
			["Ada Lovelace", "joined", "Acme Corp", "last", "May"],
		],
		[
			"only the annotation types in the URL",
			`?${new URLSearchParams({ tags: '["ALL.Entity.Abstract.Time"]' })}`,
			["Ada", "Lovelace", "joined", "Acme", "Corp", "last May"],
		],
		[
			"the same with a sentence in the URL",
			sentenceQuery("sentence-0"),
			["Ada Lovelace", "joined", "Acme Corp", "last", "May"],
		],
	])("shows %s and does not navigate", async (_name, search, pieces) => {
		const pushState = vi.spyOn(history, "pushState");
		const replaceState = vi.spyOn(history, "replaceState");
		renderAt(search);

		await expect.poll(shownPieces).toEqual(pieces);
		// The params library navigates in a timer that it starts on mount, so it runs before this one.
		await new Promise((done) => setTimeout(done));

		// Any navigation here adds a history entry, which traps the Back button on this page.
		expect(vi.mocked(goto).mock.calls).toEqual([]);
		expect(pushState).not.toHaveBeenCalled();
		expect(replaceState).not.toHaveBeenCalled();
	});

	it("scrolls to the sentence in the URL and marks only that one", async () => {
		await renderLongAt(sentenceQuery(sentenceId(40)));

		await expect.poll(marked).toEqual([firstWord(40)]);
		await expect.poll(() => isInView(40)).toBe(true);
		expect(isInView(0)).toBe(false);

		// Another link to the same document, or the back button.
		appUrl.search = sentenceQuery(sentenceId(8));
		await expect.poll(marked).toEqual([firstWord(8)]);
		await expect.poll(() => isInView(8)).toBe(true);
		expect(isInView(40)).toBe(false);
	});

	it("starts at the top of a sentence that is taller than the box", async () => {
		const container = await renderLongAt(
			sentenceQuery(sentenceId(30)),
			longDocument((index) => (index === 30 ? " word".repeat(300) : "")),
		);

		await expect.poll(marked).toEqual([firstWord(30)]);
		const box = await vi.waitUntil(() =>
			[...container.querySelectorAll("*")].find(
				(element) => element.scrollTop > 0,
			),
		);
		const sentence = box.querySelector('[aria-current="true"]')!;
		expect(sentence.clientHeight).toBeGreaterThan(box.clientHeight);

		// From the inside of the border. Negative if the start of the sentence is cut off.
		const startInBox = () =>
			Math.round(
				sentence.getBoundingClientRect().top -
					box.getBoundingClientRect().top -
					box.clientTop,
			);
		await expect.poll(startInBox).toBe(0);
		expect(isInView(30)).toBe(true);
	});

	it.each(["", "?sentence=", "?sentence=gone"])(
		"opens at the top and marks nothing with the URL %j",
		async (search) => {
			await renderLongAt(search);

			await expect.poll(() => isInView(0)).toBe(true);
			// Scrolling may start after the first paint.
			await new Promise((done) => setTimeout(done, 100));
			expect(isInView(0)).toBe(true);
			expect(marked()).toEqual([]);
		},
	);

	it("keeps the mark, the URL and the position when the user selects other annotations", async () => {
		const search = sentenceQuery(sentenceId(40));
		const original = location.href;
		// The library that writes `tags` reads the other parameters from here.
		history.replaceState(history.state, "", search);
		try {
			const container = await renderLongAt(search);
			await expect.poll(() => isInView(40)).toBe(true);
			const box = [...container.querySelectorAll("*")].find(
				(element) => element.scrollTop > 0,
			);
			box!.scrollTo({ top: 0, behavior: "instant" });
			await expect.poll(() => isInView(0)).toBe(true);

			await page
				.getByRole("button", { name: "Select annotations to view" })
				.click();
			await page
				.getByRole("button", { name: "Select", exact: true })
				.click();
			await expect.poll(() => shownPieces()).not.toContain("Acme Corp");
			await expect
				.element(page.getByRole("dialog"))
				.not.toBeInTheDocument();
			await new Promise((done) => setTimeout(done, 100));

			expect(isInView(0)).toBe(true);
			expect(marked()).toEqual([firstWord(40)]);
			expect(appUrl.searchParams.get("sentence")).toBe(sentenceId(40));
		} finally {
			history.replaceState(history.state, "", original);
		}
	});

	it("links each sentence to a search for similar ones, and names it", async () => {
		const container = await renderLongAt("");

		await expect.poll(() => findSimilar().elements()).toHaveLength(60);
		for (const index of [0, 59]) {
			const link = findSimilar(new RegExp(`${firstWord(index)} `));
			await expect
				.element(link)
				.toHaveAccessibleName(
					expect.stringContaining(
						`${firstWord(index)} Ada Lovelace joined Acme Corp ${HTML}`,
					),
				);
			const url = new URL((link.element() as HTMLAnchorElement).href);
			expect(url.pathname).toBe("/search");
			expect([...url.searchParams]).toEqual([
				["c", `sentence:${sentenceId(index)}/d1`],
			]);
		}
		expect(container.querySelector("img")).toBeNull();
	});

	it.each<[string, (link: HTMLElement) => unknown]>([
		["the mouse", () => userEvent.hover(piece(firstWord(1)))],
		[
			"the keyboard",
			async (link) => {
				// A real key press, because focus set by a script may not be shown.
				(piece(firstWord(2)).element() as HTMLElement).focus();
				await userEvent.tab({ shift: true });
				expect(document.activeElement).toBe(link);
			},
		],
	])(
		"shows the link of a sentence to %s without moving the text",
		async (_name, reach) => {
			await renderLongAt("");
			// The space for the text and its pieces. Relative to the first one, because moving the mouse or the focus may scroll.
			const positions = () => {
				const boxes = [
					...document.querySelectorAll(
						'[data-sentence], [role="button"]',
					),
				].map((element) => element.getBoundingClientRect());
				return boxes.map(({ x, y, width, height }) => ({
					x: Math.round(x - boxes[0].x),
					y: Math.round(y - boxes[0].y),
					width: Math.round(width),
					height: Math.round(height),
				}));
			};
			// Away from the sentences.
			await userEvent.hover(piece("Select annotations to view"));
			const link = findSimilar(new RegExp(`${firstWord(1)} `));
			await expect.poll(() => link.elements()).toHaveLength(1);
			const element = link.element() as HTMLElement;
			const settled = () =>
				expect.poll(() => element.getAnimations()).toEqual([]);
			// The mouse may have left this sentence just now, so the link may still fade out.
			await settled();
			const before = positions();
			expect(before).toHaveLength(60 * 6);

			// Not hidden from the keyboard while it is invisible.
			expect(element.tabIndex).toBe(0);
			await reach(element);

			await expect
				.poll(() =>
					element.checkVisibility({
						opacityProperty: true,
						visibilityProperty: true,
					}),
				)
				.toBe(true);
			await settled();
			expect(positions()).toEqual(before);
		},
	);
});

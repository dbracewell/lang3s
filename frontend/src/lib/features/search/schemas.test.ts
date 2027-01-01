import { describe, expect, it } from "vitest";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import {
	parseSearchState,
	SEARCH_TABS,
	searchStateQuery,
	type SearchState,
} from "#lib/features/search/schemas.ts";

const DEFAULTS: SearchState = {
	q: "",
	tab: "documents",
	offset: 0,
	wordsOnly: false,
};
// The highest `cursor` the API accepts, and the offset of that page.
const MAX_CURSOR = 1_000_000;
const MAX_OFFSET = (MAX_CURSOR - 1) * PAGE_SIZE;

describe("parseSearchState", () => {
	it.each<[string, Partial<SearchState>]>([
		["", {}],
		["q=++climate+change+", { q: "climate change" }],
		["q=+++", {}],
		["tab=topics", { tab: "topics" }],
		["offset=40", { offset: 40 }],
		["mode=keyword", { wordsOnly: true }],
		[
			"q=a&tab=entities&offset=20&mode=keyword",
			{ q: "a", tab: "entities", offset: 20, wordsOnly: true },
		],
	])("reads %j", (search, expected) => {
		expect(parseSearchState(new URLSearchParams(search))).toEqual({
			...DEFAULTS,
			...expected,
		});
	});

	it.each<[string, string, keyof SearchState]>([
		["tab", "", "tab"],
		["tab", "Topics", "tab"],
		["tab", "jobs", "tab"],
		["offset", "", "offset"],
		["offset", "abc", "offset"],
		["offset", "-20", "offset"],
		["offset", "1.5", "offset"],
		["mode", "hybrid", "wordsOnly"],
		["mode", "", "wordsOnly"],
	])("uses the default for %s=%j and keeps the rest", (param, value, key) => {
		const params = new URLSearchParams({
			q: "a",
			tab: "topics",
			offset: "40",
			mode: "keyword",
		});
		params.set(param, value);

		expect(parseSearchState(params)).toEqual({
			q: "a",
			tab: "topics",
			offset: 40,
			wordsOnly: true,
			[key]: DEFAULTS[key],
		});
	});

	it("reads the offset of the last page the API has", () => {
		const params = new URLSearchParams({ offset: String(MAX_OFFSET) });

		expect(parseSearchState(params).offset).toBe(MAX_OFFSET);
	});

	it.each([MAX_OFFSET + PAGE_SIZE, Number.MAX_SAFE_INTEGER, "9".repeat(20)])(
		"never goes past the last page the API has: %s",
		(offset) => {
			const params = new URLSearchParams({ offset: String(offset) });
			const parsed = parseSearchState(params).offset;

			expect(parsed).toBeGreaterThanOrEqual(0);
			expect(Math.floor(parsed / PAGE_SIZE) + 1).toBeLessThanOrEqual(
				MAX_CURSOR,
			);
		},
	);
});

describe("searchStateQuery", () => {
	it.each<[Parameters<typeof searchStateQuery>[0], string]>([
		[{ q: "" }, ""],
		[{ q: "a" }, "?q=a"],
		[{ ...DEFAULTS, q: "a" }, "?q=a"],
	])("leaves out the defaults of %j", (state, expected) => {
		expect(searchStateQuery(state)).toBe(expected);
	});

	it("names the parameters", () => {
		const query = searchStateQuery({
			q: "a",
			tab: "topics",
			offset: 40,
			wordsOnly: true,
		});

		expect(Object.fromEntries(new URLSearchParams(query))).toEqual({
			q: "a",
			tab: "topics",
			offset: "40",
			mode: "keyword",
		});
	});

	it.each<SearchState>([
		...SEARCH_TABS.map((tab) => ({ ...DEFAULTS, q: "a", tab })),
		{ q: "R&D #1", tab: "topics", offset: 40, wordsOnly: true },
		{ ...DEFAULTS, q: "a+b = 50%?" },
		{ ...DEFAULTS, q: "%26 is not &" },
		{ ...DEFAULTS, q: `"solar power" AND 'wind'` },
		{ ...DEFAULTS, q: "Énergie 日本 😀" },
	])("round-trips %j through a URL", (state) => {
		const url = new URL(
			`/search${searchStateQuery(state)}`,
			"http://localhost",
		);

		expect(url.hash).toBe("");
		expect(parseSearchState(url.searchParams)).toEqual(state);
	});
});

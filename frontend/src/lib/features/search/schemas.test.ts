import { describe, expect, it } from "vitest";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import {
	type SimilarExample,
	similarSearchQuery,
} from "#lib/features/common/search-links.ts";
import {
	addCriterion,
	MAX_SEARCH_CRITERIA,
	parseSearchState,
	removeCriterion,
	requireCriterion,
	SEARCH_TABS,
	type SearchCriterion,
	searchStateQuery,
	type SearchState,
} from "#lib/features/search/schemas.ts";

const DEFAULTS: SearchState = {
	q: "",
	required: false,
	criteria: [],
	tab: "documents",
	offset: 0,
	wordsOnly: false,
};

const text = (q: string, required = false): SearchCriterion => ({
	type: "text",
	q,
	required,
});
const topic = (name: string, required = false): SearchCriterion => ({
	type: "topic",
	name,
	required,
});
const entity = (kbEntityId: number, required = false): SearchCriterion => ({
	type: "kb_entity",
	kbEntityId,
	required,
});
const similarDocument = (
	documentId: string,
	required = false,
): SearchCriterion => ({ type: "similar_document", documentId, required });
const similarSentence = (
	sentenceId: string,
	documentId: string,
	required = false,
): SearchCriterion => ({
	type: "similar_sentence",
	sentenceId,
	documentId,
	required,
});
const topics = (count: number) =>
	Array.from({ length: count }, (_, index) => topic(`Topic ${index}`));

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
		["q=a&q_required=true", { q: "a", required: true }],
		["q=a&q_required=yes", { q: "a" }],
		[
			"c=topic!:Climate&c=text:++solar+power+&c=entity:12",
			{
				criteria: [
					topic("Climate", true),
					text("solar power"),
					entity(12),
				],
			},
		],
		// Only the first colon separates, and only text is trimmed.
		[
			"c=topic:EU:+Energy!:+law&c=topic:+Climate",
			{ criteria: [topic("EU: Energy!: law"), topic(" Climate")] },
		],
		[
			`c=entity:${Number.MAX_SAFE_INTEGER}`,
			{ criteria: [entity(Number.MAX_SAFE_INTEGER)] },
		],
		[
			"c=document:d1&c=document!:d2&c=sentence:s1/d1&c=sentence!:s2/d1",
			{
				criteria: [
					similarDocument("d1"),
					similarDocument("d2", true),
					similarSentence("s1", "d1"),
					similarSentence("s2", "d1", true),
				],
			},
		],
		// Only the first colon and the first slash separate.
		[
			"c=document:a:b/c&c=sentence:s:1/a:b/c",
			{
				criteria: [
					similarDocument("a:b/c"),
					similarSentence("s:1", "a:b/c"),
				],
			},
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
			...DEFAULTS,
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

describe("criteria in a URL", () => {
	it.each([
		"",
		"Climate",
		"topic",
		":Climate",
		"article:12",
		"Topic:Climate",
		"constructor:Climate",
		"topic:",
		"topic!:",
		"topic:   ",
		"text:",
		"text:   ",
		"entity:",
		"entity:0",
		"entity:-1",
		"entity:1.5",
		"entity:abc",
		"entity:9007199254740992",
		"document:",
		"document!:",
		"document:   ",
		"sentence:",
		"sentence:s1",
		"sentence:/",
		"sentence:s1/",
		"sentence:s1/  ",
		"sentence:/d1",
		"sentence!:  /d1",
	])("ignores %j and keeps the rest", (invalid) => {
		const params = new URLSearchParams([
			["q", "a"],
			["c", "topic:Energy"],
			["c", invalid],
			["c", "entity!:7"],
		]);

		expect(parseSearchState(params)).toEqual({
			...DEFAULTS,
			q: "a",
			criteria: [topic("Energy"), entity(7, true)],
		});
	});

	it("ignores a text that is longer than the API allows, in code points", () => {
		const longest = "😀".repeat(500);
		const params = new URLSearchParams([
			// The spaces around it do not count.
			["c", `text:  ${longest}  `],
			["c", `text:${longest}x`],
		]);

		expect(parseSearchState(params).criteria).toEqual([text(longest)]);
	});

	it.each<[string, Partial<SearchState>]>([
		[
			"c=topic:x&c=entity:1&c=topic!:x&c=topic:x&c=entity:1",
			{ criteria: [topic("x", true), entity(1)] },
		],
		["c=text:x&c=text:+x+", { criteria: [text("x")] }],
		[
			"q=x&c=text!:x&c=topic:x",
			{ q: "x", required: true, criteria: [topic("x")] },
		],
		["q=x&q_required=true&c=text:x", { q: "x", required: true }],
		// The same value of another kind, or a name that the API tells apart, is no duplicate.
		[
			"c=topic:1&c=text:1&c=entity:1&c=topic:x&c=topic:X",
			{
				criteria: [
					topic("1"),
					text("1"),
					entity(1),
					topic("x"),
					topic("X"),
				],
			},
		],
		[
			"c=document:a&c=sentence:a/a&c=document!:a&c=sentence:a/a&c=topic:a",
			{
				criteria: [
					similarDocument("a", true),
					similarSentence("a", "a"),
					topic("a"),
				],
			},
		],
	])("merges duplicates in %j into the first", (search, expected) => {
		expect(parseSearchState(new URLSearchParams(search))).toEqual({
			...DEFAULTS,
			...expected,
		});
	});

	it.each(["", "a"])(
		"keeps the first 20 added criteria with the query %j",
		(q) => {
			const params = new URLSearchParams({ q });
			// Ignored and repeated values take no place.
			params.append("c", "nothing");
			params.append("c", "topic:Topic 0");
			for (let index = 0; index < 25; index++) {
				params.append("c", `topic:Topic ${index}`);
			}

			expect(parseSearchState(params)).toEqual({
				...DEFAULTS,
				q,
				criteria: topics(20),
			});
		},
	);
});

describe("addCriterion", () => {
	it.each<[Partial<SearchState>, SearchCriterion]>([
		[{}, text("x")],
		[{ q: "a", criteria: [topic("x")] }, topic("X")],
		[{ q: "x", criteria: [topic("x"), entity(2)] }, entity(1)],
		[{ criteria: topics(MAX_SEARCH_CRITERIA - 1) }, entity(1)],
		[{ q: "a", criteria: topics(MAX_SEARCH_CRITERIA - 2) }, entity(1)],
	])("puts the criterion at the end of %j", (changes, criterion) => {
		const state = { ...DEFAULTS, ...changes };

		expect(addCriterion(state, criterion)).toEqual({
			...state,
			criteria: [...state.criteria, criterion],
		});
	});

	it.each<[string, Partial<SearchState>, SearchCriterion]>([
		["a topic", { criteria: [topic("x", true)] }, topic("x")],
		["an entity", { criteria: [entity(1, true)] }, entity(1)],
		["a text", { criteria: [text("x")] }, text("x")],
		["the text of the search box", { q: "x" }, text("x")],
		[
			"a criterion past the limit",
			{ criteria: topics(MAX_SEARCH_CRITERIA) },
			entity(1),
		],
		[
			"a criterion past the limit, which counts the search box",
			{ q: "a", criteria: topics(MAX_SEARCH_CRITERIA - 1) },
			entity(1),
		],
	])("changes nothing for %s", (_name, changes, criterion) => {
		const state = { ...DEFAULTS, ...changes };

		expect(addCriterion(state, criterion)).toEqual(state);
	});
});

describe("removeCriterion and requireCriterion", () => {
	// Positions count the text of the search box only if there is one.
	it.each([
		["", 0],
		["a", 1],
	])("change the added criterion with the query %j", (q, first) => {
		const state = { ...DEFAULTS, q, criteria: [topic("x"), entity(1)] };

		expect(removeCriterion(state, first)).toEqual({
			criteria: [entity(1)],
		});
		expect(requireCriterion(state, first + 1, true)).toEqual({
			criteria: [topic("x"), entity(1, true)],
		});
	});
});

describe("a link to a search with an example", () => {
	it.each<[SimilarExample, SearchCriterion]>([
		[{ documentId: "d1" }, similarDocument("d1")],
		[
			{ documentId: "a&b #1/2+é%26", sentenceId: "s?=&#+ 日本" },
			similarSentence("s?=&#+ 日本", "a&b #1/2+é%26"),
		],
	])("is read as only that criterion: %j", (example, criterion) => {
		expect(
			parseSearchState(new URLSearchParams(similarSearchQuery(example))),
		).toEqual({ ...DEFAULTS, criteria: [criterion] });
	});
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
			required: true,
			criteria: [
				topic("Climate", true),
				text("x: y"),
				entity(12),
				similarDocument("d1", true),
				similarSentence("s1", "d1"),
			],
			tab: "topics",
			offset: 40,
			wordsOnly: true,
		});
		const params = new URLSearchParams(query);

		expect(params.getAll("c")).toEqual([
			"topic!:Climate",
			"text:x: y",
			"entity:12",
			"document!:d1",
			"sentence:s1/d1",
		]);
		params.delete("c");
		expect(Object.fromEntries(params)).toEqual({
			q: "a",
			q_required: "true",
			tab: "topics",
			offset: "40",
			mode: "keyword",
		});
	});

	it.each<SearchState>([
		...SEARCH_TABS.map((tab) => ({ ...DEFAULTS, q: "a", tab })),
		{
			q: "R&D #1",
			required: true,
			criteria: [
				topic("R&D #1: a+b = 50%?", true),
				topic(" !:<b>日本</b> "),
				text(`"solar power" AND 'wind'`),
				entity(12, true),
				similarDocument("a&b #1/2+é%26"),
				similarSentence("s?=&#+ 日本", "a&b #1/2+é%26", true),
			],
			tab: "topics",
			offset: 40,
			wordsOnly: true,
		},
		// One more than the API accepts, until the user removes one.
		{ ...DEFAULTS, q: "a", criteria: topics(20) },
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

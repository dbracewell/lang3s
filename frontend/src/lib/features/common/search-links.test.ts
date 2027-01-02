import { describe, expect, it } from "vitest";
import {
	documentSentenceQuery,
	similarSearchQuery,
	type SimilarExample,
} from "#lib/features/common/search-links.ts";

const paramsOf = (path: string, query: string) => {
	const url = new URL(`${path}${query}`, "http://localhost");
	expect(url.pathname).toBe(path);
	expect(url.hash).toBe("");
	return [...url.searchParams];
};

describe("similarSearchQuery", () => {
	// No other parameter, so the search has no other criterion and opens the Documents tab.
	it.each<[SimilarExample, string]>([
		[{ documentId: "d1" }, "document:d1"],
		[{ documentId: "d1", sentenceId: "s1" }, "sentence:s1/d1"],
		[{ documentId: "a&b #1/2+é%26" }, "document:a&b #1/2+é%26"],
		[
			{ documentId: "a&b #1/2+é%26", sentenceId: "s?=&#+ 日本" },
			"sentence:s?=&#+ 日本/a&b #1/2+é%26",
		],
	])("searches with only %j", (example, criterion) => {
		expect(paramsOf("/search", similarSearchQuery(example))).toEqual([
			["c", criterion],
		]);
	});
});

describe("documentSentenceQuery", () => {
	it.each(["s1", "a&b #1/2+é%26=日本"])("holds the id %j", (id) => {
		expect(paramsOf("/documents/d1", documentSentenceQuery(id))).toEqual([
			["sentence", id],
		]);
	});
});

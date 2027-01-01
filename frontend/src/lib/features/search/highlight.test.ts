import { describe, expect, it } from "vitest";
import { splitByRanges } from "#lib/features/search/highlight.ts";

/** The parts as one string with highlights in brackets. Touching highlights count as one. */
function marked(text: string, ranges: [number, number][]): string {
	const parts = splitByRanges(
		text,
		ranges.map(([start, end]) => ({ start, end })),
	);
	expect(parts.map((part) => part.text)).not.toContain("");
	return parts
		.map((part) => (part.highlighted ? `[${part.text}]` : part.text))
		.join("")
		.replaceAll("][", "");
}

describe("splitByRanges", () => {
	it("splits a text into plain and highlighted parts", () => {
		expect(
			splitByRanges("solar and wind power", [
				{ start: 0, end: 5 },
				{ start: 10, end: 14 },
			]),
		).toEqual([
			{ text: "solar", highlighted: true },
			{ text: " and ", highlighted: false },
			{ text: "wind", highlighted: true },
			{ text: " power", highlighted: false },
		]);
	});

	it.each<[string, string, [number, number][], string]>([
		["no ranges", "abcdef", [], "abcdef"],
		["an empty text", "", [[0, 3]], ""],
		["the whole text", "abcdef", [[0, 6]], "[abcdef]"],
		// The first emoji is 3 code points and 5 UTF-16 units, the second 1 and 2.
		["emoji", "👩‍💻 likes 😀 code", [[12, 16]], "👩‍💻 likes 😀 [code]"],
		["a highlighted emoji", "a 😀 b", [[2, 3]], "a [😀] b"],
		[
			"unsorted ranges",
			"abcdef",
			[
				[4, 5],
				[1, 2],
			],
			"a[b]cd[e]f",
		],
		[
			"overlapping ranges",
			"abcdef",
			[
				[1, 3],
				[2, 5],
			],
			"a[bcde]f",
		],
		[
			"a range inside another",
			"abcdef",
			[
				[0, 5],
				[1, 2],
			],
			"[abcde]f",
		],
		[
			"touching ranges",
			"abcdef",
			[
				[1, 3],
				[3, 4],
			],
			"a[bcd]ef",
		],
		["a range past the end", "abcdef", [[4, 99]], "abcd[ef]"],
		["a range outside the text", "abcdef", [[50, 60]], "abcdef"],
		["a negative start", "abcdef", [[-3, 2]], "[ab]cdef"],
		["a negative range", "abcdef", [[-3, -1]], "abcdef"],
		["an empty range", "abcdef", [[2, 2]], "abcdef"],
		["a reversed range", "abcdef", [[4, 2]], "abcdef"],
		// Ranges count the unsafe characters, which are then removed.
		["unsafe characters", "\u202Ea\u0007bc", [[3, 4]], "a[b]c"],
		["a range of unsafe characters", "a\u2066\u0007b", [[1, 3]], "ab"],
	])("handles %s", (_name, text, ranges, expected) => {
		expect(marked(text, ranges)).toBe(expected);
	});
});

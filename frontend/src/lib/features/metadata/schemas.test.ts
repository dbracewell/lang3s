import {
	metadataSortBySchema,
	parseMetadataSort,
	sortMetadataRows,
} from "#lib/features/metadata/schemas.ts";
import { describe, expect, it } from "vitest";

// Story 098-metadata-table-sorting-pagination.
//   criterion 1: ties are broken by Source, then Name, ascending.
//   criterion 2: the rows are sorted in the browser over every definition; a missing formatter sorts as "".
//   criterion 3: the sort lives in the `sort` (source, name, dataType, formatter) and `dir` (asc, desc) search
//                params; a missing or invalid value falls back (each one on its own) to source and asc.

type Row = {
	source: string;
	name: string;
	dataType: string;
	formatter: string | null | undefined;
};

const row = (
	source: string,
	name: string,
	dataType: string,
	formatter: string | null | undefined = null,
): Row => ({ source, name, dataType, formatter });

const key = (r: Row) => `${r.source}/${r.name}`;

describe("metadataSortBySchema (criterion 3)", () => {
	it.each(["source", "name", "dataType", "formatter"])(
		"accepts %s",
		(value) => {
			expect(metadataSortBySchema.safeParse(value).success).toBe(true);
		},
	);

	it.each(["id", "data_type", "Source", "", "createdAt", 1, null, undefined])(
		"rejects %j",
		(value) => {
			expect(metadataSortBySchema.safeParse(value).success).toBe(false);
		},
	);
});

describe("parseMetadataSort (criterion 3)", () => {
	const parse = (search: string) =>
		parseMetadataSort(new URLSearchParams(search));

	it("defaults to source asc without sort params", () => {
		expect(parse("")).toEqual({ sortBy: "source", sortDirection: "asc" });
		expect(parse("offset=20&edit=true")).toEqual({
			sortBy: "source",
			sortDirection: "asc",
		});
	});

	it.each([
		["sort=source&dir=desc", "source", "desc"],
		["sort=name&dir=asc", "name", "asc"],
		["sort=name&dir=desc", "name", "desc"],
		["sort=dataType&dir=asc", "dataType", "asc"],
		["sort=formatter&dir=desc", "formatter", "desc"],
		["offset=40&sort=dataType&dir=desc", "dataType", "desc"],
	])("passes valid ?%s through", (search, sortBy, sortDirection) => {
		expect(parse(search)).toEqual({ sortBy, sortDirection });
	});

	it.each([
		["sort=bogus&dir=sideways", "source", "asc"],
		["sort=&dir=", "source", "asc"],
		["sort=data_type&dir=desc", "source", "desc"],
		["sort=Name&dir=desc", "source", "desc"],
		["dir=desc", "source", "desc"],
		["sort=name&dir=sideways", "name", "asc"],
		["sort=formatter&dir=DESC", "formatter", "asc"],
		["sort=dataType", "dataType", "asc"],
	])("?%s falls back per param to %s %s", (search, sortBy, sortDirection) => {
		expect(parse(search)).toEqual({ sortBy, sortDirection });
	});
});

describe("sortMetadataRows (criteria 1 and 2)", () => {
	const rows: Row[] = [
		row("sentences", "bravo", "int", "fmt_c"),
		row("documents", "delta", "string", null),
		row("annotations", "alpha", "float", "fmt_a"),
		row("documents", "charlie", "boolean", "fmt_b"),
		row("annotations", "echo", "date", undefined),
	];

	it("sorts by source ascending, then name", () => {
		expect(sortMetadataRows(rows, "source", "asc").map(key)).toEqual([
			"annotations/alpha",
			"annotations/echo",
			"documents/charlie",
			"documents/delta",
			"sentences/bravo",
		]);
	});

	it("sorts by source descending, breaking ties by name ascending", () => {
		expect(sortMetadataRows(rows, "source", "desc").map(key)).toEqual([
			"sentences/bravo",
			"documents/charlie",
			"documents/delta",
			"annotations/alpha",
			"annotations/echo",
		]);
	});

	it("sorts by name ascending and descending", () => {
		expect(
			sortMetadataRows(rows, "name", "asc").map((r) => r.name),
		).toEqual(["alpha", "bravo", "charlie", "delta", "echo"]);
		expect(
			sortMetadataRows(rows, "name", "desc").map((r) => r.name),
		).toEqual(["echo", "delta", "charlie", "bravo", "alpha"]);
	});

	it("sorts by data type ascending and descending", () => {
		expect(
			sortMetadataRows(rows, "dataType", "asc").map((r) => r.dataType),
		).toEqual(["boolean", "date", "float", "int", "string"]);
		expect(
			sortMetadataRows(rows, "dataType", "desc").map((r) => r.dataType),
		).toEqual(["string", "int", "float", "date", "boolean"]);
	});

	it("sorts by formatter, treating null and undefined as an empty string", () => {
		expect(sortMetadataRows(rows, "formatter", "asc").map(key)).toEqual([
			// null and undefined formatters tie on "" and fall back to source, then name.
			"annotations/echo",
			"documents/delta",
			"annotations/alpha",
			"documents/charlie",
			"sentences/bravo",
		]);
		expect(sortMetadataRows(rows, "formatter", "desc").map(key)).toEqual([
			"sentences/bravo",
			"documents/charlie",
			"annotations/alpha",
			"annotations/echo",
			"documents/delta",
		]);
	});

	describe("missing formatters against formatters that sort low in code-unit order", () => {
		// "%" (0x25) and "2" (0x32) sort before letters, so only a true "" fallback puts missing formatters first.
		const realistic: Row[] = [
			row("sentences", "s1", "date", "%Y-%m-%d"),
			row("documents", "d1", "int", "2"),
			row("documents", "d2", "string", null),
			row("annotations", "a1", "string", undefined),
			row("documents", "c0", "string", ""),
		];

		it("sorts null, undefined and empty formatters first ascending, tied by source then name", () => {
			expect(
				sortMetadataRows(realistic, "formatter", "asc").map(key),
			).toEqual([
				"annotations/a1",
				"documents/c0",
				"documents/d2",
				"sentences/s1",
				"documents/d1",
			]);
		});

		it("sorts null, undefined and empty formatters last descending, tied by source then name", () => {
			expect(
				sortMetadataRows(realistic, "formatter", "desc").map(key),
			).toEqual([
				"documents/d1",
				"sentences/s1",
				"annotations/a1",
				"documents/c0",
				"documents/d2",
			]);
		});
	});

	describe("ties", () => {
		const tied: Row[] = [
			row("sentences", "zulu", "int"),
			row("documents", "yankee", "int"),
			row("documents", "xray", "int"),
			row("annotations", "zulu", "int"),
			row("annotations", "whiskey", "string"),
		];

		it("breaks data type ties by source, then name, ascending", () => {
			expect(sortMetadataRows(tied, "dataType", "asc").map(key)).toEqual([
				"annotations/zulu",
				"documents/xray",
				"documents/yankee",
				"sentences/zulu",
				"annotations/whiskey",
			]);
		});

		it("keeps the tie-break ascending when the direction is descending", () => {
			expect(sortMetadataRows(tied, "dataType", "desc").map(key)).toEqual(
				[
					"annotations/whiskey",
					"annotations/zulu",
					"documents/xray",
					"documents/yankee",
					"sentences/zulu",
				],
			);
		});

		it("breaks name ties by source ascending in either direction", () => {
			expect(sortMetadataRows(tied, "name", "asc").map(key)).toEqual([
				"annotations/whiskey",
				"documents/xray",
				"documents/yankee",
				"annotations/zulu",
				"sentences/zulu",
			]);
			expect(sortMetadataRows(tied, "name", "desc").map(key)).toEqual([
				"annotations/zulu",
				"sentences/zulu",
				"documents/yankee",
				"documents/xray",
				"annotations/whiskey",
			]);
		});

		it("breaks formatter ties (all missing) by source, then name, ascending in either direction", () => {
			const expected = [
				"annotations/whiskey",
				"annotations/zulu",
				"documents/xray",
				"documents/yankee",
				"sentences/zulu",
			];
			expect(sortMetadataRows(tied, "formatter", "asc").map(key)).toEqual(
				expected,
			);
			expect(
				sortMetadataRows(tied, "formatter", "desc").map(key),
			).toEqual(expected);
		});
	});

	it("returns a new array and leaves the input untouched", () => {
		const input = [...rows];
		const before = input.map(key);

		const sorted = sortMetadataRows(input, "name", "desc");

		expect(sorted).not.toBe(input);
		expect(input.map(key)).toEqual(before);
		expect(sorted).toHaveLength(input.length);
	});

	it("keeps the extra fields of each row", () => {
		const extended = [
			{ ...row("documents", "b", "int"), id: "2" },
			{ ...row("documents", "a", "int"), id: "1" },
		];

		const sorted = sortMetadataRows(extended, "name", "asc");

		expect(sorted.map((r) => r.id)).toEqual(["1", "2"]);
		expect(sorted[0]).toBe(extended[1]);
	});

	it("returns an empty array for no rows", () => {
		expect(sortMetadataRows([], "source", "asc")).toEqual([]);
	});
});

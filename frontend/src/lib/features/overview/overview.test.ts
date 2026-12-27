import { describe, expect, it } from "vitest";
import type { KbEntitySummary } from "#lib/clients/core/types.gen.ts";
import {
	coverage,
	entityItems,
	matrixAxes,
	matrixCells,
	networkEdges,
	networkNodes,
	panelStatus,
	topicItems,
	typeNodes,
} from "#lib/features/overview/overview.ts";

const kbHref = (id: number) => `/kb/${id}`;
const topicHref = (topic: string) => `/topic/${topic}`;

function entity(
	id: number,
	extra: Partial<KbEntitySummary> = {},
): KbEntitySummary {
	return {
		id,
		canonical_name: `Entity ${id}`,
		ontology_path: "ALL.Entity.Physical.Person",
		ontology_name: "Person",
		color: "GREEN",
		aliases: [],
		mention_count: 1,
		document_count: 99,
		...extra,
	};
}

describe("topicItems", () => {
	it("keeps the order and gives each topic an id, label, value and link", () => {
		expect(
			topicItems(
				[
					{ display: "Trade", value: 3 },
					{ display: "Climate", value: 40 },
				],
				topicHref,
			),
		).toEqual([
			{ id: "Trade", label: "Trade", value: 3, href: "/topic/Trade" },
			{
				id: "Climate",
				label: "Climate",
				value: 40,
				href: "/topic/Climate",
			},
		]);
	});

	it("keeps ids and links unique when topics differ only in stripped characters", () => {
		expect(
			topicItems(
				[
					{ display: "Climate", value: 2 },
					{ display: "Cli\u202Emate\u0007", value: 1 },
				],
				topicHref,
			),
		).toEqual([
			{
				id: "Climate",
				label: "Climate",
				value: 2,
				href: "/topic/Climate",
			},
			{
				id: "Cli\u202Emate\u0007",
				label: "Climate",
				value: 1,
				href: "/topic/Cli\u202Emate\u0007",
			},
		]);
	});

	it("returns no items for no topics", () => {
		expect(topicItems([], topicHref)).toEqual([]);
	});
});

describe("entityItems", () => {
	it("keeps the order and maps name, type, colour, mentions and link", () => {
		expect(
			entityItems(
				[
					entity(7, { canonical_name: "Jane Doe", mention_count: 3 }),
					entity(5, {
						canonical_name: "Acme",
						ontology_name: "Organization",
						color: "SKYBLUE",
						mention_count: 14,
					}),
				],
				kbHref,
			),
		).toEqual([
			{
				id: "7",
				label: "Jane Doe",
				group: "Person",
				color: "var(--color-green-500)",
				value: 3,
				href: "/kb/7",
			},
			{
				id: "5",
				label: "Acme",
				group: "Organization",
				color: "var(--color-sky-500)",
				value: 14,
				href: "/kb/5",
			},
		]);
	});

	it.each([null, undefined])(
		"uses the default ontology colour when the colour is %j",
		(color) => {
			expect(entityItems([entity(1, { color })], kbHref)[0].color).toBe(
				"var(--color-yellow-500)",
			);
		},
	);

	it("strips control and bidi characters from the name and type", () => {
		const [item] = entityItems(
			[
				entity(1, {
					canonical_name: "Ac\u2066me\u0007",
					ontology_name: "Organ\u202Eization\u0000",
				}),
			],
			kbHref,
		);

		expect(item).toMatchObject({ label: "Acme", group: "Organization" });
	});
});

describe("typeNodes", () => {
	const organization = {
		path: "ALL.Entity.Organization",
		parent_path: "ALL.Entity",
		name: "Organization",
		color: "SKYBLUE",
		mention_count: 14,
	};

	it("maps path, parent, name, colour and mentions, keeping nodes without mentions", () => {
		const entityNode = {
			path: "ALL.Entity",
			parent_path: null,
			name: "Entity",
			color: "GREEN",
			mention_count: 0,
		};

		expect(typeNodes([entityNode, organization])).toEqual([
			{
				id: "ALL.Entity",
				parentId: null,
				label: "Entity",
				color: "var(--color-green-500)",
				value: 0,
			},
			{
				id: "ALL.Entity.Organization",
				parentId: "ALL.Entity",
				label: "Organization",
				color: "var(--color-sky-500)",
				value: 14,
			},
		]);
	});

	it("links each node by its path when given a link", () => {
		const [node] = typeNodes([organization], (path) => `/types/${path}`);

		expect(node.href).toBe("/types/ALL.Entity.Organization");
	});

	it("strips control and bidi characters from the name", () => {
		const [node] = typeNodes([
			{ ...organization, name: "Organ\u202Eization\u0000" },
		]);

		expect(node.label).toBe("Organization");
	});
});

describe("networkNodes", () => {
	const acme = {
		kb_id: 5,
		name: "Acme",
		ontology_name: "Organization",
		color: "SKYBLUE",
		mention_count: 14,
	};

	it("keeps the order and maps id, name, type, colour, mentions and link", () => {
		const jane = {
			kb_id: 7,
			name: "Jane Doe",
			ontology_name: "Person",
			// The type is no longer in the ontology.
			color: null,
			mention_count: 3,
		};

		expect(networkNodes([jane, acme], kbHref)).toEqual([
			{
				id: "7",
				label: "Jane Doe",
				group: "Person",
				color: "var(--color-yellow-500)",
				value: 3,
				href: "/kb/7",
			},
			{
				id: "5",
				label: "Acme",
				group: "Organization",
				color: "var(--color-sky-500)",
				value: 14,
				href: "/kb/5",
			},
		]);
	});

	it("strips control and bidi characters from the name and type", () => {
		const [node] = networkNodes(
			[
				{
					...acme,
					name: "Ac\u2066me\u0007",
					ontology_name: "Organ\u202Eization\u0000",
				},
			],
			kbHref,
		);

		expect(node).toMatchObject({ label: "Acme", group: "Organization" });
	});
});

describe("networkEdges", () => {
	it("keeps the order and maps both ids and the shared sentences", () => {
		expect(
			networkEdges([
				{ source: 5, target: 7, shared_sentence_count: 9 },
				{ source: 1, target: 12, shared_sentence_count: 2 },
			]),
		).toEqual([
			{ source: "5", target: "7", weight: 9 },
			{ source: "1", target: "12", weight: 2 },
		]);
	});
});

describe("matrixAxes", () => {
	it("keeps the order and gives topics their raw name and entities their id as id, with safe labels", () => {
		expect(
			matrixAxes({
				topics: ["Trade", "Climate", "Cli\u202Emate\u0007"],
				entities: [
					{ kb_id: 7, name: "Jane Doe" },
					{ kb_id: 5, name: "Ac\u2066me\u0000" },
				],
				cells: [],
			}),
		).toEqual({
			rows: [
				{ id: "Trade", label: "Trade" },
				{ id: "Climate", label: "Climate" },
				{ id: "Cli\u202Emate\u0007", label: "Climate" },
			],
			columns: [
				{ id: "7", label: "Jane Doe" },
				{ id: "5", label: "Acme" },
			],
		});
	});
});

describe("matrixCells", () => {
	it("maps each cell by its axis ids, linked unless documents can't be filtered by the topic", () => {
		// Two UTF-16 units each, but the API counts characters.
		const longest = "\u{1D11E}".repeat(255);
		const tooLong = "x".repeat(256);
		const topics = ["Cli\u202Emate\u0007", longest, tooLong];

		expect(
			matrixCells(
				{
					topics,
					entities: [{ kb_id: 7, name: "Jane Doe" }],
					cells: topics.map((topic, index) => ({
						topic,
						kb_id: 7,
						sentence_count: index + 3,
					})),
				},
				(topic, kbId) => `/${topic}/${kbId}`,
			),
		).toEqual([
			{
				row: "Cli\u202Emate\u0007",
				column: "7",
				value: 3,
				href: "/Cli\u202Emate\u0007/7",
			},
			{ row: longest, column: "7", value: 4, href: `/${longest}/7` },
			{ row: tooLong, column: "7", value: 5 },
		]);
	});
});

describe("coverage", () => {
	it.each<[number, number, string | null]>([
		[0, 0, null],
		[0, 1000, "0%"],
		[1, 1000, "<1%"],
		[6, 1000, "<1%"],
		[1, 100, "1%"],
		[1, 3, "33%"],
		[2, 3, "67%"],
		[820, 1000, "82%"],
		[99, 100, "99%"],
		[991, 1000, ">99%"],
		[999, 1000, ">99%"],
		[1000, 1000, "100%"],
	])("%d of %d is %j", (part, total, expected) => {
		expect(coverage(part, total)).toBe(expected);
	});
});

describe("panelStatus", () => {
	it.each<[string[] | undefined, boolean, string]>([
		[undefined, false, "loading"],
		[undefined, true, "error"],
		[[], false, "empty"],
		[["a"], false, "ready"],
		// A failed background refresh keeps the loaded data.
		[[], true, "empty"],
		[["a"], true, "ready"],
	])("with data %j and isError %j is %s", (data, isError, expected) => {
		expect(
			panelStatus({ data, isError }, (items) => items.length === 0),
		).toBe(expected);
	});
});

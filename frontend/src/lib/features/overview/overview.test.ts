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
	startingPoints,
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

describe("startingPoints", () => {
	type Data = Parameters<typeof startingPoints>[0];

	const hrefs = {
		topic: topicHref,
		entity: kbHref,
		entityType: (path: string) => `/types/${path}`,
	};
	const node = (kb_id: number, name: string, mention_count: number) => ({
		kb_id,
		name,
		ontology_name: "Person",
		color: "GREEN",
		mention_count,
	});
	const edge = (
		source: number,
		target: number,
		shared_sentence_count: number,
	) => ({ source, target, shared_sentence_count });
	const type = (name: string, mention_count: number) => ({
		path: `ALL.${name}`,
		parent_path: "ALL",
		name,
		color: "GREEN",
		mention_count,
	});

	// The highest value is never the first or the last.
	const data = {
		topics: [
			{ display: "Trade", value: 300 },
			{ display: "Climate", value: 4500 },
			{ display: "Health", value: 70 },
		],
		entities: [
			entity(7, { canonical_name: "Jane Doe", mention_count: 30 }),
			entity(5, { canonical_name: "Acme Corp", mention_count: 1400 }),
			entity(9, { canonical_name: "John Roe", mention_count: 3 }),
		],
		network: {
			nodes: [
				node(7, "Jane Doe", 30),
				node(9, "John Roe", 40),
				node(5, "Acme Corp", 1400),
			],
			edges: [edge(5, 7, 2), edge(7, 9, 1200), edge(5, 9, 11)],
		},
		entityTypes: [
			type("Entity", 0),
			type("Organization", 3000),
			type("Person", 2000),
		],
	} satisfies Data;

	it("picks the highest value of each source, in a fixed order, with its numbers and link", () => {
		const [topic, mentions, shared, direct] = [4500, 1400, 1200, 3000].map(
			(value) => value.toLocaleString(),
		);

		expect(startingPoints(data, hrefs)).toEqual([
			{
				id: "topic",
				text: `The largest topic is Climate, with ${topic} sentences.`,
				href: "/topic/Climate",
			},
			{
				id: "entity",
				text: `The most mentioned entity is Acme Corp, with ${mentions} mentions.`,
				href: "/kb/5",
			},
			{
				// The entity with more mentions comes first, whichever end of the edge it is.
				id: "pair",
				text: `Among the top entities, John Roe and Jane Doe share the most sentences: ${shared}.`,
				href: "/kb/9",
			},
			{
				id: "type",
				text: `The most common entity type is Organization, with ${direct} direct mentions.`,
				href: "/types/ALL.Organization",
			},
		]);
	});

	it("picks the first one listed on a tie, and uses the singular for 1", () => {
		const points = startingPoints(
			{
				topics: [
					{ display: "Trade", value: 1 },
					{ display: "Climate", value: 1 },
				],
				entities: [
					entity(7, { canonical_name: "Jane Doe" }),
					entity(5, { canonical_name: "Acme Corp" }),
				],
				network: {
					nodes: [
						node(9, "John Roe", 1),
						node(7, "Jane Doe", 1),
						node(5, "Acme Corp", 1),
					],
					// The order of the nodes decides which entity is first, not the edge.
					edges: [edge(5, 7, 1), edge(9, 7, 1)],
				},
				entityTypes: [type("Person", 1), type("Organization", 1)],
			},
			hrefs,
		);

		expect(points.map(({ text, href }) => [text, href])).toEqual([
			["The largest topic is Trade, with 1 sentence.", "/topic/Trade"],
			["The most mentioned entity is Jane Doe, with 1 mention.", "/kb/7"],
			[
				"Among the top entities, Jane Doe and Acme Corp share the most sentences: 1.",
				"/kb/7",
			],
			[
				"The most common entity type is Person, with 1 direct mention.",
				"/types/ALL.Person",
			],
		]);
	});

	it.each<[string, string, Data]>([
		["topic", "not loaded", { topics: undefined }],
		["topic", "empty", { topics: [] }],
		["topic", "0", { topics: [{ display: "Trade", value: 0 }] }],
		[
			"topic",
			"too long to filter by, even with a smaller topic",
			{
				topics: [
					{ display: "Trade", value: 1 },
					{ display: "x".repeat(256), value: 2 },
				],
			},
		],
		["entity", "not loaded", { entities: undefined }],
		["entity", "empty", { entities: [] }],
		["entity", "0", { entities: [entity(7, { mention_count: 0 })] }],
		["pair", "not loaded", { network: undefined }],
		["pair", "empty", { network: { ...data.network, edges: [] } }],
		["pair", "0", { network: { ...data.network, edges: [edge(5, 7, 0)] } }],
		[
			"pair",
			"from an unknown entity",
			{ network: { ...data.network, edges: [edge(99, 7, 2)] } },
		],
		[
			"pair",
			"to an unknown entity",
			{ network: { ...data.network, edges: [edge(7, 99, 2)] } },
		],
		["type", "not loaded", { entityTypes: undefined }],
		["type", "empty", { entityTypes: [] }],
		["type", "0", { entityTypes: [type("Person", 0)] }],
	])("leaves out only the %s when it is %s", (id, _reason, change) => {
		const points = startingPoints({ ...data, ...change }, hrefs);

		expect(points.map((point) => point.id)).toEqual(
			["topic", "entity", "pair", "type"].filter((other) => other !== id),
		);
	});

	it("keeps the longest topic that documents can be filtered by", () => {
		// Two UTF-16 units each, but the API counts characters.
		const longest = "\u{1D11E}".repeat(255);

		expect(
			startingPoints({ topics: [{ display: longest, value: 2 }] }, hrefs),
		).toMatchObject([{ id: "topic", href: `/topic/${longest}` }]);
	});

	it("strips control and bidi characters from the names, but links the raw topic", () => {
		const points = startingPoints(
			{
				topics: [{ display: "Cli\u202Emate\u0007", value: 2 }],
				entities: [
					entity(5, {
						canonical_name: "Ac\u2066me\u0000",
						mention_count: 2,
					}),
				],
				network: {
					nodes: [
						node(5, "Ac\u2066me\u0000", 3),
						node(7, "Jane\u0007 Doe", 2),
					],
					edges: [edge(5, 7, 2)],
				},
				entityTypes: [
					{ ...type("Person", 2), name: "Per\u202Eson\u0000" },
				],
			},
			hrefs,
		);

		expect(points.map(({ text }) => text)).toEqual([
			"The largest topic is Climate, with 2 sentences.",
			"The most mentioned entity is Acme, with 2 mentions.",
			"Among the top entities, Acme and Jane Doe share the most sentences: 2.",
			"The most common entity type is Person, with 2 direct mentions.",
		]);
		expect(points[0].href).toBe("/topic/Cli\u202Emate\u0007");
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

import { describe, expect, it } from "vitest";

import {
	AnnotationColors,
	CONCEPT_COLORS,
	DEFAULT_ENTITY_TYPES,
	ONTOLOGY_ROOT,
	PAGE_SIZE,
} from "#lib/features/common/constants.ts";

// Story 029-ontology-update-concept: pins the shared constants the ontology editor and color picker rely on.

describe("PAGE_SIZE", () => {
	it("is 20", () => {
		expect(PAGE_SIZE).toBe(20);
	});
});

describe("DEFAULT_ENTITY_TYPES", () => {
	it("defaults to Physical and Social_And_Collective entity subtrees", () => {
		expect(DEFAULT_ENTITY_TYPES).toEqual([
			"ALL.Entity.Physical",
			"ALL.Entity.Abstract.Social_And_Collective",
		]);
	});
});

describe("ONTOLOGY_ROOT", () => {
	it('matches the backend root concept name "ALL" (OntologyEntry.root)', () => {
		expect(ONTOLOGY_ROOT).toBe("ALL");
	});
});

describe("AnnotationColors", () => {
	it("maps every color name to its exact Tailwind classes", () => {
		expect(AnnotationColors).toEqual({
			BLUE: "bg-blue-500/30 border-blue-500",
			RED: "bg-red-500/30 border-red-500",
			GREEN: "bg-green-500/30 border-green-500",
			YELLOW: "bg-yellow-500/30 border-yellow-500",
			GRAY: "bg-gray-500/30 border-gray-500",
			INDIGO: "bg-indigo-500/30 border-indigo-500",
			PURPLE: "bg-purple-500/30 border-purple-500",
			SLATE: "bg-slate-500/30 border-slate-500",
			PINK: "bg-pink-500/30 border-pink-500",
			LIME: "bg-lime-500/30 border-lime-500",
			SKYBLUE: "bg-sky-500/30 border-sky-500",
			SKY: "bg-sky-500/30 border-sky-500",
			AMBER: "bg-amber-500/30 border-amber-500",
			ORANGE: "bg-orange-500/30 border-orange-500",
			CYAN: "bg-cyan-500/30 border-cyan-500",
			EMERALD: "bg-emerald-500/30 border-emerald-500",
			FUCHSIA: "bg-fuchsia-500/30 border-fuchsia-500",
			TEAL: "bg-teal-500/30 border-teal-500",
			ROSE: "bg-rose-500/30 border-rose-500",
			STONE: "bg-stone-500/30 border-stone-500",
		});
	});
});

describe("CONCEPT_COLORS", () => {
	it("lists the backend COLOR_NAMES in order (lang3s.core.constants)", () => {
		expect(CONCEPT_COLORS).toEqual([
			"BLUE",
			"RED",
			"GREEN",
			"YELLOW",
			"GRAY",
			"INDIGO",
			"PURPLE",
			"SLATE",
			"PINK",
			"LIME",
			"SKYBLUE",
			"AMBER",
			"ORANGE",
			"CYAN",
			"EMERALD",
			"FUCHSIA",
			"TEAL",
			"ROSE",
			"STONE",
		]);
	});

	it("has a non-empty AnnotationColors class for every entry so the picker can render a swatch", () => {
		for (const color of CONCEPT_COLORS) {
			expect(AnnotationColors[color], color).toEqual(
				expect.stringMatching(/\S/),
			);
		}
	});
});

import { describe, expect, it } from "vitest";
import {
	areAllSectionChecked,
	isPathChecked,
	isPathDisabled,
	isPathHighlighted,
	isSameOrDescendant,
	isSectionParentChecked,
	isStrictDescendant,
	toggleEntryChecked,
	toggleSectionChecked,
} from "./selection.ts";

describe("ontology path matching", () => {
	it("treats identical paths and dot-delimited descendants as same or descendant", () => {
		expect(isSameOrDescendant("ALL.Entity", "ALL.Entity")).toBe(true);
		expect(isSameOrDescendant("ALL.Entity.Person", "ALL.Entity")).toBe(
			true,
		);
		expect(
			isSameOrDescendant("ALL.Entity.Person.Actor", "ALL.Entity"),
		).toBe(true);
	});

	it("does not match sibling prefixes without a dot boundary", () => {
		expect(isSameOrDescendant("ALL.Entity.Person", "ALL.Entity.Per")).toBe(
			false,
		);
		expect(isStrictDescendant("ALL.Entity.Person", "ALL.Entity.Per")).toBe(
			false,
		);
		expect(isSameOrDescendant("ALL.Entities", "ALL.Entity")).toBe(false);
		expect(isStrictDescendant("ALL.Entities", "ALL.Entity")).toBe(false);
	});

	it("identifies strict descendants only when strictly deeper", () => {
		expect(isStrictDescendant("ALL.Entity", "ALL.Entity")).toBe(false);
		expect(isStrictDescendant("ALL.Entity.Person", "ALL.Entity")).toBe(
			true,
		);
	});
});

describe("checked, highlighted, and disabled states", () => {
	const section = [
		{ path: "ALL.Entity.Org" },
		{ path: "ALL.Entity.Per" },
		{ path: "ALL.Entity.Person" },
	];

	it("checks and highlights paths without sibling-prefix bleed", () => {
		expect(isPathChecked("ALL.Entity.Person", ["ALL.Entity.Per"])).toBe(
			false,
		);
		expect(isPathChecked("ALL.Entity.Per", ["ALL.Entity.Per"])).toBe(true);
		expect(isPathHighlighted("ALL.Entity.Person", ["ALL.Entity.Per"])).toBe(
			false,
		);
		expect(isPathHighlighted("ALL.Entity", ["ALL.Entity.Person"])).toBe(
			true,
		);
		expect(
			isPathHighlighted("ALL.Entity.Per.Actor", ["ALL.Entity.Per"]),
		).toBe(true);
	});

	it("keeps section 0 items and Select All enabled when rootNode or an ancestor is checked", () => {
		expect(isPathDisabled("ALL.Entity.Person", ["ALL.Entity"], 0)).toBe(
			false,
		);
		expect(isPathDisabled("ALL.Entity.Person", ["ALL"], 0)).toBe(false);
		expect(isSectionParentChecked(section, ["ALL.Entity"], 0)).toBe(false);
		expect(areAllSectionChecked(section, ["ALL.Entity"])).toBe(true);
	});

	it("disables deeper sections when a strict ancestor is checked", () => {
		expect(
			isPathDisabled("ALL.Entity.Person.Actor", ["ALL.Entity.Person"], 1),
		).toBe(true);
		expect(
			isPathDisabled("ALL.Entity.Person", ["ALL.Entity.Person"], 1),
		).toBe(false);
		expect(
			isPathDisabled("ALL.Entity.Person.Actor", ["ALL.Entity.Per"], 1),
		).toBe(false);
		expect(
			isSectionParentChecked(
				[{ path: "ALL.Entity.Person.Actor" }],
				["ALL.Entity.Person"],
				1,
			),
		).toBe(true);
		expect(
			isSectionParentChecked(
				[{ path: "ALL.Entity.Person.Actor" }],
				["ALL.Entity.Per"],
				1,
			),
		).toBe(false);
	});

	it("returns false for areAllSectionChecked on empty section", () => {
		expect(areAllSectionChecked([], ["ALL.Entity"])).toBe(false);
	});
});

describe("toggleSectionChecked", () => {
	const section = [
		{ path: "ALL.Entity.Org" },
		{ path: "ALL.Entity.Per" },
		{ path: "ALL.Entity.Person" },
	];

	it("clears rootNode when unchecking Select All while preserving outside nodes", () => {
		expect(
			toggleSectionChecked(["ALL.Entity", "ALL.Topic"], section, false),
		).toEqual(["ALL.Topic"]);
	});

	it("clears direct section items and keeps sibling prefixes untouched when unchecking a subset", () => {
		expect(
			toggleSectionChecked(
				["ALL.Entity.Per", "ALL.Entity.Person.Actor", "ALL.Topic"],
				[{ path: "ALL.Entity.Per" }],
				false,
			),
		).toEqual(["ALL.Entity.Person.Actor", "ALL.Topic"]);
	});

	it("does not duplicate entries when Select All is already covered by rootNode", () => {
		expect(toggleSectionChecked(["ALL.Entity"], section, true)).toEqual([
			"ALL.Entity",
		]);
	});

	it("replaces descendants with section paths when checking Select All", () => {
		expect(
			toggleSectionChecked(
				["ALL.Entity.Person.Actor", "ALL.Topic"],
				section,
				true,
			),
		).toEqual([
			"ALL.Topic",
			"ALL.Entity.Org",
			"ALL.Entity.Per",
			"ALL.Entity.Person",
		]);
	});
});

describe("toggleEntryChecked", () => {
	const section = [
		{ path: "ALL.Entity.Org" },
		{ path: "ALL.Entity.Per" },
		{ path: "ALL.Entity.Person" },
	];

	it("expands rootNode into remaining siblings when unchecking one top-level node", () => {
		expect(
			toggleEntryChecked(
				["ALL.Entity", "ALL.Topic", "ALL.Entity.Per.Alias"],
				"ALL.Entity.Person",
				section,
				false,
			),
		).toEqual(["ALL.Topic", "ALL.Entity.Org", "ALL.Entity.Per"]);
	});

	it("removes only the exact path when no covering ancestor is present", () => {
		expect(
			toggleEntryChecked(
				["ALL.Entity.Per", "ALL.Entity.Person"],
				"ALL.Entity.Per",
				section,
				false,
			),
		).toEqual(["ALL.Entity.Person"]);
	});

	it("adds a path while collapsing its descendants and avoiding duplicates", () => {
		expect(
			toggleEntryChecked(
				["ALL.Entity.Person.Actor", "ALL.Entity.Per"],
				"ALL.Entity.Person",
				section,
				true,
			),
		).toEqual(["ALL.Entity.Per", "ALL.Entity.Person"]);

		expect(
			toggleEntryChecked(
				["ALL.Entity"],
				"ALL.Entity.Person",
				section,
				true,
			),
		).toEqual(["ALL.Entity"]);
	});
});

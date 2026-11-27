import { describe, expect, it } from "vitest";
import {
	OntologyConceptSchema,
	PropertyListFormSchema,
} from "#lib/features/ontology/schemas.ts";

// Story 028-ontology-add-delete-concept: concept name validation for the add concept dialog
// (non-empty, at most 64 characters, letters, digits, '_' and '-' only), plus the existing
// property list form schema that shares this module.

const REQUIRED = "Concept name is required.";
const TOO_LONG = "Concept name must be at most 64 characters.";
const BAD_PATTERN =
	"Concept name may only contain letters, digits, '_' and '-'.";

const nameMessages = (name: string): string[] => {
	const result = OntologyConceptSchema.safeParse({ name, parentId: 1 });
	if (result.success) return [];
	return result.error.issues.map((issue) => issue.message);
};

describe("OntologyConceptSchema", () => {
	it("accepts a valid name and defaults description to an empty string", () => {
		const result = OntologyConceptSchema.parse({
			name: "Person",
			parentId: 3,
		});
		expect(result).toEqual({
			name: "Person",
			description: "",
			parentId: 3,
		});
	});

	it("keeps a provided description", () => {
		const result = OntologyConceptSchema.parse({
			name: "Person",
			description: "A human",
			parentId: 3,
		});
		expect(result.description).toBe("A human");
	});

	it.each(["a", "Z", "0", "_", "-", "Az09_-", "my-concept_2", "abc"])(
		"accepts the allowed name %j",
		(name) => {
			expect(nameMessages(name)).toEqual([]);
		},
	);

	it("rejects an empty name with the required message", () => {
		expect(nameMessages("")).toContain(REQUIRED);
	});

	it("accepts a name of exactly 64 characters", () => {
		expect(nameMessages("a".repeat(64))).toEqual([]);
	});

	it("rejects a name of 65 characters with the length message only", () => {
		expect(nameMessages("a".repeat(65))).toEqual([TOO_LONG]);
	});

	it.each(["!abc", "abc!", "a b", "ab.c", "é", " abc", "abc "])(
		"rejects %j with the pattern message only",
		(name) => {
			expect(nameMessages(name)).toEqual([BAD_PATTERN]);
		},
	);

	it("accepts a description of exactly 2000 characters", () => {
		const result = OntologyConceptSchema.safeParse({
			name: "Person",
			description: "d".repeat(2000),
			parentId: 3,
		});
		expect(result.success).toBe(true);
		expect(result.data?.description).toBe("d".repeat(2000));
	});

	it("rejects a 2001-character description with the description length message only", () => {
		const result = OntologyConceptSchema.safeParse({
			name: "Person",
			description: "d".repeat(2001),
			parentId: 3,
		});
		expect(result.success).toBe(false);
		expect(result.error?.issues.map((issue) => issue.message)).toEqual([
			"Description must be at most 2000 characters.",
		]);
		expect(result.error?.issues[0]?.path).toEqual(["description"]);
	});

	it("requires a numeric parentId", () => {
		expect(
			OntologyConceptSchema.safeParse({ name: "Person" }).success,
		).toBe(false);
	});
});

describe("PropertyListFormSchema", () => {
	const value = {
		value: "blue",
		dataType: "string" as const,
		inherit: true,
		display: false,
	};

	it("accepts a valid entry and keeps its fields", () => {
		const input = { entries: [{ name: "color", value }] };
		const result = PropertyListFormSchema.parse(input);
		expect(result).toEqual({ entries: [{ name: "color", value }] });
	});

	it("accepts an empty entries list", () => {
		expect(PropertyListFormSchema.parse({ entries: [] })).toEqual({
			entries: [],
		});
	});

	it("rejects an empty property name with its message", () => {
		const result = PropertyListFormSchema.safeParse({
			entries: [{ name: "", value }],
		});
		expect(result.success).toBe(false);
		expect(result.error?.issues.map((issue) => issue.message)).toEqual([
			"Property name is required.",
		]);
		expect(result.error?.issues[0]?.path).toEqual(["entries", 0, "name"]);
	});

	it("rejects an invalid property value", () => {
		const result = PropertyListFormSchema.safeParse({
			entries: [
				{ name: "color", value: { value: "blue", dataType: "colour" } },
			],
		});
		expect(result.success).toBe(false);
		expect(result.error?.issues[0]?.path).toEqual([
			"entries",
			0,
			"value",
			"dataType",
		]);
	});

	it("rejects a missing entries list", () => {
		expect(PropertyListFormSchema.safeParse({}).success).toBe(false);
	});
});

// Story 029-ontology-update-concept, criterion 2: the backend rejects a property whose value does not match its
// `dataType` with 422, so the property form schema rejects it too. The dialog coerces the typed text first.
describe("PropertyListFormSchema value must match dataType (story 029, criterion 2)", () => {
	const parse = (value: unknown, dataType: string) =>
		PropertyListFormSchema.safeParse({
			entries: [{ name: "p", value: { value, dataType } }],
		});

	it.each([
		["number", 42],
		["number", 3.5],
		["number", 0],
		["boolean", true],
		["boolean", false],
		["string", "42"],
		["string", "true"],
		["metadata", "single"],
		["metadata", ["a", "b"]],
	] as const)("accepts a %s value %j", (dataType, value) => {
		const result = parse(value, dataType);
		expect(result.success).toBe(true);
		expect(result.data?.entries[0]?.value.value).toEqual(value);
	});

	it.each([
		["number", "42"],
		["number", "abc"],
		["number", true],
		["number", ["1"]],
		["boolean", "true"],
		["boolean", "false"],
		["boolean", 1],
		["string", 42],
		["string", false],
		["string", ["a"]],
		["metadata", 5],
		["metadata", true],
	] as const)(
		"rejects a %s property whose value is %j",
		(dataType, value) => {
			const result = parse(value, dataType);
			expect(result.success).toBe(false);
			expect(result.error?.issues.length).toBeGreaterThan(0);
		},
	);
});

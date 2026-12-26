import { describe, expect, it } from "vitest";
import { conceptColor } from "#lib/features/common/concept-colors.ts";
import { CONCEPT_COLORS } from "#lib/features/common/constants.ts";

const DEFAULT_COLOR = "var(--color-yellow-500)";

describe("conceptColor", () => {
	it.each(CONCEPT_COLORS.filter((name) => name !== "SKYBLUE"))(
		"maps %s to the theme colour of the same name",
		(name) => {
			expect(conceptColor(name)).toBe(
				`var(--color-${name.toLowerCase()}-500)`,
			);
		},
	);

	it("maps SKYBLUE to Tailwind's sky", () => {
		expect(conceptColor("SKYBLUE")).toBe("var(--color-sky-500)");
	});

	it.each([
		undefined,
		null,
		"",
		"MAUVE",
		"constructor",
		"toString",
		"__proto__",
		"red;} body { display: none",
	])("falls back to the default ontology colour for %j", (name) => {
		expect(conceptColor(name)).toBe(DEFAULT_COLOR);
	});
});

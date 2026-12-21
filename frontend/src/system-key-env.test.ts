import { describe, expect, it } from "vitest";
import { variables } from "./env.ts";

type EnvVar = { description?: string; public?: boolean };

const vars = variables as unknown as Record<string, EnvVar>;
const PUBLIC_VARS = ["PUBLIC_BACKEND_URL"];

// Stryker-required declaration checks for src/env.ts.
describe("src/env.ts declarations", () => {
	it("declares at least one variable including SYSTEM_KEY", () => {
		expect(Object.keys(vars).length).toBeGreaterThan(0);
		expect(Object.keys(vars)).toContain("SYSTEM_KEY");
	});

	it.each(Object.keys(vars))(
		"%s has a non-empty string description",
		(name) => {
			const description = vars[name]?.description;
			expect(typeof description).toBe("string");
			expect((description ?? "").trim().length).toBeGreaterThan(0);
		},
	);

	it.each(PUBLIC_VARS)("%s is public", (name) => {
		expect(vars[name]?.public).toBe(true);
	});

	it.each(Object.keys(vars).filter((name) => !PUBLIC_VARS.includes(name)))(
		"%s is private (not public)",
		(name) => {
			expect(vars[name]?.public ?? false).toBe(false);
		},
	);
});

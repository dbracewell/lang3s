import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Story 029-ontology-update-concept, criterion 5: `features/ontology/stubs.ts` is deleted and nothing imports it.

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolve(here, "../../..");
const libDir = join(srcDir, "lib");
const stubsBase = join(here, "stubs");

const SOURCE_EXTENSIONS = /\.(ts|js|svelte)$/;
// Static imports/exports (`from "x"`), side-effect imports (`import "x"`) and dynamic `import("x")`.
const SPECIFIER = /(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"']+)["']/g;

function sourceFiles(dir: string): string[] {
	return readdirSync(dir, { recursive: true, encoding: "utf8" })
		.filter((name) => SOURCE_EXTENSIONS.test(name))
		.map((name) => join(dir, name));
}

function resolveSpecifier(file: string, specifier: string): string | null {
	if (specifier.startsWith("#lib/")) {
		return join(libDir, specifier.slice("#lib/".length));
	}
	if (specifier.startsWith("$lib/")) {
		return join(libDir, specifier.slice("$lib/".length));
	}
	if (specifier.startsWith(".")) {
		return resolve(dirname(file), specifier);
	}
	return null;
}

const pointsAtStubs = (target: string) =>
	target.replace(/\.(ts|js)$/, "") === stubsBase;

describe("ontology stubs are gone (criterion 5)", () => {
	it("criterion 5: features/ontology/stubs.ts no longer exists", () => {
		expect(existsSync(`${stubsBase}.ts`)).toBe(false);
	});

	it("criterion 5: no file under frontend/src imports features/ontology/stubs", () => {
		const offenders: string[] = [];
		for (const file of sourceFiles(srcDir)) {
			const text = readFileSync(file, "utf8");
			for (const match of text.matchAll(SPECIFIER)) {
				const target = resolveSpecifier(file, match[1]!);
				if (target && pointsAtStubs(target)) {
					offenders.push(`${relative(srcDir, file)}: ${match[1]}`);
				}
			}
		}
		expect(offenders).toEqual([]);
	});

	it("criterion 5: the import scan resolves the specifier forms the codebase uses", () => {
		// Guards the scan itself, so the test above cannot pass by never matching anything.
		const panel = join(here, "components", "panel.svelte");
		expect(
			pointsAtStubs(
				resolveSpecifier(panel, "#lib/features/ontology/stubs.ts")!,
			),
		).toBe(true);
		expect(pointsAtStubs(resolveSpecifier(panel, "../stubs.ts")!)).toBe(
			true,
		);
		expect(
			pointsAtStubs(
				resolveSpecifier(join(here, "index.ts"), "./stubs.ts")!,
			),
		).toBe(true);
		expect(
			pointsAtStubs(resolveSpecifier(join(here, "index.ts"), "./stubs")!),
		).toBe(true);
		expect(
			pointsAtStubs(resolveSpecifier(panel, "./ontology-selector")!),
		).toBe(false);
		expect(sourceFiles(srcDir).length).toBeGreaterThan(10);
	});
});

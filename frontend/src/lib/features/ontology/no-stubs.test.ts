import {
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it } from "vitest";

// Story 029-ontology-update-concept, criterion 5: `features/ontology/stubs.ts` is deleted and nothing imports it.
// Story 046-ontology-dialog-test-race:
//   criterion 3: the scan reads only regular files, so a directory named like a source file (such as Vitest's
//                `__screenshots__/<test file>/`) does not make it throw `EISDIR`.
//   criterion 4: the scan still reports an import of `features/ontology/stubs` from any source file.

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolve(here, "../../..");
const libDir = join(srcDir, "lib");
const stubsBase = join(here, "stubs");

const SOURCE_EXTENSIONS = /\.(ts|js|svelte)$/;
// Static imports/exports (`from "x"`), side-effect imports (`import "x"`) and dynamic `import("x")`.
const SPECIFIER = /(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"']+)["']/g;

// Story 046 criterion 3: keep regular files only, so a directory named like a source file is skipped.
function sourceFiles(dir: string): string[] {
	return readdirSync(dir, { recursive: true, withFileTypes: true })
		.filter((entry) => entry.isFile() && SOURCE_EXTENSIONS.test(entry.name))
		.map((entry) => join(entry.parentPath, entry.name));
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

function findStubImports(root: string): string[] {
	const offenders: string[] = [];
	for (const file of sourceFiles(root)) {
		const text = readFileSync(file, "utf8");
		for (const match of text.matchAll(SPECIFIER)) {
			const target = resolveSpecifier(file, match[1]!);
			if (target && pointsAtStubs(target)) {
				offenders.push(`${relative(root, file)}: ${match[1]}`);
			}
		}
	}
	return offenders;
}

describe("ontology stubs are gone (criterion 5)", () => {
	it("criterion 5: features/ontology/stubs.ts no longer exists", () => {
		expect(existsSync(`${stubsBase}.ts`)).toBe(false);
	});

	it("criterion 5: no file under frontend/src imports features/ontology/stubs", () => {
		expect(findStubImports(srcDir)).toEqual([]);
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

describe("the stubs scan reads only regular source files (story 046, criteria 3, 4)", () => {
	let fixtureRoot: string | undefined;

	function makeFixture(
		files: Record<string, string>,
		dirs: string[] = [],
	): string {
		fixtureRoot = mkdtempSync(join(tmpdir(), "lang3s-no-stubs-"));
		for (const dir of dirs) {
			mkdirSync(join(fixtureRoot, dir), { recursive: true });
		}
		for (const [name, text] of Object.entries(files)) {
			const path = join(fixtureRoot, name);
			mkdirSync(dirname(path), { recursive: true });
			writeFileSync(path, text);
		}
		return fixtureRoot;
	}

	afterEach(() => {
		if (fixtureRoot) {
			rmSync(fixtureRoot, { recursive: true, force: true });
			fixtureRoot = undefined;
		}
	});

	it("story 046 criterion 3: a directory named like a source file does not make the scan throw", () => {
		const root = makeFixture(
			{
				"clean.ts": 'import { cn } from "#lib/utils.ts";\n',
				"__screenshots__/foo.svelte.test.ts/failure-1.png":
					"not an image",
			},
			["lib/odd.ts", "lib/odd.js", "lib/odd.svelte"],
		);

		let offenders: string[] = [];
		expect(() => {
			offenders = findStubImports(root);
		}).not.toThrow();
		expect(offenders).toEqual([]);
	});

	it("story 046 criterion 4: imports of features/ontology/stubs from .ts and nested .svelte files are reported", () => {
		// The specifiers are assembled at runtime so this test file's own text never looks like a stubs import
		// to the real-`srcDir` scan above.
		const hashSpecifier = ["#lib", "features", "ontology", "stubs.ts"].join(
			"/",
		);
		const dollarSpecifier = ["$lib", "features", "ontology", "stubs"].join(
			"/",
		);
		const root = makeFixture({
			"uses-stubs.ts": `import { concepts } from ${JSON.stringify(hashSpecifier)};\n`,
			"nested/deeper/panel.svelte": `<script lang="ts">\n\timport { concepts } from ${JSON.stringify(dollarSpecifier)};\n</script>\n`,
			"clean.ts": 'import { cn } from "#lib/utils.ts";\n',
		});

		expect(findStubImports(root).sort()).toEqual(
			[
				`${join("nested", "deeper", "panel.svelte")}: ${dollarSpecifier}`,
				`uses-stubs.ts: ${hashSpecifier}`,
			].sort(),
		);
	});
});

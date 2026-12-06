import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Story 081-analytics-remove-annotation-endpoints, criterion 3: the frontend client is regenerated without the
// removed `GET /analytics/annotations/counts` and `GET /analytics/annotations/cooccurrence` operations, and no
// frontend code refers to `analyticsAnnotationCounts` or `analyticsAnnotationCooccurrence`.
//
// Test files are left out of the scan: some of them name the old operations in negative assertions (this one too).

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolve(here, "../../..");
const clientDir = join(srcDir, "lib", "clients", "core");

const SOURCE_EXTENSIONS = /\.(ts|js|svelte)$/;
const TEST_FILE = /\.(test|spec|e2e)\.(ts|js)$/;
const REMOVED_OPERATIONS =
	/analyticsAnnotationCounts|analyticsAnnotationCooccurrence/;

// Regular files only, so a directory named like a source file (such as Vitest's `__screenshots__/`) is skipped.
function sourceFiles(dir: string): string[] {
	return readdirSync(dir, { recursive: true, withFileTypes: true })
		.filter(
			(entry) =>
				entry.isFile() &&
				SOURCE_EXTENSIONS.test(entry.name) &&
				!TEST_FILE.test(entry.name),
		)
		.map((entry) => join(entry.parentPath, entry.name));
}

function filesNaming(pattern: RegExp, root: string): string[] {
	return sourceFiles(root)
		.filter((file) => pattern.test(readFileSync(file, "utf8")))
		.map((file) => relative(srcDir, file));
}

describe("the removed annotation analytics operations (criterion 3)", () => {
	it("scans the generated client, so a regenerated client is what passes", () => {
		const generated = sourceFiles(clientDir).map((file) =>
			relative(srcDir, file),
		);
		expect(generated).toContain("lib/clients/core/sdk.gen.ts");
		// Positive control: the scan sees the operations of the endpoints that replaced them.
		expect(filesNaming(/\banalyticsCounts\b/, srcDir)).toContain(
			"lib/clients/core/sdk.gen.ts",
		);
		expect(filesNaming(/\banalyticsCooccurrence\b/, srcDir)).toContain(
			"lib/clients/core/sdk.gen.ts",
		);
	});

	it("no frontend source file, generated client included, names analyticsAnnotationCounts or analyticsAnnotationCooccurrence", () => {
		expect(filesNaming(REMOVED_OPERATIONS, srcDir)).toEqual([]);
	});

	it("the generated client has no /analytics/annotations/ paths", () => {
		expect(filesNaming(/\/analytics\/annotations\//, clientDir)).toEqual(
			[],
		);
	});
});

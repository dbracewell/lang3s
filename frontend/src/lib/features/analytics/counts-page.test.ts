import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Story 079-analytics-counts-page-categories, criterion 1: the `/analytics/counts` page renders the analytics
// feature's `CountsExplorer` (which calls GET /analytics/counts) through the feature's `index.ts` barrel, under the
// heading "Counts", instead of the old `AnnotationCountsExplorer`.

const here = dirname(fileURLToPath(import.meta.url));
const pagePath = resolve(
	here,
	"../../../routes/(main)/analytics/counts/+page.svelte",
);
const pageSource = () => readFileSync(pagePath, "utf8");

describe("/analytics/counts page uses CountsExplorer (criterion 1)", () => {
	it("imports CountsExplorer from the analytics feature barrel", () => {
		expect(pageSource()).toMatch(
			/import\s*\{[^}]*\bCountsExplorer\b[^}]*\}\s*from\s*["']#lib\/features\/analytics\/index\.ts["']/,
		);
	});

	it("renders <CountsExplorer />", () => {
		expect(pageSource()).toMatch(/<CountsExplorer\b[^>]*\/>/);
	});

	it("no longer uses AnnotationCountsExplorer", () => {
		expect(pageSource()).not.toMatch(/\bAnnotationCountsExplorer\b/);
	});

	it('has the heading "Counts"', () => {
		expect(pageSource()).toMatch(/<h1>\s*Counts\s*<\/h1>/);
	});
});

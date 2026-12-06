import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Story 080-analytics-cooccurrence-page-two-axis, criterion 1: the `/analytics/cooccurrence` page renders the
// analytics feature's `CooccurrenceExplorer` (which calls GET /analytics/cooccurrence through
// `analyticsCooccurrence`) through the feature's `index.ts` barrel, instead of the old
// `AnnotationCooccurrenceExplorer` (which called `analyticsAnnotationCooccurrence`).

const here = dirname(fileURLToPath(import.meta.url));
const pagePath = resolve(
	here,
	"../../../routes/(main)/analytics/cooccurrence/+page.svelte",
);
const pageSource = () => readFileSync(pagePath, "utf8");

describe("/analytics/cooccurrence page uses CooccurrenceExplorer (criterion 1)", () => {
	it("imports CooccurrenceExplorer from the analytics feature barrel", () => {
		expect(pageSource()).toMatch(
			/import\s*\{[^}]*\bCooccurrenceExplorer\b[^}]*\}\s*from\s*["']#lib\/features\/analytics\/index\.ts["']/,
		);
	});

	it("renders <CooccurrenceExplorer />", () => {
		expect(pageSource()).toMatch(/<CooccurrenceExplorer\b[^>]*\/>/);
	});

	it("no longer uses AnnotationCooccurrenceExplorer", () => {
		expect(pageSource()).not.toMatch(/\bAnnotationCooccurrenceExplorer\b/);
	});

	it("does not call the old annotation co-occurrence endpoint directly", () => {
		expect(pageSource()).not.toMatch(/analyticsAnnotationCooccurrence/);
	});
});

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Story 063-reannotate-ui-action, criteria 1 and 5: the `/documents` page renders the documents feature's
// `DocumentList` (which owns the checkboxes and reannotate buttons) through the feature's `index.ts` barrel, and
// passes it the total document count for "Reannotate all".

const here = dirname(fileURLToPath(import.meta.url));
const pagePath = resolve(here, "../../../routes/(main)/documents/+page.svelte");
const pageSource = () => readFileSync(pagePath, "utf8");

describe("/documents page uses the documents feature (criteria 1, 5)", () => {
	it("imports DocumentList from the documents feature barrel", () => {
		expect(pageSource()).toMatch(
			/import\s*\{[^}]*\bDocumentList\b[^}]*\}\s*from\s*["']#lib\/features\/documents\/index\.ts["']/,
		);
	});

	it("renders <DocumentList> with the documents and the total", () => {
		const source = pageSource();
		// Up to the self-closing `/>`, so arrow functions (`=>`) in props do not cut the tag short.
		const tag = source.match(/<DocumentList\b[\s\S]*?\/>/)?.[0] ?? "";
		expect(tag).not.toBe("");
		expect(tag).toMatch(/\bdocuments\b/);
		expect(tag).toMatch(/\btotal\b/);
	});
});

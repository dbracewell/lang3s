import { describe, expect, it } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import {
	Lang3sText,
	Lang3sTextAnnotation,
} from "#lib/features/common/text-classes.ts";
import TextAnnotation from "#lib/features/documents/components/text-annotation.svelte";

function makeAnnotation(kbId: number | null) {
	const text = new Lang3sText({
		id: "text-1",
		content: "Acme Corp announced earnings.",
		annotations: [
			{
				id: "ann-1",
				document_id: "doc-1",
				sentence_index: 0,
				source: "ner",
				content: "Acme Corp",
				start: 0,
				end: 2,
				type_: "entity",
				value: "ALL.Entity.Abstract.Organization",
				metadata_json: {},
				kb_id: kbId,
			},
		],
	});
	return text.annotations[0] as Lang3sTextAnnotation;
}

describe("TextAnnotation KB profile link", () => {
	it("exposes kb_id on Lang3sTextAnnotation and renders a link to /kb/{kb_id} when kb_id is non-null", async () => {
		const annotation = makeAnnotation(42);
		expect(annotation.kb_id).toBe(42);

		render(TextAnnotation, { props: { annotation } });

		await page.getByText("Acme Corp").hover();
		const kbLink = page.getByRole("link", {
			name: /view in knowledge base/i,
		});
		await expect.element(kbLink).toBeVisible();
		await expect.element(kbLink).toHaveAttribute("href", "/kb/42");
	});

	it("does not render a KB profile link when kb_id is null", async () => {
		const annotation = makeAnnotation(null);
		expect(annotation.kb_id).toBeNull();

		render(TextAnnotation, { props: { annotation } });

		await page.getByText("Acme Corp").hover();
		await expect
			.element(
				page.getByRole("link", { name: /view in knowledge base/i }),
			)
			.not.toBeInTheDocument();
	});
});

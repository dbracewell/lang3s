import { describe, expect, it } from "vitest";
import type { Document, TextAnnotation } from "#lib/clients/core/types.gen.ts";
import {
	Lan3gsDocument,
	Lang3sText,
	Lang3sTextAnnotation,
} from "#lib/features/common/text-classes.ts";

function ann(
	overrides: Partial<TextAnnotation> & {
		content: string;
		start: number;
		end: number;
		type_: string;
		value: string;
	},
): TextAnnotation {
	return {
		document_id: "doc-1",
		sentence_index: 0,
		source: "ner",
		metadata_json: {},
		...overrides,
	};
}

function buildSampleText() {
	return new Lang3sText({
		id: "text-1",
		content: "Alice met Bob in Paris yesterday",
		annotations: [
			ann({
				id: "t5",
				content: "yesterday",
				start: 5,
				end: 6,
				type_: "token",
				value: "NN",
			}),
			ann({
				id: "t0",
				content: "Alice",
				start: 0,
				end: 1,
				type_: "token",
				value: "NNP",
			}),
			ann({
				id: "t1",
				content: "met",
				start: 1,
				end: 2,
				type_: "token",
				value: "VBD",
			}),
			ann({
				id: "t2",
				content: "Bob",
				start: 2,
				end: 3,
				type_: "token",
				value: "NNP",
			}),
			ann({
				id: "t3",
				content: "in",
				start: 3,
				end: 4,
				type_: "token",
				value: "IN",
			}),
			ann({
				id: "t4",
				content: "Paris",
				start: 4,
				end: 5,
				type_: "token",
				value: "NNP",
			}),
			ann({
				id: "s1",
				content: "Paris yesterday",
				start: 4,
				end: 6,
				type_: "sentence",
				value: "S",
			}),
			ann({
				id: "s0",
				content: "Alice met Bob in Paris yesterday",
				start: 0,
				end: 6,
				type_: "sentence",
				value: "S",
			}),
			ann({
				id: "e-alice",
				content: "Alice",
				start: 0,
				end: 1,
				type_: "entity",
				value: "ALL.Entity.Physical.Person",
				kb_id: 10,
			}),
			ann({
				id: "e-alice-2",
				content: "she",
				start: 0,
				end: 1,
				type_: "entity",
				value: "ALL.Entity.Physical.Person",
				metadata_json: { coref: "e-alice" },
				kb_id: 10,
			}),
			ann({
				id: "e-bob",
				content: "Bob",
				start: 2,
				end: 3,
				type_: "entity",
				value: "ALL.Entity.Physical.Person",
				kb_id: null,
			}),
			ann({
				id: "e-paris",
				content: "Paris",
				start: 4,
				end: 5,
				type_: "entity",
				value: "ALL.Entity.Physical.Location",
			}),
			ann({
				id: "e-time",
				content: "yesterday",
				start: 5,
				end: 6,
				type_: "time",
				value: "ALL.Time",
			}),
			ann({
				id: "evt-met",
				content: "met",
				start: 1,
				end: 2,
				type_: "event",
				value: "ALL.Event.Meet",
				metadata_json: {
					agent: "e-alice",
					patient: "e-bob",
					complement: "e-paris",
					time: "e-time",
					loc: "e-paris",
				},
			}),
			// Overlapping span to test tie-break sorting (longer span first when same start) and interleave skipping
			ann({
				id: "e-alice-met",
				content: "Alice met",
				start: 0,
				end: 2,
				type_: "phrase",
				value: "ALL.Phrase",
			}),
		],
	});
}

describe("Lang3sTextAnnotation and Lang3sText", () => {
	it("sets default id, color, metadata_json, and kb_id", () => {
		const a = new Lang3sTextAnnotation(
			ann({
				content: "foo",
				start: 0,
				end: 1,
				type_: "entity",
				value: "ALL.Entity",
				metadata_json: undefined,
			}),
		);
		expect(a.id).toBe("");
		expect(a.color).toBe("SLATE");
		expect(a.metadata_json).toEqual({});
		expect(a.kb_id).toBeNull();
		expect(a.toString()).toBe("foo");
	});

	it("preserves explicit color and kb_id", () => {
		const a = new Lang3sTextAnnotation({
			...ann({
				id: "x",
				content: "Acme",
				start: 0,
				end: 1,
				type_: "entity",
				value: "ALL.Entity",
				kb_id: 77,
			}),
			color: "BLUE",
		});
		expect(a.id).toBe("x");
		expect(a.color).toBe("BLUE");
		expect(a.kb_id).toBe(77);
	});

	it("sorts tokens, sentences, and annotations and supports annotationsByType", () => {
		const text = buildSampleText();
		expect(text.id).toBe("text-1");
		expect(text.toString()).toBe("Alice met Bob in Paris yesterday");
		expect(text.tokens.map((t) => t.start)).toEqual([0, 1, 2, 3, 4, 5]);
		expect(text.sentences.map((s) => s.start)).toEqual([0, 4]);
		// Same start=0: longer span (0..2) precedes shorter (0..1)
		expect(text.annotations[0].id).toBe("e-alice-met");
		expect(text.annotationsByType("event").map((e) => e.id)).toEqual([
			"evt-met",
		]);
		expect(new Lang3sText({ content: "empty" }).id).toBe("");
	});

	it("resolves COREF, getCorefChain, agent, patient, complement, time, and location", () => {
		const text = buildSampleText();
		const alice = text.id2Annotation["e-alice"];
		const alice2 = text.id2Annotation["e-alice-2"];
		const bob = text.id2Annotation["e-bob"];
		const evt = text.id2Annotation["evt-met"];

		expect(alice.COREF()).toBe(alice);
		expect(alice2.COREF()).toBe(alice);
		expect(alice.getCorefChain()).toEqual([alice2]);
		expect(alice2.getCorefChain()).toEqual([alice]);

		expect(evt.agent()).toBe(alice);
		expect(evt.patient()).toBe(bob);
		expect(evt.complement()).toBe(text.id2Annotation["e-paris"]);
		expect(evt.time()).toBe(text.id2Annotation["e-time"]);
		expect(evt.location()).toBe(text.id2Annotation["e-paris"]);

		expect(bob.agent()).toBeNull();
		expect(bob.patient()).toBeNull();
		expect(bob.complement()).toBeNull();
		expect(bob.time()).toBeNull();
		expect(bob.location()).toBeNull();
	});

	it("computes overlaps, tokens, sentences, annotations, and interleave", () => {
		const text = buildSampleText();
		const s0 = text.sentences[0];
		const alice = text.id2Annotation["e-alice"];
		const bob = text.id2Annotation["e-bob"];
		const evt = text.id2Annotation["evt-met"];

		expect(alice.overlaps(alice)).toBe(true);
		expect(alice.overlaps(evt)).toBe(false);
		expect(evt.overlaps(alice)).toBe(false);
		expect(alice.overlaps(bob)).toBe(false);

		expect(s0.tokens().map((t) => t.content)).toEqual([
			"Alice",
			"met",
			"Bob",
			"in",
			"Paris",
			"yesterday",
		]);
		expect(alice.sentences().map((s) => s.id)).toEqual(["s0"]);
		expect(
			s0.annotations("ALL.Entity.Physical.Person").map((a) => a.id),
		).toEqual(["e-alice", "e-alice-2", "e-bob"]);
		expect(s0.annotations("event").map((a) => a.id)).toEqual(["evt-met"]);

		// Interleave entity + phrase: phrase (0..2) wins over e-alice (0..1) and e-alice-2 (0..1),
		// then Bob (2..3), token "in" (3..4), Paris (4..5), token "yesterday" (5..6).
		const interleaved = s0.interleave(["phrase", "entity"]);
		expect(interleaved.map((item) => item.id)).toEqual([
			"e-alice-met",
			"e-bob",
			"t3",
			"e-paris",
			"t5",
		]);
	});

	it("constructs Lan3gsDocument and formats toString", () => {
		const doc = new Lan3gsDocument({
			id: "doc-99",
			title: "Doc",
			metadata_json: { lang: "en" },
			text: {
				id: "t-99",
				content: "Hello",
				annotations: [
					ann({
						id: "tok-0",
						content: "Hello",
						start: 0,
						end: 1,
						type_: "token",
						value: "UH",
					}),
				],
			},
		} as unknown as Document);

		expect(doc.id).toBe("doc-99");
		expect(doc.metadata_json).toEqual({ lang: "en" });
		expect(doc.text?.tokens).toHaveLength(1);
		expect(doc.toString()).toBe("Document(doc-99)");
	});
});

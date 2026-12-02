import { describe, expect, it } from "vitest";
import { zReannotateReason } from "#lib/clients/core/zod.gen.ts";
import {
	REANNOTATE_REASON_LABELS,
	ReannotateFormSchema,
	ReannotateReasonSchema,
} from "#lib/features/documents/schemas.ts";

// Story 063-reannotate-ui-action, criterion 2: the confirmation dialog has a required reason select
// (Model upgrade, New model, Ontology change, Other) and an optional note limited to 500 characters by a zod
// schema in the feature's `schemas.ts`.

const REASON_REQUIRED = "Reason is required.";
const NOTE_TOO_LONG = "Note must be at most 500 characters.";

const issues = (input: unknown) => {
	const result = ReannotateFormSchema.safeParse(input);
	if (result.success) return [];
	return result.error.issues.map((issue) => ({
		path: issue.path,
		message: issue.message,
	}));
};

describe("ReannotateReasonSchema (criterion 2)", () => {
	it("offers exactly the four reasons, in order", () => {
		expect(ReannotateReasonSchema.options).toEqual([
			"model_upgrade",
			"new_model",
			"ontology_change",
			"other",
		]);
	});

	it("matches the generated API ReannotateReason enum", () => {
		expect([...ReannotateReasonSchema.options].sort()).toEqual(
			[...zReannotateReason.options].sort(),
		);
	});

	it.each(["model_upgrade", "new_model", "ontology_change", "other"])(
		"accepts %j",
		(reason) => {
			expect(ReannotateReasonSchema.parse(reason)).toBe(reason);
		},
	);

	it.each(["", "Model upgrade", "MODEL_UPGRADE", "upgrade", null, undefined])(
		"rejects %j",
		(reason) => {
			expect(ReannotateReasonSchema.safeParse(reason).success).toBe(
				false,
			);
		},
	);
});

describe("REANNOTATE_REASON_LABELS (criterion 2)", () => {
	it("labels every reason with the story's wording", () => {
		expect(REANNOTATE_REASON_LABELS).toEqual({
			model_upgrade: "Model upgrade",
			new_model: "New model",
			ontology_change: "Ontology change",
			other: "Other",
		});
	});

	it("has a label for every schema option", () => {
		expect(Object.keys(REANNOTATE_REASON_LABELS).sort()).toEqual(
			[...ReannotateReasonSchema.options].sort(),
		);
	});
});

describe("ReannotateFormSchema (criterion 2)", () => {
	it("accepts a reason with a note and keeps both", () => {
		expect(
			ReannotateFormSchema.parse({
				reason: "new_model",
				note: "Switched NER model",
			}),
		).toEqual({ reason: "new_model", note: "Switched NER model" });
	});

	it("accepts a reason without a note", () => {
		const result = ReannotateFormSchema.safeParse({
			reason: "ontology_change",
		});
		expect(result.success).toBe(true);
		expect(result.data?.reason).toBe("ontology_change");
		expect(result.data?.note ?? "").toBe("");
	});

	it("accepts an empty note", () => {
		expect(issues({ reason: "other", note: "" })).toEqual([]);
	});

	it("accepts a note of exactly 500 characters", () => {
		const note = "n".repeat(500);
		expect(issues({ reason: "other", note })).toEqual([]);
		expect(ReannotateFormSchema.parse({ reason: "other", note }).note).toBe(
			note,
		);
	});

	it("rejects a 501-character note with the note length message only", () => {
		expect(issues({ reason: "other", note: "n".repeat(501) })).toEqual([
			{ path: ["note"], message: NOTE_TOO_LONG },
		]);
	});

	it.each([
		["a missing reason", {}],
		["an undefined reason", { reason: undefined }],
		["an empty reason", { reason: "" }],
	])("rejects %s with the required message only", (_label, input) => {
		expect(issues({ ...input, note: "fine" })).toEqual([
			{ path: ["reason"], message: REASON_REQUIRED },
		]);
	});

	it("rejects an unknown reason on the reason field", () => {
		const found = issues({ reason: "because" });
		expect(found).toHaveLength(1);
		expect(found[0]!.path).toEqual(["reason"]);
	});

	it("reports both problems when the reason is missing and the note is too long", () => {
		expect(
			issues({ note: "n".repeat(501) })
				.map((issue) => issue.message)
				.sort(),
		).toEqual([NOTE_TOO_LONG, REASON_REQUIRED].sort());
	});

	it("rejects a non-string note", () => {
		expect(
			ReannotateFormSchema.safeParse({ reason: "other", note: 5 })
				.success,
		).toBe(false);
	});
});

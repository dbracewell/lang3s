import { z } from "zod";

/** Why a reannotation is run; mirrors the API's `ReannotateReason` enum. */
export const ReannotateReasonSchema = z.enum([
	"model_upgrade",
	"new_model",
	"ontology_change",
	"other",
]);

export type ReannotateReason = z.infer<typeof ReannotateReasonSchema>;

export const REANNOTATE_REASON_LABELS: Record<ReannotateReason, string> = {
	model_upgrade: "Model upgrade",
	new_model: "New model",
	ontology_change: "Ontology change",
	other: "Other",
};

export const ReannotateFormSchema = z.object({
	reason: z.enum(ReannotateReasonSchema.options, {
		error: "Reason is required.",
	}),
	note: z
		.string()
		.max(500, "Note must be at most 500 characters.")
		.optional(),
});

export type ReannotateFormInput = z.infer<typeof ReannotateFormSchema>;

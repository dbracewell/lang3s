import { zOntologyProperty } from "#lib/clients/core/zod.gen.ts";
import { z } from "zod";

export const OntologyConceptSchema = z.object({
	name: z
		.string()
		.min(1, "Concept name is required.")
		.max(64, "Concept name must be at most 64 characters.")
		.regex(
			/^[A-Za-z0-9_-]+$/,
			"Concept name may only contain letters, digits, '_' and '-'.",
		),
	description: z
		.string()
		.max(2000, "Description must be at most 2000 characters.")
		.default(""),
	parentId: z.number(),
});

export type OntologyConceptInput = z.infer<typeof OntologyConceptSchema>;

type OntologyPropertyValue = z.infer<typeof zOntologyProperty>;

/** Whether a property value has the JSON type its `dataType` calls for (the backend rejects a mismatch). */
function valueMatchesDataType({ value, dataType }: OntologyPropertyValue) {
	switch (dataType) {
		case "string":
			return typeof value === "string";
		case "boolean":
			return typeof value === "boolean";
		case "number":
			return typeof value === "number";
		case "metadata":
			return typeof value === "string" || Array.isArray(value);
	}
}

export const PropertyListFormSchema = z.object({
	entries: z.array(
		z.object({
			name: z.string().min(1, "Property name is required."),
			value: zOntologyProperty.refine(
				valueMatchesDataType,
				"Property value does not match its data type.",
			),
		}),
	),
});

export type PropertyListFormInput = z.infer<typeof PropertyListFormSchema>;

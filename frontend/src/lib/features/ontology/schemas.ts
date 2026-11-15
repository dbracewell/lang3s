import { zOntologyProperty } from "#lib/clients/core/zod.gen.ts";
import { z } from "zod";

export const OntologyConceptSchema = z.object({
	name: z.string().min(1, "Concept name is required."),
	description: z.string().default(""),
	parentId: z.number(),
});

export type OntologyConceptInput = z.infer<typeof OntologyConceptSchema>;

export const PropertyListFormSchema = z.object({
	entries: z.array(
		z.object({
			name: z.string().min(1, "Property name is required."),
			value: zOntologyProperty,
		}),
	),
});

export type PropertyListFormInput = z.infer<typeof PropertyListFormSchema>;

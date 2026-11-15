import { zDataType, zMetadataSource } from "#lib/clients/core/zod.gen.ts";
import { z } from "zod";

export const DataTypeNames = zDataType.options;
export type DataTypeName = z.infer<typeof zDataType>;

export const MetadataSources = zMetadataSource.options;
export type MetadataSourceName = z.infer<typeof zMetadataSource>;

export const MetadataSchema = z.object({
	name: z.string().min(1, "Metadata name is required."),
	source: zMetadataSource,
	dataType: zDataType,
	formatter: z.string().nullable().optional(),
});

export type MetadataSchemaType = z.infer<typeof MetadataSchema>;

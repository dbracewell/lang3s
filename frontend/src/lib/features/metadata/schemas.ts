import { zDataType, zMetadataSource } from "#lib/clients/core/zod.gen.ts";
import {
	type SortDirection,
	sortDirectionSchema,
} from "#lib/features/auth/schemas.ts";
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

export const metadataSortBySchema = z.enum([
	"source",
	"name",
	"dataType",
	"formatter",
]);
export type MetadataSortBy = z.infer<typeof metadataSortBySchema>;

/** Reads the metadata-table sort from the `sort` and `dir` search params; each falls back on its own to source / asc. */
export function parseMetadataSort(searchParams: Pick<URLSearchParams, "get">): {
	sortBy: MetadataSortBy;
	sortDirection: SortDirection;
} {
	return {
		sortBy:
			metadataSortBySchema.safeParse(searchParams.get("sort")).data ??
			"source",
		sortDirection:
			sortDirectionSchema.safeParse(searchParams.get("dir")).data ??
			"asc",
	};
}

type SortableMetadataRow = {
	source: string;
	name: string;
	dataType: string;
	formatter?: string | null;
};

const compareText = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * Returns a sorted copy of `rows`. The direction applies to `sortBy`; ties are always broken by source, then name,
 * ascending. A missing formatter sorts as an empty string.
 */
export function sortMetadataRows<T extends SortableMetadataRow>(
	rows: readonly T[],
	sortBy: MetadataSortBy,
	sortDirection: SortDirection,
): T[] {
	const sign = sortDirection === "asc" ? 1 : -1;
	return [...rows].sort(
		(a, b) =>
			sign * compareText(a[sortBy] ?? "", b[sortBy] ?? "") ||
			compareText(a.source, b.source) ||
			compareText(a.name, b.name),
	);
}

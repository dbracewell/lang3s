import type { FileFormatInfo } from "#lib/clients/core/types.gen.ts";
import { zJobStatus } from "#lib/clients/core/zod.gen.ts";
import { z } from "zod";

export const JOB_SORT_KEYS = [
	"id",
	"name",
	"status",
	"started_at",
	"elapsed",
	"progress",
] as const;

export const JobSortKeySchema = z.enum(JOB_SORT_KEYS);
export type JobSortKey = z.infer<typeof JobSortKeySchema>;

export const SortDirectionSchema = z.enum(["asc", "desc"]);
export type SortDirection = z.infer<typeof SortDirectionSchema>;

export const JobFiltersSchema = z.object({
	name: z.string().trim().max(200),
	status: zJobStatus.nullable(),
});
export type JobFilters = z.infer<typeof JobFiltersSchema>;

/** Largest page the `GET /job` endpoint accepts as a cursor. */
export const MAX_JOB_PAGE = 1_000_000;

/** Longest job name `POST /job/annotate/upload` accepts. */
export const MAX_JOB_NAME_LENGTH = 255;

/** Reader parameters typed into the annotate form, named after the backend `FileParameters` fields. */
export type AnnotateParameterValues = {
	encoding: string;
	content: string;
	title: string;
	doc_id: string;
	mime_type: string;
	metadata: string[];
};

/** The `FileParameters` object sent, as JSON, in the `parameters` field of the annotate upload. */
export type AnnotateParameters = Partial<AnnotateParameterValues>;

/** The form state always holds a `FileFormatInfo` or `null` here, even when the format check failed. */
const readsContent = (format: FileFormatInfo | null) =>
	format?.parameters.includes("content") === true;

export const AnnotateFormSchema = z
	.object({
		name: z
			.string()
			.trim()
			.max(
				MAX_JOB_NAME_LENGTH,
				`Name must be at most ${MAX_JOB_NAME_LENGTH} characters`,
			),
		format: z.custom<FileFormatInfo>(
			(value) => typeof value === "object" && value !== null,
			"Choose a file format",
		),
		files: z.array(z.instanceof(File)).min(1, "Choose at least one file"),
		encoding: z.string().trim().min(1, "Encoding is required"),
		content: z.string(),
		title: z.string(),
		doc_id: z.string(),
		mime_type: z.string(),
		metadata: z.array(z.string()),
	})
	.refine(
		(values) =>
			!readsContent(values.format) || values.content.trim() !== "",
		{
			path: ["content"],
			message: "Content column or key is required",
			// Also runs when other fields are invalid, so every error is reported at once.
			when: () => true,
		},
	);
export type AnnotateForm = z.infer<typeof AnnotateFormSchema>;

const TEXT_PARAMETERS = [
	"encoding",
	"content",
	"title",
	"doc_id",
	"mime_type",
] as const;

/**
 * Builds the `FileParameters` object for `format`: only the fields the format reads, with blank values and blank
 * metadata items left out.
 */
export function buildAnnotateParameters(
	format: FileFormatInfo,
	values: AnnotateParameterValues,
): AnnotateParameters {
	const parameters: AnnotateParameters = {};
	for (const key of TEXT_PARAMETERS) {
		const value = values[key].trim();
		if (value && format.parameters.includes(key)) parameters[key] = value;
	}
	const metadata = values.metadata.map((item) => item.trim()).filter(Boolean);
	if (metadata.length > 0 && format.parameters.includes("metadata")) {
		parameters.metadata = metadata;
	}
	return parameters;
}

import { describe, expect, it } from "vitest";
import type { FileFormatInfo } from "#lib/clients/core/types.gen.ts";
import {
	AnnotateFormSchema,
	buildAnnotateParameters,
} from "#lib/features/jobs/schemas.ts";

// Story 152-annotate-upload-ui.
//   criterion 4: the parameters section shows only the fields named in the selected format's `parameters`
//                (encoding, content, title, doc_id, mime_type, metadata). Fields that no longer apply are left out
//                of the request.
//   criterion 5: a zod schema in `features/jobs/schemas.ts` validates the form. A format and at least one file
//                are required. Encoding and, when shown, the content column must not be empty. Name is at most 255
//                characters. Empty optional fields are left out of the `parameters` JSON.
//
// Contract used by these tests (the implementer builds to it):
//   AnnotateFormSchema parses a flat object
//     { name: string, format: FileFormatInfo | null, files: File[],
//       encoding: string, content: string, title: string, doc_id: string, mime_type: string, metadata: string[] }
//   and reports issues on the paths ["name"], ["format"], ["files"], ["encoding"] and ["content"].
//   buildAnnotateParameters(format, values) returns the `FileParameters` object sent as the `parameters` JSON.
//   Its keys are the backend `FileParameters` field names (`lang3s.core.io.format.core.FileParameters`).

const STRUCTURED = [
	"encoding",
	"content",
	"title",
	"doc_id",
	"mime_type",
	"metadata",
];

const TEXT: FileFormatInfo = {
	format: "text",
	label: "Plain text",
	description: "Each .txt file becomes one document.",
	extensions: [".txt"],
	parameters: ["encoding"],
};

const CSV: FileFormatInfo = {
	format: "csv",
	label: "CSV",
	description: "Each row of a comma-separated file becomes one document.",
	extensions: [".csv"],
	parameters: STRUCTURED,
};

type Values = {
	encoding: string;
	content: string;
	title: string;
	doc_id: string;
	mime_type: string;
	metadata: string[];
};

const DEFAULTS: Values = {
	encoding: "utf-8",
	content: "content",
	title: "",
	doc_id: "",
	mime_type: "text/plain",
	metadata: [],
};

function file(name = "a.csv"): File {
	return new File(["content\nhello"], name, { type: "text/csv" });
}

function form(overrides: Record<string, unknown> = {}) {
	return {
		name: "",
		format: CSV,
		files: [file()],
		...DEFAULTS,
		...overrides,
	};
}

function issuePaths(input: unknown): string[] {
	const result = AnnotateFormSchema.safeParse(input);
	if (result.success) return [];
	return result.error.issues.map((issue) => issue.path.join("."));
}

describe("AnnotateFormSchema (criterion 5)", () => {
	it("accepts a format, one file and the default parameters", () => {
		expect(AnnotateFormSchema.safeParse(form()).success).toBe(true);
	});

	it("accepts several files", () => {
		expect(
			AnnotateFormSchema.safeParse(
				form({ files: [file("a.csv"), file("b.csv")] }),
			).success,
		).toBe(true);
	});

	it("requires a format", () => {
		expect(issuePaths(form({ format: null }))).toContain("format");
	});

	it("requires at least one file", () => {
		expect(issuePaths(form({ files: [] }))).toContain("files");
	});

	it.each([[""], ["   "]])("rejects the empty encoding %j", (encoding) => {
		expect(issuePaths(form({ encoding }))).toContain("encoding");
	});

	it.each([[""], ["   "]])(
		"rejects the empty content column %j when the format reads it",
		(content) => {
			expect(issuePaths(form({ content }))).toContain("content");
		},
	);

	it("ignores an empty content column when the format does not read it", () => {
		const result = AnnotateFormSchema.safeParse(
			form({ format: TEXT, content: "" }),
		);
		expect(result.success).toBe(true);
	});

	it("still rejects an empty encoding for a single-document format", () => {
		expect(issuePaths(form({ format: TEXT, encoding: "" }))).toContain(
			"encoding",
		);
	});

	it("accepts a name of exactly 255 characters", () => {
		expect(
			AnnotateFormSchema.safeParse(form({ name: "n".repeat(255) }))
				.success,
		).toBe(true);
	});

	it("rejects a name of 256 characters", () => {
		expect(issuePaths(form({ name: "n".repeat(256) }))).toContain("name");
	});

	it("treats the name as optional", () => {
		expect(AnnotateFormSchema.safeParse(form({ name: "" })).success).toBe(
			true,
		);
	});

	it("accepts empty optional parameters (title, doc_id, mime_type, metadata)", () => {
		expect(
			AnnotateFormSchema.safeParse(
				form({ title: "", doc_id: "", mime_type: "", metadata: [] }),
			).success,
		).toBe(true);
	});

	it("reports every invalid field at once", () => {
		const paths = issuePaths(
			form({
				format: CSV,
				files: [],
				encoding: "",
				content: "",
				name: "n".repeat(256),
			}),
		);
		expect(paths).toEqual(
			expect.arrayContaining(["files", "encoding", "content", "name"]),
		);
	});
});

describe("buildAnnotateParameters (criteria 4, 5)", () => {
	it("sends only encoding for a single-document format, whatever else was typed", () => {
		expect(
			buildAnnotateParameters(TEXT, {
				encoding: "utf-8",
				content: "body",
				title: "headline",
				doc_id: "id",
				mime_type: "text/html",
				metadata: ["author"],
			}),
		).toEqual({ encoding: "utf-8" });
	});

	it("sends the defaults for a structured format and leaves out empty optional fields", () => {
		expect(buildAnnotateParameters(CSV, DEFAULTS)).toEqual({
			encoding: "utf-8",
			content: "content",
			mime_type: "text/plain",
		});
	});

	it("sends every filled field for a structured format using the FileParameters names", () => {
		expect(
			buildAnnotateParameters(CSV, {
				encoding: "latin-1",
				content: "body",
				title: "headline",
				doc_id: "review_id",
				mime_type: "text/html",
				metadata: ["author", "source"],
			}),
		).toEqual({
			encoding: "latin-1",
			content: "body",
			title: "headline",
			doc_id: "review_id",
			mime_type: "text/html",
			metadata: ["author", "source"],
		});
	});

	it("leaves out blank title, doc_id and mime_type", () => {
		const parameters = buildAnnotateParameters(CSV, {
			...DEFAULTS,
			title: "   ",
			doc_id: "",
			mime_type: "",
		});
		expect(parameters).not.toHaveProperty("title");
		expect(parameters).not.toHaveProperty("doc_id");
		expect(parameters).not.toHaveProperty("mime_type");
	});

	it("drops blank metadata items and keeps the rest in order", () => {
		expect(
			buildAnnotateParameters(CSV, {
				...DEFAULTS,
				metadata: ["source", "", "  ", "author"],
			}).metadata,
		).toEqual(["source", "author"]);
	});

	it("leaves out metadata when every item is blank", () => {
		expect(
			buildAnnotateParameters(CSV, { ...DEFAULTS, metadata: ["", " "] }),
		).not.toHaveProperty("metadata");
	});

	it("only includes the fields the format names", () => {
		const format: FileFormatInfo = {
			...CSV,
			parameters: ["encoding", "title"],
		};
		expect(
			buildAnnotateParameters(format, {
				...DEFAULTS,
				title: "headline",
				metadata: ["author"],
			}),
		).toEqual({ encoding: "utf-8", title: "headline" });
	});

	it("ignores parameter names it does not know", () => {
		const format: FileFormatInfo = {
			...TEXT,
			parameters: ["encoding", "delimiter"],
		};
		expect(buildAnnotateParameters(format, DEFAULTS)).toEqual({
			encoding: "utf-8",
		});
	});

	it("serializes to the JSON object the backend parses", () => {
		const json = JSON.stringify(
			buildAnnotateParameters(CSV, {
				...DEFAULTS,
				title: "headline",
				metadata: ["author"],
			}),
		);
		expect(JSON.parse(json)).toEqual({
			encoding: "utf-8",
			content: "content",
			title: "headline",
			mime_type: "text/plain",
			metadata: ["author"],
		});
	});
});

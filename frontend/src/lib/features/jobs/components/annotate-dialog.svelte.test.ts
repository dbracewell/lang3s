import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { jobsListJobsQueryKey } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
import type { FileFormatInfo } from "#lib/clients/core/types.gen.ts";
import { AnnotateDialog } from "#lib/features/jobs/index.ts";

// Story 152-annotate-upload-ui.
//   criterion 2: the AnnotateDialog has a multi-file picker, an optional job name, a file format dropdown and a
//                parameters section.
//   criterion 3: the format dropdown lists every entry from `jobsListFileFormatsOptions` with its label and
//                description; the selected format's description stays visible below the dropdown; the file
//                picker's `accept` is the selected format's `extensions`.
//   criterion 4: the parameters section shows only the fields named in the selected format's `parameters`, with
//                defaults encoding `utf-8`, content `content`, MIME type `text/plain`, and a metadata list whose
//                items can be added and removed. Changing the format hides fields that no longer apply and leaves
//                them out of the request.
//   criterion 5: submit is disabled until a format and at least one file are chosen; an empty encoding or content
//                column, or a name over 255 characters, shows an inline error and sends no request; empty optional
//                fields are left out of the `parameters` JSON.
//   criterion 6: submitting sends one multipart POST /job/annotate/upload through the generated client with the
//                files as browser `File` objects (so the generated request validator must be bypassed); while it
//                is pending the submit button is disabled and shows a spinner, and a second click sends nothing.
//   criterion 7: on 201 the dialog closes, a success toast names the job and the job list query is invalidated.
//   criterion 8: on 400, 413 or 429 the dialog stays open with the input kept and shows a status-specific message
//                (400 includes the server's ErrorDetail `detail` as plain text). No other error text is shown.
//   criterion 9: if loading the formats fails, the dialog shows an error message and submit stays disabled.
//
// `fetch` is stubbed so the real generated client runs; the tests assert on the outgoing multipart request.
//
// UI contract used below:
//   - files input: <input type="file" multiple> labelled "Files"
//   - name input: textbox labelled "Name"
//   - format dropdown: combobox labelled "File format"; each option shows the label and the description
//   - parameters: textboxes labelled "Encoding", "Content column or key", "Title column or key",
//     "Document ID column or key", "MIME type"; metadata items are textboxes whose names start with
//     "Metadata column", added with an "Add metadata..." button and removed with "Remove metadata..." buttons
//   - submit: a button whose name contains "Annotate"; inline errors and error messages have role="alert"

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
}));

// `#lib/api.ts` reads the backend URL from SvelteKit's env module, which is not available in browser tests.
vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

// `#lib/api.ts` asks better-auth for a JWT before every request; keep that offline.
vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const SECRET_DETAIL = "SECRET-internal-stack-trace-detail";

const STRUCTURED = [
	"encoding",
	"content",
	"title",
	"doc_id",
	"mime_type",
	"metadata",
];

const FORMATS: FileFormatInfo[] = [
	{
		format: "text",
		label: "Plain text",
		description: "Each .txt file becomes one document.",
		extensions: [".txt"],
		parameters: ["encoding"],
	},
	{
		format: "csv",
		label: "CSV",
		description:
			"Each row of a comma-separated file becomes one document; choose the column that holds the text.",
		extensions: [".csv"],
		parameters: STRUCTURED,
	},
	{
		format: "json_lines",
		label: "JSON Lines",
		description:
			"Each line is a JSON object that becomes one document; choose the key that holds the text.",
		extensions: [".jsonl", ".ndjson"],
		parameters: STRUCTURED,
	},
];

type FormatLabel = "Plain text" | "CSV" | "JSON Lines";

const formatInfo = (label: FormatLabel) =>
	FORMATS.find((format) => format.label === label)!;

type UploadRequest = { form: FormData };

let uploads: UploadRequest[] = [];
let formatRequests = 0;
let formatsResponder: () => Response | Promise<Response>;
let uploadResponder: () => Response | Promise<Response>;

function json(body: unknown, status: number): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function createdJob(name = "Quarterly reviews") {
	return {
		id: 77,
		name,
		status: "waiting",
		type_: "annotation",
		user_id: "user-1",
		total: 2,
		completed: 0,
		failed: 0,
		created_at: "2026-12-01T10:00:00",
	};
}

function stubFetch() {
	uploads = [];
	formatRequests = 0;
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const { pathname } = new URL(request.url);
			if (
				request.method === "GET" &&
				pathname.endsWith("/job/annotate/formats")
			) {
				formatRequests += 1;
				return formatsResponder();
			}
			if (
				request.method === "POST" &&
				pathname.endsWith("/job/annotate/upload")
			) {
				uploads.push({ form: await request.clone().formData() });
				return uploadResponder();
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const firstArgs = (mock: ReturnType<typeof vi.fn>) =>
	mock.mock.calls.map((call) => call[0]);

const allToastText = () =>
	JSON.stringify([
		...toastMock.success.mock.calls,
		...toastMock.error.mock.calls,
	]);

let queryClient: QueryClient;

async function renderDialog() {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	const result = await render(
		AnnotateDialog,
		{ props: { open: true } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	await expect.element(dialog()).toBeVisible();
	return result;
}

const dialog = () => page.getByRole("dialog");
const filesInput = () => dialog().getByLabelText(/^files/i);
const nameInput = () => dialog().getByRole("textbox", { name: /^name/i });
const formatTrigger = () => dialog().getByLabelText(/^file format/i);
const encodingInput = () =>
	dialog().getByRole("textbox", { name: /^encoding/i });
const contentInput = () =>
	dialog().getByRole("textbox", { name: /^content column/i });
const titleInput = () =>
	dialog().getByRole("textbox", { name: /^title column/i });
const docIdInput = () =>
	dialog().getByRole("textbox", { name: /^document id column/i });
const mimeTypeInput = () =>
	dialog().getByRole("textbox", { name: /^mime type/i });
const metadataInputs = () =>
	dialog().getByRole("textbox", { name: /^metadata column/i });
const addMetadataButton = () =>
	dialog().getByRole("button", { name: /^add metadata/i });
const removeMetadataButtons = () =>
	dialog().getByRole("button", { name: /^remove metadata/i });
const submitButton = () => dialog().getByRole("button", { name: /annotate/i });
const alerts = () => dialog().getByRole("alert");

async function chooseFormat(label: FormatLabel) {
	await formatTrigger().click();
	await page
		.getByRole("option", { name: new RegExp(`^${label}\\b`) })
		.click();
}

function csvFile(name: string, text = "content\nhello world\n"): File {
	return new File([text], name, { type: "text/csv" });
}

async function chooseFiles(...files: File[]) {
	await filesInput().upload(files);
}

async function submit() {
	await submitButton().click();
}

function uploadedParameters(index = 0): Record<string, unknown> {
	const raw = uploads[index]!.form.get("parameters");
	expect(typeof raw).toBe("string");
	return JSON.parse(raw as string) as Record<string, unknown>;
}

async function waitForMutationsToSettle() {
	await vi.waitFor(() => expect(queryClient.isMutating()).toBe(0));
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 150));

beforeEach(() => {
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	formatsResponder = () => json(FORMATS, 200);
	uploadResponder = () => json(createdJob(), 201);
	stubFetch();
});

afterEach(() => {
	const inFlight = queryClient?.isMutating() ?? 0;
	queryClient?.clear();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	expect(inFlight).toBe(0);
});

describe("AnnotateDialog controls (criterion 2)", () => {
	it("has a multi-file picker, an optional name, a format dropdown and a parameters section", async () => {
		await renderDialog();

		const input = filesInput().element() as HTMLInputElement;
		expect(input.type).toBe("file");
		expect(input.multiple).toBe(true);
		await expect.element(nameInput()).toBeInTheDocument();
		expect((nameInput().element() as HTMLInputElement).required).toBe(
			false,
		);
		await expect.element(formatTrigger()).toBeVisible();

		await chooseFormat("Plain text");
		await expect.element(encodingInput()).toBeVisible();
	});
});

describe("AnnotateDialog format dropdown (criterion 3)", () => {
	it("loads the formats from GET /job/annotate/formats", async () => {
		await renderDialog();
		await vi.waitFor(() => expect(formatRequests).toBeGreaterThan(0));
	});

	it("lists every format with its label and description", async () => {
		await renderDialog();
		await formatTrigger().click();

		for (const format of FORMATS) {
			const option = page.getByRole("option", {
				name: new RegExp(`^${format.label}\\b`),
			});
			await expect.element(option).toBeVisible();
			await expect.element(option).toHaveTextContent(format.label);
			await expect.element(option).toHaveTextContent(format.description);
		}
		expect(page.getByRole("option").elements()).toHaveLength(
			FORMATS.length,
		);
	});

	it.each(FORMATS.map((format) => [format.label as FormatLabel]))(
		"keeps the %s description visible below the dropdown once selected",
		async (label) => {
			await renderDialog();
			await chooseFormat(label);

			await expect
				.element(page.getByRole("option"))
				.not.toBeInTheDocument();
			await expect
				.element(dialog().getByText(formatInfo(label).description))
				.toBeVisible();
		},
	);

	it("replaces the description when the format changes", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFormat("Plain text");

		await expect
			.element(dialog().getByText(formatInfo("Plain text").description))
			.toBeVisible();
		await expect
			.element(dialog().getByText(formatInfo("CSV").description))
			.not.toBeInTheDocument();
	});

	it.each(FORMATS.map((format) => [format.label as FormatLabel]))(
		"sets the file picker's accept attribute to the %s extensions",
		async (label) => {
			await renderDialog();
			await chooseFormat(label);

			await vi.waitFor(() => {
				const accept =
					(filesInput().element() as HTMLInputElement).getAttribute(
						"accept",
					) ?? "";
				expect(
					accept
						.split(",")
						.map((extension) => extension.trim())
						.filter(Boolean),
				).toEqual(formatInfo(label).extensions);
			});
		},
	);
});

describe("AnnotateDialog parameters (criterion 4)", () => {
	it("shows only encoding for a single-document format", async () => {
		await renderDialog();
		await chooseFormat("Plain text");

		await expect.element(encodingInput()).toBeVisible();
		await expect.element(contentInput()).not.toBeInTheDocument();
		await expect.element(titleInput()).not.toBeInTheDocument();
		await expect.element(docIdInput()).not.toBeInTheDocument();
		await expect.element(mimeTypeInput()).not.toBeInTheDocument();
		await expect.element(addMetadataButton()).not.toBeInTheDocument();
	});

	it("shows every structured field with its default for CSV", async () => {
		await renderDialog();
		await chooseFormat("CSV");

		await expect.element(encodingInput()).toHaveValue("utf-8");
		await expect.element(contentInput()).toHaveValue("content");
		await expect.element(titleInput()).toHaveValue("");
		await expect.element(docIdInput()).toHaveValue("");
		await expect.element(mimeTypeInput()).toHaveValue("text/plain");
		await expect.element(addMetadataButton()).toBeVisible();
		expect(metadataInputs().elements()).toHaveLength(0);
	});

	it("adds and removes metadata items", async () => {
		await renderDialog();
		await chooseFormat("CSV");

		await addMetadataButton().click();
		await addMetadataButton().click();
		await addMetadataButton().click();
		await vi.waitFor(() =>
			expect(metadataInputs().elements()).toHaveLength(3),
		);
		await metadataInputs().nth(0).fill("author");
		await metadataInputs().nth(1).fill("source");
		await metadataInputs().nth(2).fill("rating");

		await removeMetadataButtons().nth(1).click();
		await vi.waitFor(() =>
			expect(metadataInputs().elements()).toHaveLength(2),
		);
		await expect.element(metadataInputs().nth(0)).toHaveValue("author");
		await expect.element(metadataInputs().nth(1)).toHaveValue("rating");

		await chooseFiles(csvFile("reviews.csv"));
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		expect(uploadedParameters().metadata).toEqual(["author", "rating"]);
		await waitForMutationsToSettle();
	});

	it("hides structured fields after switching to a single-document format and leaves them out of the request", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await contentInput().fill("body");
		await titleInput().fill("headline");
		await docIdInput().fill("review_id");
		await mimeTypeInput().fill("text/html");
		await addMetadataButton().click();
		await metadataInputs().nth(0).fill("author");

		await chooseFormat("Plain text");
		await expect.element(contentInput()).not.toBeInTheDocument();
		await expect.element(titleInput()).not.toBeInTheDocument();
		await expect.element(docIdInput()).not.toBeInTheDocument();
		await expect.element(mimeTypeInput()).not.toBeInTheDocument();
		await expect.element(addMetadataButton()).not.toBeInTheDocument();
		await expect.element(metadataInputs()).not.toBeInTheDocument();

		await chooseFiles(
			new File(["hello"], "note.txt", { type: "text/plain" }),
		);
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		expect(uploads[0]!.form.get("file_format")).toBe("text");
		expect(uploadedParameters()).toEqual({ encoding: "utf-8" });
		await waitForMutationsToSettle();
	});

	it("sends the CSV defaults without the empty optional fields", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		expect(uploadedParameters()).toEqual({
			encoding: "utf-8",
			content: "content",
			mime_type: "text/plain",
		});
		await waitForMutationsToSettle();
	});

	it("sends every filled field under its FileParameters name", async () => {
		await renderDialog();
		await chooseFormat("JSON Lines");
		await encodingInput().fill("latin-1");
		await contentInput().fill("body");
		await titleInput().fill("headline");
		await docIdInput().fill("review_id");
		await mimeTypeInput().fill("text/html");
		await addMetadataButton().click();
		await metadataInputs().nth(0).fill("author");
		await chooseFiles(
			new File(['{"body": "x"}\n'], "reviews.jsonl", {
				type: "application/jsonl",
			}),
		);
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		expect(uploads[0]!.form.get("file_format")).toBe("json_lines");
		expect(uploadedParameters()).toEqual({
			encoding: "latin-1",
			content: "body",
			title: "headline",
			doc_id: "review_id",
			mime_type: "text/html",
			metadata: ["author"],
		});
		await waitForMutationsToSettle();
	});
});

describe("AnnotateDialog validation (criterion 5)", () => {
	it("disables submit until a format and at least one file are chosen", async () => {
		await renderDialog();
		await expect.element(submitButton()).toBeDisabled();

		await chooseFiles(csvFile("reviews.csv"));
		await expect.element(submitButton()).toBeDisabled();

		await chooseFormat("CSV");
		await expect.element(submitButton()).toBeEnabled();
	});

	it("keeps submit disabled with a format but no files", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await expect.element(submitButton()).toBeDisabled();
	});

	it("an empty encoding shows an inline error and sends no request", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await encodingInput().fill("");
		await submit();

		await expect
			.element(alerts().filter({ hasText: /encoding/i }))
			.toBeVisible();
		await settle();
		expect(uploads).toHaveLength(0);
		await expect.element(dialog()).toBeVisible();
		expect(toastMock.success).not.toHaveBeenCalled();
	});

	it("an empty content column shows an inline error and sends no request", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await contentInput().fill("");
		await submit();

		await expect
			.element(alerts().filter({ hasText: /content/i }))
			.toBeVisible();
		await settle();
		expect(uploads).toHaveLength(0);
		await expect.element(dialog()).toBeVisible();
	});

	// review D5 (criterion 5): an inline error belongs to the submit that raised it. Switching the format away and
	// back must not bring back a stale content error before the user submits again.
	it("switching to a format without content and back hides the stale content error", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await contentInput().fill("");
		await submit();
		await expect
			.element(alerts().filter({ hasText: /content/i }))
			.toBeVisible();

		await chooseFormat("Plain text");
		await expect.element(contentInput()).not.toBeInTheDocument();
		await chooseFormat("CSV");
		await expect.element(contentInput()).toBeVisible();

		await expect
			.element(alerts().filter({ hasText: /content/i }))
			.not.toBeInTheDocument();
		expect(alerts().elements()).toHaveLength(0);
		expect(
			contentInput().element().getAttribute("aria-invalid"),
		).toBeNull();

		await submit();
		await expect
			.element(alerts().filter({ hasText: /content/i }))
			.toBeVisible();
		await settle();
		expect(uploads).toHaveLength(0);
	});

	// review D5 (criterion 5): switching the format clears stale field errors generally, including those on fields
	// that both formats show.
	it("switching format clears a stale encoding error", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await encodingInput().fill("");
		await submit();
		await expect
			.element(alerts().filter({ hasText: /encoding/i }))
			.toBeVisible();

		await chooseFormat("JSON Lines");
		await expect.element(encodingInput()).toBeVisible();

		await expect
			.element(alerts().filter({ hasText: /encoding/i }))
			.not.toBeInTheDocument();
		expect(alerts().elements()).toHaveLength(0);
		await settle();
		expect(uploads).toHaveLength(0);
	});

	it("a 256-character name shows an inline error and sends no request", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await nameInput().fill("n".repeat(256));
		await submit();

		await expect.element(alerts().filter({ hasText: /255/ })).toBeVisible();
		await settle();
		expect(uploads).toHaveLength(0);
		await expect.element(dialog()).toBeVisible();
	});

	it("a 255-character name is sent", async () => {
		const name = "n".repeat(255);
		uploadResponder = () => json(createdJob(name), 201);
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await nameInput().fill(name);
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		expect(uploads[0]!.form.get("name")).toBe(name);
		await waitForMutationsToSettle();
	});

	it("leaves out an empty name", async () => {
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		expect(uploads[0]!.form.has("name")).toBe(false);
		await waitForMutationsToSettle();
	});
});

describe("AnnotateDialog upload request (criterion 6)", () => {
	it("sends one multipart POST /job/annotate/upload with the File objects, format, parameters and name", async () => {
		const first = csvFile("reviews.csv", "content\ngreat product\n");
		const second = csvFile("more.csv", "content\nterrible service\n");
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(first, second);
		await nameInput().fill("Quarterly reviews");
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		const form = uploads[0]!.form;
		const files = form.getAll("files");
		expect(files).toHaveLength(2);
		for (const value of files) {
			expect(value).toBeInstanceOf(File);
		}
		expect((files as File[]).map((value) => value.name)).toEqual([
			"reviews.csv",
			"more.csv",
		]);
		expect(await (files[0] as File).text()).toBe(
			"content\ngreat product\n",
		);
		expect(await (files[1] as File).text()).toBe(
			"content\nterrible service\n",
		);
		expect(form.get("file_format")).toBe("csv");
		expect(form.get("name")).toBe("Quarterly reviews");
		expect(typeof form.get("parameters")).toBe("string");
		await waitForMutationsToSettle();
	});

	it("disables submit and shows a spinner while pending; a second click sends nothing", async () => {
		let release!: () => void;
		const held = new Promise<void>((resolve) => {
			release = resolve;
		});
		uploadResponder = async () => {
			await held;
			return json(createdJob(), 201);
		};
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(1));
		await expect.element(submitButton()).toBeDisabled();
		await expect.element(submitButton().getByRole("status")).toBeVisible();

		(submitButton().element() as HTMLButtonElement).click();
		await settle();
		expect(uploads).toHaveLength(1);

		release();
		await waitForMutationsToSettle();
		expect(uploads).toHaveLength(1);
	});
});

describe("AnnotateDialog success (criterion 7)", () => {
	it("closes the dialog, shows a toast naming the job and invalidates the job list", async () => {
		uploadResponder = () => json(createdJob("Quarterly reviews"), 201);
		await renderDialog();
		const listKey = jobsListJobsQueryKey({
			query: { cursor: 1, limit: 25 },
		});
		queryClient.setQueryData(listKey, {
			items: [],
			total: 0,
			total_pages: 0,
			next_cursor: null,
			previous_cursor: null,
		});
		expect(queryClient.getQueryState(listKey)?.isInvalidated).toBe(false);

		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await nameInput().fill("Quarterly reviews");
		await submit();

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(firstArgs(toastMock.success)).toEqual([
			expect.stringContaining("Quarterly reviews"),
		]);
		expect(toastMock.error).not.toHaveBeenCalled();
		await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
		await vi.waitFor(() =>
			expect(queryClient.getQueryState(listKey)?.isInvalidated).toBe(
				true,
			),
		);
		await waitForMutationsToSettle();
	});

	it("names the job the server created when no name was given", async () => {
		uploadResponder = () => json(createdJob("Annotate 1 file"), 201);
		await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await submit();

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(firstArgs(toastMock.success)).toEqual([
			expect.stringContaining("Annotate 1 file"),
		]);
		await waitForMutationsToSettle();
	});
});

describe("AnnotateDialog upload errors (criterion 8)", () => {
	// review T1 (criterion 8): the structured parameter fields are filled too, so every error test also pins that
	// the content, title, document ID, MIME type and metadata values the user typed survive the failed upload.
	async function fillAndSubmit(label: "CSV" | "JSON Lines" = "CSV") {
		await chooseFormat(label);
		await chooseFiles(csvFile("reviews.csv"), csvFile("more.csv"));
		await nameInput().fill("Quarterly reviews");
		await encodingInput().fill("latin-1");
		await contentInput().fill("body");
		await titleInput().fill("headline");
		await docIdInput().fill("review_id");
		await mimeTypeInput().fill("text/html");
		await addMetadataButton().click();
		await addMetadataButton().click();
		await metadataInputs().nth(0).fill("author");
		await metadataInputs().nth(1).fill("rating");
		await submit();
		await vi.waitFor(() => expect(uploads.length).toBeGreaterThan(0));
		await waitForMutationsToSettle();
	}

	async function expectInputKept(label: "CSV" | "JSON Lines" = "CSV") {
		await expect.element(dialog()).toBeVisible();
		await expect.element(nameInput()).toHaveValue("Quarterly reviews");
		await expect.element(encodingInput()).toHaveValue("latin-1");
		await expect.element(contentInput()).toHaveValue("body");
		await expect.element(titleInput()).toHaveValue("headline");
		await expect.element(docIdInput()).toHaveValue("review_id");
		await expect.element(mimeTypeInput()).toHaveValue("text/html");
		expect(
			metadataInputs()
				.elements()
				.map((input) => (input as HTMLInputElement).value),
		).toEqual(["author", "rating"]);
		await expect
			.element(dialog().getByText(formatInfo(label).description))
			.toBeVisible();
		expect(
			(filesInput().element() as HTMLInputElement).files?.length ?? 0,
		).toBe(2);
		await expect.element(submitButton()).toBeEnabled();
	}

	it("a 400 says the file could not be read and shows the server's detail", async () => {
		const detail = "reviews.csv could not be decoded as latin-1";
		uploadResponder = () => json({ detail, code: 400 }, 400);
		await renderDialog();
		await fillAndSubmit();

		await expect
			.element(alerts().filter({ hasText: /could not be read/i }))
			.toBeVisible();
		await expect.element(dialog().getByText(detail)).toBeVisible();
		expect(toastMock.success).not.toHaveBeenCalled();
		await expectInputKept();
	});

	it("a 400 renders an HTML detail as plain text, never as markup", async () => {
		const detail =
			'<img src="x" data-injected="1"><b data-injected="1">bold</b>';
		uploadResponder = () => json({ detail, code: 400 }, 400);
		await renderDialog();
		await fillAndSubmit();

		await expect
			.element(alerts().filter({ hasText: /could not be read/i }))
			.toBeVisible();
		await expect.element(dialog().getByText(detail)).toBeVisible();
		expect(document.querySelectorAll("[data-injected]")).toHaveLength(0);
	});

	it("a 413 says the upload is too large and hides the server's detail", async () => {
		uploadResponder = () => json({ detail: SECRET_DETAIL, code: 413 }, 413);
		await renderDialog();
		await fillAndSubmit();

		await expect
			.element(alerts().filter({ hasText: /too large/i }))
			.toBeVisible();
		await expect
			.element(dialog().getByText(SECRET_DETAIL))
			.not.toBeInTheDocument();
		expect(allToastText()).not.toContain(SECRET_DETAIL);
		expect(toastMock.success).not.toHaveBeenCalled();
		await expectInputKept();
	});

	it("a 429 says another annotation job is already running and hides the server's detail", async () => {
		uploadResponder = () => json({ detail: SECRET_DETAIL, code: 429 }, 429);
		await renderDialog();
		await fillAndSubmit();

		await expect
			.element(alerts().filter({ hasText: /already running/i }))
			.toBeVisible();
		await expect
			.element(dialog().getByText(SECRET_DETAIL))
			.not.toBeInTheDocument();
		expect(allToastText()).not.toContain(SECRET_DETAIL);
		await expectInputKept();
	});

	it("after a 429 the kept files are sent again on the next submit", async () => {
		uploadResponder = () => json({ detail: SECRET_DETAIL, code: 429 }, 429);
		await renderDialog();
		await fillAndSubmit();
		await expect
			.element(alerts().filter({ hasText: /already running/i }))
			.toBeVisible();

		uploadResponder = () => json(createdJob(), 201);
		await submit();

		await vi.waitFor(() => expect(uploads).toHaveLength(2));
		const files = uploads[1]!.form.getAll("files") as File[];
		expect(files.map((value) => value.name)).toEqual([
			"reviews.csv",
			"more.csv",
		]);
		expect(uploads[1]!.form.get("name")).toBe("Quarterly reviews");
		expect(uploadedParameters(1).encoding).toBe("latin-1");
		await waitForMutationsToSettle();
	});

	// review T1 (criterion 8): a JSON-lines upload keeps every structured parameter value after each error status.
	it.each([
		[400, "could not be read"],
		[413, "too large"],
		[429, "already running"],
	])(
		"after a %i for JSON Lines the structured parameter fields keep the typed values",
		async (status, message) => {
			uploadResponder = () =>
				json({ detail: "reviews.jsonl is bad", code: status }, status);
			await renderDialog();
			await fillAndSubmit("JSON Lines");

			await expect
				.element(alerts().filter({ hasText: new RegExp(message, "i") }))
				.toBeVisible();
			await expectInputKept("JSON Lines");
		},
	);

	// review T2 (criterion 8): a 400 without a readable string `detail` still says the file could not be read, but
	// shows no server text and keeps the dialog open.
	it.each([
		["no detail", () => json({ code: 400 }, 400)],
		[
			"a non-string detail",
			() =>
				json(
					{
						detail: [
							{ msg: SECRET_DETAIL, loc: ["body", "files"] },
						],
						code: 400,
					},
					400,
				),
		],
	])(
		"a 400 with %s says the file could not be read and shows no server text",
		async (_label, responder) => {
			uploadResponder = responder;
			await renderDialog();
			await fillAndSubmit();

			await expect
				.element(alerts().filter({ hasText: /could not be read/i }))
				.toBeVisible();
			await expect
				.element(dialog().getByText(SECRET_DETAIL))
				.not.toBeInTheDocument();
			expect(document.body.textContent).not.toContain(SECRET_DETAIL);
			expect(document.body.textContent).not.toContain("[object Object]");
			expect(allToastText()).not.toContain(SECRET_DETAIL);
			expect(toastMock.success).not.toHaveBeenCalled();
			await expectInputKept();
		},
	);

	// review D4 (criteria 8 and 2): an upload that fails after the user closed the dialog must not leave an error
	// alert (or the old input) behind for the next time the dialog opens.
	it("a 429 that arrives after the dialog was closed is not shown when it reopens", async () => {
		let release!: () => void;
		const held = new Promise<void>((resolve) => {
			release = resolve;
		});
		uploadResponder = async () => {
			await held;
			return json({ detail: SECRET_DETAIL, code: 429 }, 429);
		};
		const { rerender } = await renderDialog();
		await chooseFormat("CSV");
		await chooseFiles(csvFile("reviews.csv"));
		await nameInput().fill("Quarterly reviews");
		await submit();
		await vi.waitFor(() => expect(uploads).toHaveLength(1));

		await userEvent.keyboard("{Escape}");
		await expect.element(dialog()).not.toBeInTheDocument();

		release();
		await waitForMutationsToSettle();

		await rerender({ open: false });
		await rerender({ open: true });
		await expect.element(dialog()).toBeVisible();

		await expect
			.element(alerts().filter({ hasText: /already running/i }))
			.not.toBeInTheDocument();
		expect(alerts().elements()).toHaveLength(0);
		await expect.element(nameInput()).toHaveValue("");
		await expect
			.element(dialog().getByText(formatInfo("CSV").description))
			.not.toBeInTheDocument();
		await expect.element(submitButton()).toBeDisabled();
	});

	it.each([
		["a JSON 500", () => json({ detail: SECRET_DETAIL, code: 500 }, 500)],
		["a JSON 403", () => json({ detail: SECRET_DETAIL, code: 403 }, 403)],
		[
			"a JSON 422",
			() =>
				json(
					{
						detail: [{ msg: SECRET_DETAIL, loc: ["body"] }],
						code: 422,
					},
					422,
				),
		],
		[
			"a plain-text 500",
			() =>
				new Response(SECRET_DETAIL, {
					status: 500,
					headers: { "Content-Type": "text/plain" },
				}),
		],
		[
			"a network failure",
			(): Response => {
				throw new TypeError(SECRET_DETAIL);
			},
		],
	])(
		"%s shows an error without any server text",
		async (_label, responder) => {
			uploadResponder = responder;
			await renderDialog();
			await fillAndSubmit();

			await vi.waitFor(() =>
				expect(
					toastMock.error.mock.calls.length +
						alerts().elements().length,
				).toBeGreaterThan(0),
			);
			await expect
				.element(dialog().getByText(SECRET_DETAIL))
				.not.toBeInTheDocument();
			expect(document.body.textContent).not.toContain(SECRET_DETAIL);
			expect(allToastText()).not.toContain(SECRET_DETAIL);
			expect(toastMock.success).not.toHaveBeenCalled();
			await expect.element(dialog()).toBeVisible();
		},
	);
});

describe("AnnotateDialog formats failure (criterion 9)", () => {
	it.each([
		["a JSON 500", () => json({ detail: SECRET_DETAIL, code: 500 }, 500)],
		[
			"a network failure",
			(): Response => {
				throw new TypeError(SECRET_DETAIL);
			},
		],
	])(
		"%s shows an error message and keeps submit disabled",
		async (_label, responder) => {
			formatsResponder = responder;
			await renderDialog();

			await expect
				.element(alerts().filter({ hasText: /format/i }))
				.toBeVisible();
			await chooseFiles(csvFile("reviews.csv"));
			await expect.element(submitButton()).toBeDisabled();
			await expect
				.element(dialog().getByText(SECRET_DETAIL))
				.not.toBeInTheDocument();
			expect(allToastText()).not.toContain(SECRET_DETAIL);
			expect(uploads).toHaveLength(0);
		},
	);
});

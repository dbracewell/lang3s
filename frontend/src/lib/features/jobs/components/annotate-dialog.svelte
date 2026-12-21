<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		jobsAnnotateUploadMutation,
		jobsListFileFormatsOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { ErrorDetail } from "#lib/clients/core/types.gen.ts";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import * as Select from "#lib/components/ui/select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		isBadRequestError,
		isPayloadTooLargeError,
		isTooManyRequestsError,
	} from "#lib/features/common/errors.ts";
	import PlusIcon from "@lucide/svelte/icons/plus";
	import XIcon from "@lucide/svelte/icons/x";
	import {
		createMutation,
		createQuery,
		useQueryClient,
	} from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";
	import { ALL_JOB_PAGES } from "../jobs.ts";
	import {
		AnnotateFormSchema,
		buildAnnotateParameters,
		type AnnotateParameterValues,
	} from "../schemas.ts";

	let { open = $bindable(false) }: { open?: boolean } = $props();

	type TextParameter = Exclude<keyof AnnotateParameterValues, "metadata">;

	const defaultValues = (): AnnotateParameterValues => ({
		encoding: "utf-8",
		content: "content",
		title: "",
		doc_id: "",
		mime_type: "text/plain",
		metadata: [],
	});

	type UploadError = { message: string; detail?: string };

	const queryClient = useQueryClient();

	let name = $state("");
	let formatId = $state("");
	let files = $state<File[]>([]);
	let values = $state(defaultValues());
	let fieldErrors = $state<Record<string, string>>({});
	let uploadError = $state<UploadError | null>(null);
	// Bumped by every submit and reset, so an upload that fails after the form was reset shows no error.
	let attempt = 0;

	function resetForm() {
		attempt += 1;
		name = "";
		formatId = "";
		files = [];
		values = defaultValues();
		fieldErrors = {};
		uploadError = null;
	}

	const formatsQuery = createQuery(() => ({
		...jobsListFileFormatsOptions({ client }),
		enabled: open,
	}));

	const formats = $derived(formatsQuery.data ?? []);
	const format = $derived(
		formats.find((candidate) => candidate.format === formatId) ?? null,
	);
	const reads = (parameter: string) =>
		format?.parameters.includes(parameter) === true;

	/** Message for a failed upload. Only a 400 shows server text, and only its `ErrorDetail` message. */
	function describeUploadError(error: unknown): UploadError {
		if (isBadRequestError(error)) {
			const { detail } = error as ErrorDetail;
			return {
				message: "The file could not be read.",
				detail: typeof detail === "string" ? detail : undefined,
			};
		}
		if (isPayloadTooLargeError(error)) {
			return { message: "The upload is too large." };
		}
		if (isTooManyRequestsError(error)) {
			return {
				message:
					"Another annotation job is already running. Try again when it finishes.",
			};
		}
		return { message: "Failed to start the annotation job." };
	}

	const upload = createMutation(() => ({
		// The generated request validator types `files` as strings and rejects browser `File` objects.
		...jobsAnnotateUploadMutation({ client, requestValidator: undefined }),
		onSuccess: (job) => {
			toast.success(`Annotation job "${job.name}" started`);
			void queryClient.invalidateQueries(ALL_JOB_PAGES);
			resetForm();
			open = false;
		},
	}));

	function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		const parsed = AnnotateFormSchema.safeParse({
			name,
			format,
			files,
			...values,
		});
		if (!parsed.success) {
			fieldErrors = Object.fromEntries(
				parsed.error.issues.map((issue) => [
					String(issue.path[0]),
					issue.message,
				]),
			);
			return;
		}
		fieldErrors = {};
		uploadError = null;
		const current = ++attempt;
		upload.mutate(
			{
				body: {
					file_format: parsed.data.format.format,
					files: parsed.data.files,
					parameters: JSON.stringify(
						buildAnnotateParameters(parsed.data.format, values),
					),
					name: parsed.data.name || undefined,
				},
			},
			{
				onError: (error) => {
					if (current === attempt) {
						uploadError = describeUploadError(error);
					}
				},
			},
		);
	}
</script>

{#snippet parameterField(key: TextParameter, label: string)}
	{@const id = `annotate-${key}`}
	{@const error = fieldErrors[key]}
	<Field.Field data-invalid={error ? true : undefined}>
		<Field.Label for={id}>{label}</Field.Label>
		<Input
			{id}
			bind:value={values[key]}
			aria-invalid={error ? "true" : undefined}
		/>
		{#if error}
			<Field.Error>{error}</Field.Error>
		{/if}
	</Field.Field>
{/snippet}

<Dialog.Root
	bind:open
	onOpenChange={(nextOpen) => {
		if (!nextOpen) resetForm();
	}}
>
	<Dialog.Content class="max-h-[90vh] overflow-y-auto">
		<Dialog.Header>
			<Dialog.Title>Annotate files</Dialog.Title>
			<Dialog.Description>
				Upload files and choose how they become documents.
			</Dialog.Description>
		</Dialog.Header>
		<form
			onsubmit={handleSubmit}
			class="flex flex-col gap-4"
		>
			<Field.Group>
				<Field.Field
					data-invalid={fieldErrors.files ? true : undefined}
				>
					<Field.Label for="annotate-files">Files</Field.Label>
					<Input
						id="annotate-files"
						type="file"
						multiple
						accept={format?.extensions.join(",")}
						onchange={(e) => {
							files = Array.from(e.currentTarget.files ?? []);
						}}
						aria-invalid={fieldErrors.files ? "true" : undefined}
					/>
					{#if fieldErrors.files}
						<Field.Error>{fieldErrors.files}</Field.Error>
					{/if}
				</Field.Field>
				<Field.Field data-invalid={fieldErrors.name ? true : undefined}>
					<Field.Label for="annotate-name">Name</Field.Label>
					<Input
						id="annotate-name"
						bind:value={name}
						placeholder="Optional"
						aria-invalid={fieldErrors.name ? "true" : undefined}
					/>
					{#if fieldErrors.name}
						<Field.Error>{fieldErrors.name}</Field.Error>
					{/if}
				</Field.Field>
				<Field.Field
					data-invalid={fieldErrors.format ? true : undefined}
				>
					<Field.Label for="annotate-format">File format</Field.Label>
					<Select.Root
						type="single"
						bind:value={formatId}
						onValueChange={() => {
							fieldErrors = {};
						}}
						disabled={!formatsQuery.isSuccess}
					>
						<Select.Trigger
							id="annotate-format"
							class="w-full"
							aria-invalid={fieldErrors.format
								? "true"
								: undefined}
						>
							{format?.label ?? "Select a format"}
						</Select.Trigger>
						<Select.Content>
							{#each formats as option (option.format)}
								<Select.Item
									value={option.format}
									label={option.label}
								>
									<span
										class="flex flex-col whitespace-normal"
									>
										<span>{option.label}</span>
										<span
											class="text-xs text-muted-foreground"
										>
											{option.description}
										</span>
									</span>
								</Select.Item>
							{/each}
						</Select.Content>
					</Select.Root>
					{#if format}
						<Field.Description
							>{format.description}</Field.Description
						>
					{/if}
					{#if formatsQuery.isError}
						<Alert.Root variant="destructive">
							<Alert.Description>
								Could not load the file formats.
							</Alert.Description>
						</Alert.Root>
					{/if}
					{#if fieldErrors.format}
						<Field.Error>{fieldErrors.format}</Field.Error>
					{/if}
				</Field.Field>
				{#if format}
					{#if reads("encoding")}
						{@render parameterField("encoding", "Encoding")}
					{/if}
					{#if reads("content")}
						{@render parameterField(
							"content",
							"Content column or key",
						)}
					{/if}
					{#if reads("title")}
						{@render parameterField("title", "Title column or key")}
					{/if}
					{#if reads("doc_id")}
						{@render parameterField(
							"doc_id",
							"Document ID column or key",
						)}
					{/if}
					{#if reads("mime_type")}
						{@render parameterField("mime_type", "MIME type")}
					{/if}
					{#if reads("metadata")}
						<Field.Set>
							<Field.Legend variant="label">
								Metadata columns or keys
							</Field.Legend>
							{#each values.metadata as _, index (index)}
								<div class="flex gap-2">
									<Input
										bind:value={values.metadata[index]}
										aria-label={`Metadata column or key ${index + 1}`}
									/>
									<Button
										type="button"
										variant="ghost"
										size="icon"
										aria-label={`Remove metadata column or key ${index + 1}`}
										onclick={() =>
											values.metadata.splice(index, 1)}
									>
										<XIcon />
									</Button>
								</div>
							{/each}
							<Button
								type="button"
								variant="outline"
								class="self-start"
								onclick={() => values.metadata.push("")}
							>
								<PlusIcon /> Add metadata column or key
							</Button>
						</Field.Set>
					{/if}
				{/if}
			</Field.Group>
			{#if uploadError}
				<Alert.Root variant="destructive">
					<Alert.Title>{uploadError.message}</Alert.Title>
					{#if uploadError.detail}
						<Alert.Description
							>{uploadError.detail}</Alert.Description
						>
					{/if}
				</Alert.Root>
			{/if}
			<Dialog.Footer>
				<Button
					type="submit"
					disabled={!format || files.length === 0 || upload.isPending}
				>
					{#if upload.isPending}
						<Spinner />
					{/if}
					Annotate
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>

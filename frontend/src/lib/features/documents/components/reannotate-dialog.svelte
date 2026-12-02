<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsReannotateMutation } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import * as Select from "#lib/components/ui/select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import { Textarea } from "#lib/components/ui/textarea/index.ts";
	import { isConflictError } from "#lib/features/common/errors.ts";
	import {
		REANNOTATE_REASON_LABELS,
		ReannotateFormSchema,
		ReannotateReasonSchema,
		type ReannotateReason,
	} from "#lib/features/documents/schemas.ts";
	import { createMutation } from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";

	let {
		open = $bindable(false),
		count,
		documentIds = [],
		all = false,
		onSuccess,
	}: {
		open?: boolean;
		/** Number of documents shown in the confirmation (the selection size, or the total for `all`). */
		count: number;
		/** IDs to reannotate; ignored when `all` is true. */
		documentIds?: string[];
		/** Reannotate every stored document instead of `documentIds`. */
		all?: boolean;
		onSuccess?: () => void;
	} = $props();

	let reason = $state<ReannotateReason | "">("");
	let note = $state("");
	let reasonError = $state<string | null>(null);
	let noteError = $state<string | null>(null);

	function resetForm() {
		reason = "";
		note = "";
		reasonError = null;
		noteError = null;
	}

	const reannotate = createMutation(() => ({
		...documentsReannotateMutation({ client }),
		onSuccess: () => {
			toast.success("Reannotation job started");
			resetForm();
			open = false;
			onSuccess?.();
		},
		// Never surface the response body; only a 409 gets a specific message.
		onError: (error) =>
			toast.error(
				isConflictError(error)
					? "A reannotation is already running."
					: "Failed to start the reannotation.",
			),
	}));

	function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		const parsed = ReannotateFormSchema.safeParse({ reason, note });
		if (!parsed.success) {
			const issues = parsed.error.issues;
			reasonError =
				issues.find((issue) => issue.path[0] === "reason")?.message ??
				null;
			noteError =
				issues.find((issue) => issue.path[0] === "note")?.message ??
				null;
			return;
		}
		reasonError = null;
		noteError = null;
		const { reason: parsedReason } = parsed.data;
		// A blank note is omitted from the request rather than sent as "".
		const parsedNote = parsed.data.note || undefined;
		reannotate.mutate({
			body: all
				? { all: true, reason: parsedReason, note: parsedNote }
				: {
						document_ids: documentIds,
						reason: parsedReason,
						note: parsedNote,
					},
		});
	}
</script>

<Dialog.Root
	bind:open
	onOpenChange={(nextOpen) => {
		if (!nextOpen) resetForm();
	}}
>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>Reannotate documents</Dialog.Title>
			<Dialog.Description>
				{`Rerun the current pipeline on ${count} ${count === 1 ? "document" : "documents"}.`}
			</Dialog.Description>
		</Dialog.Header>
		<form
			onsubmit={handleSubmit}
			class="flex flex-col gap-4"
		>
			<Field.Group>
				<Field.Field data-invalid={reasonError ? true : undefined}>
					<Field.Label for="reannotate-reason">Reason</Field.Label>
					<Select.Root
						type="single"
						bind:value={reason}
					>
						<Select.Trigger
							id="reannotate-reason"
							class="w-full"
							aria-invalid={reasonError ? "true" : undefined}
						>
							{reason
								? REANNOTATE_REASON_LABELS[reason]
								: "Select a reason"}
						</Select.Trigger>
						<Select.Content>
							{#each ReannotateReasonSchema.options as option (option)}
								<Select.Item
									value={option}
									label={REANNOTATE_REASON_LABELS[option]}
								/>
							{/each}
						</Select.Content>
					</Select.Root>
					{#if reasonError}
						<Field.Error>{reasonError}</Field.Error>
					{/if}
				</Field.Field>
				<Field.Field data-invalid={noteError ? true : undefined}>
					<Field.Label for="reannotate-note">Note</Field.Label>
					<Textarea
						id="reannotate-note"
						bind:value={note}
						class="h-24 resize-none"
						placeholder="Optional"
						aria-invalid={noteError ? "true" : undefined}
					/>
					{#if noteError}
						<Field.Error>{noteError}</Field.Error>
					{/if}
				</Field.Field>
			</Field.Group>
			<Dialog.Footer>
				<Button
					type="submit"
					disabled={reannotate.isPending}
				>
					{#if reannotate.isPending}
						<Spinner />
					{/if}
					Reannotate
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>

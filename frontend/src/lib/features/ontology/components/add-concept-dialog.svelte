<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		ontologyCreateConceptMutation,
		ontologyNameExistsOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Textarea } from "#lib/components/ui/textarea/index.ts";
	import { isConflictError } from "#lib/features/ontology/errors.ts";
	import { OntologyConceptSchema } from "#lib/features/ontology/schemas.ts";
	import ChevronRightIcon from "@lucide/svelte/icons/chevron-right";
	import PlusIcon from "@lucide/svelte/icons/plus";
	import {
		createMutation,
		createQuery,
		useQueryClient,
	} from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";

	let {
		parentId,
		parentPath,
		triggerClassName,
	}: {
		parentId: number;
		parentPath: string;
		triggerClassName?: string;
	} = $props();

	let open = $state(false);
	let name = $state("");
	let description = $state("");
	// The name that was last checked for uniqueness (set on blur).
	let checkedName = $state("");

	const queryClient = useQueryClient();

	const addConcept = createMutation(() => ({
		...ontologyCreateConceptMutation({ client }),
		onSuccess: async () => {
			toast.success("Successfully created new concept");
			resetForm();
			open = false;
			await queryClient.invalidateQueries();
		},
		onError: (error) =>
			toast.error(
				isConflictError(error)
					? "A concept with this name already exists"
					: "Failed to create new concept",
			),
	}));

	// Runs automatically whenever `checkedName` changes (i.e. on blur).
	const nameExistsQuery = createQuery(() => ({
		...ontologyNameExistsOptions({
			client,
			path: { name: checkedName },
		}),
		enabled: checkedName.length > 0,
	}));

	let nameAlreadyExists = $derived(
		checkedName === name.trim() && (nameExistsQuery.data?.exists ?? false),
	);

	let nameError = $derived<string | null>(
		nameAlreadyExists ? "Name already exists" : null,
	);
	let descriptionError = $state<string | null>(null);

	function resetForm() {
		name = "";
		description = "";
		checkedName = "";
		nameError = null;
		descriptionError = null;
	}

	function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		if (nameAlreadyExists) {
			nameError = "Name already exists";
			return;
		}
		const parsed = OntologyConceptSchema.safeParse({
			name,
			description,
			parentId,
		});
		if (!parsed.success) {
			const issues = parsed.error.issues;
			const descriptionIssue = issues.find(
				(issue) => issue.path[0] === "description",
			);
			const otherIssue = issues.find(
				(issue) => issue.path[0] !== "description",
			);
			descriptionError = descriptionIssue?.message ?? null;
			nameError = otherIssue?.message ?? null;
			return;
		}
		addConcept.mutate({
			body: {
				parent_id: parsed.data.parentId,
				description: parsed.data.description,
				name: parsed.data.name,
			},
		});
	}

	let pathCrumbs = $derived(parentPath.split("."));
</script>

<Dialog.Root
	bind:open
	onOpenChange={(nextOpen) => {
		if (!nextOpen) resetForm();
	}}
>
	<Dialog.Trigger
		class={triggerClassName}
		aria-label="Create concept"
		onclick={(e) => e.stopPropagation()}
	>
		<PlusIcon />
	</Dialog.Trigger>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>Create concept</Dialog.Title>
			<Dialog.Description class="sr-only">
				Create a new ontology concept.
			</Dialog.Description>
		</Dialog.Header>
		<form
			onsubmit={handleSubmit}
			class="flex flex-col gap-4"
		>
			<div class="flex items-center text-sm text-muted-foreground">
				<span class="mr-2 font-medium">Parent: </span>
				{#each pathCrumbs as c, i (i)}
					<div class="flex items-center last:text-dodger-blue-500">
						{c}
						{#if i + 1 < pathCrumbs.length}
							<ChevronRightIcon class="mx-1 size-3" />
						{/if}
					</div>
				{/each}
			</div>
			<Field.Group>
				<Field.Field data-invalid={nameError ? true : undefined}>
					<Field.Label for="concept-name">Concept Name</Field.Label>
					<Input
						id="concept-name"
						bind:value={name}
						onblur={() => {
							checkedName = name.trim();
						}}
						required
						aria-invalid={nameError ? "true" : undefined}
					/>
					{#if nameError}
						<Field.Error>{nameError}</Field.Error>
					{/if}
				</Field.Field>
				<Field.Field data-invalid={descriptionError ? true : undefined}>
					<Field.Label for="concept-description">
						Concept Description
					</Field.Label>
					<Textarea
						id="concept-description"
						bind:value={description}
						class="h-37.5 resize-none"
						aria-invalid={descriptionError ? "true" : undefined}
					/>
					{#if descriptionError}
						<Field.Error>{descriptionError}</Field.Error>
					{/if}
				</Field.Field>
			</Field.Group>
			<Button
				type="submit"
				class="w-full"
				disabled={addConcept.isPending}
			>
				Create
			</Button>
		</form>
	</Dialog.Content>
</Dialog.Root>

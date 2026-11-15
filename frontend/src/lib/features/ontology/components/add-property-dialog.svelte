<script lang="ts">
	import type { OntologyProperty } from "#lib/clients/core/types.gen.ts";
	import { Button, buttonVariants } from "#lib/components/ui/button/index.ts";
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import * as Select from "#lib/components/ui/select/index.ts";
	import { PropertyListFormSchema } from "#lib/features/ontology/schemas.ts";
	import { capitalize } from "#lib/formatters.ts";
	import PencilIcon from "@lucide/svelte/icons/pencil";
	import PlusIcon from "@lucide/svelte/icons/plus";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import type { Snippet } from "svelte";

	const DATA_TYPE_OPTIONS = [
		"string",
		"boolean",
		"number",
		"metadata",
	] as const;

	type DataType = (typeof DATA_TYPE_OPTIONS)[number];

	class PropertyRow {
		id = crypto.randomUUID();
		name = $state("");
		value = $state<{
			value: string | boolean | number | string[];
			dataType: DataType;
			inherit: boolean;
			display: boolean;
			definedBy: string;
		}>({
			value: "",
			dataType: "string",
			inherit: true,
			display: false,
			definedBy: "",
		});

		constructor(name = "", prop?: OntologyProperty) {
			this.name = name;
			if (prop) {
				this.value = {
					value: prop.value,
					dataType: prop.dataType,
					inherit: prop.inherit ?? false,
					display: prop.display ?? false,
					definedBy: prop.definedBy ?? "",
				};
			}
		}
	}

	function toRows(values?: Record<string, OntologyProperty>): PropertyRow[] {
		if (!values) return [];
		return Object.entries(values).map(([k, v]) => new PropertyRow(k, v));
	}

	let {
		defaultValues,
		title,
		onSelect,
	}: {
		title: string | Snippet;
		defaultValues?: Record<string, OntologyProperty>;
		onSelect: (value: Record<string, OntologyProperty>) => void;
	} = $props();

	let open = $state(false);
	let entries = $derived(toRows(defaultValues));
	let errorMessage = $state<string | null>(null);

	function resetForm() {
		entries = toRows(defaultValues);
		errorMessage = null;
	}

	function addRow() {
		entries = [...entries, new PropertyRow()];
	}

	function removeRow(index: number) {
		entries = entries.toSpliced(index, 1);
	}

	function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		errorMessage = null;
		const parsed = PropertyListFormSchema.safeParse({
			entries: entries.map((r) => ({ name: r.name, value: r.value })),
		});
		if (!parsed.success) {
			errorMessage =
				parsed.error.issues[0]?.message ?? "Invalid property values.";
			return;
		}
		onSelect(
			Object.fromEntries(
				parsed.data.entries.map((entry) => [
					entry.name,
					{
						...entry.value,
						definedBy: entry.value.definedBy ?? undefined,
					},
				]),
			),
		);
		resetForm();
		open = false;
	}
</script>

<Dialog.Root
	bind:open
	onOpenChange={resetForm}
>
	<Dialog.Trigger
		class={buttonVariants({ variant: "ghost", size: "icon-xs" })}
		aria-label="Edit properties"
	>
		<PencilIcon />
	</Dialog.Trigger>
	<Dialog.Content class="flex h-[90%] min-w-[50%]! flex-col overflow-hidden">
		<Dialog.Header>
			<Dialog.Title>
				{#if typeof title === "string"}
					{title}
				{:else}
					{@render title()}
				{/if}
			</Dialog.Title>
			<Dialog.Description class="sr-only">
				Create, edit, and delete property options.
			</Dialog.Description>
		</Dialog.Header>
		<form
			onsubmit={handleSubmit}
			class="flex min-h-0 flex-1 flex-col gap-2"
		>
			{#if errorMessage}
				<Field.Error>{errorMessage}</Field.Error>
			{/if}
			<div
				class="scrollable flex h-full min-h-0 flex-col justify-between"
			>
				<div class="flex flex-1 flex-col gap-2 py-2">
					{#each entries as entry, index (entry.id)}
						<div
							class="flex h-fit flex-col gap-2 rounded-lg border bg-card p-2"
						>
							<div class="flex w-full items-start gap-3">
								<Field.Field class="flex-1">
									<Field.Label
										for={`prop-name-${entry.id}`}
										class="sr-only"
									>
										Property Name
									</Field.Label>
									<Input
										id={`prop-name-${entry.id}`}
										placeholder="Property Name"
										bind:value={entry.name}
										required
									/>
								</Field.Field>
								<Button
									variant="destructive"
									size="icon-xs"
									type="button"
									onclick={() => removeRow(index)}
									aria-label="Remove property row"
								>
									<Trash2Icon />
								</Button>
							</div>
							<Field.Group
								class="grid w-full grid-cols-2 items-start gap-2"
							>
								<Field.Field class="gap-1">
									<Field.Label for={`prop-val-${entry.id}`}>
										Value
									</Field.Label>
									<Input
										id={`prop-val-${entry.id}`}
										bind:value={
											() =>
												String(entry.value.value ?? ""),
											(v) => (entry.value.value = v)
										}
									/>
								</Field.Field>
								<Field.Field class="gap-1">
									<Field.Label for={`prop-type-${entry.id}`}>
										Data Type
									</Field.Label>
									<Select.Root
										type="single"
										bind:value={entry.value.dataType}
									>
										<Select.Trigger
											id={`prop-type-${entry.id}`}
											class="w-full"
										>
											{capitalize(entry.value.dataType)}
										</Select.Trigger>
										<Select.Content>
											<Select.Group>
												{#each DATA_TYPE_OPTIONS as dt (dt)}
													<Select.Item value={dt}>
														{capitalize(dt)}
													</Select.Item>
												{/each}
											</Select.Group>
										</Select.Content>
									</Select.Root>
								</Field.Field>
								<Field.Field
									orientation="horizontal"
									class="pt-1"
								>
									<Checkbox
										id={`prop-inherit-${entry.id}`}
										bind:checked={entry.value.inherit}
									/>
									<Field.Label
										for={`prop-inherit-${entry.id}`}
									>
										Inherit
									</Field.Label>
								</Field.Field>
								<Field.Field
									orientation="horizontal"
									class="pt-1"
								>
									<Checkbox
										id={`prop-display-${entry.id}`}
										bind:checked={entry.value.display}
									/>
									<Field.Label
										for={`prop-display-${entry.id}`}
									>
										Display
									</Field.Label>
								</Field.Field>
							</Field.Group>
						</div>
					{/each}
				</div>
			</div>
			<Button
				type="button"
				variant="ghost"
				onclick={addRow}
			>
				<PlusIcon data-icon="inline-start" /> Add Row
			</Button>
			<Button
				type="submit"
				class="w-full"
			>
				Save
			</Button>
		</form>
	</Dialog.Content>
</Dialog.Root>

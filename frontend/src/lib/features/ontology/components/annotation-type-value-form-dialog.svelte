<script lang="ts">
	import { Button, buttonVariants } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import PencilIcon from "@lucide/svelte/icons/pencil";
	import PlusIcon from "@lucide/svelte/icons/plus";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import type { Snippet } from "svelte";

	let {
		title,
		defaultValues = [],
		onSelectAction,
	}: {
		title: string | Snippet;
		defaultValues?: string[];
		onSelectAction: (mappings: string[]) => void | Promise<void>;
	} = $props();

	class MappingRow {
		id = crypto.randomUUID();
		type = $state("");
		value = $state("");

		constructor(type = "", value = "") {
			this.type = type;
			this.value = value;
		}
	}

	function toRows(values: string[]): MappingRow[] {
		return values.map((m) => {
			const [type = "", ...rest] = m.split(":");
			return new MappingRow(type, rest.join(":"));
		});
	}

	let open = $state(false);
	let rows = $derived(toRows(defaultValues));
	let saving = $state(false);

	function resetForm() {
		rows = toRows(defaultValues);
	}

	/** Ignores close requests (Escape, the Close button, outside clicks) while a save is pending. */
	function setOpen(value: boolean) {
		if (saving) return;
		resetForm();
		open = value;
	}

	function addRow() {
		rows = [...rows, new MappingRow()];
	}

	function removeRow(index: number) {
		rows = rows.toSpliced(index, 1);
	}

	async function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		if (saving) return;
		const mappings = rows
			.filter((r) => r.type.trim() && r.value.trim())
			.map((r) => `${r.type.trim()}:${r.value.trim()}`);
		saving = true;
		try {
			await onSelectAction(mappings);
		} catch {
			// The caller reports the failure; stay open with the edited rows.
			return;
		} finally {
			saving = false;
		}
		resetForm();
		open = false;
	}
</script>

<Dialog.Root bind:open={() => open, setOpen}>
	<Dialog.Trigger
		class={buttonVariants({ variant: "ghost", size: "icon-xs" })}
		aria-label="Edit annotation mappings"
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
				Create, edit, and delete annotation mappings.
			</Dialog.Description>
		</Dialog.Header>
		<form
			onsubmit={handleSubmit}
			class="flex min-h-0 flex-1 flex-col gap-2"
		>
			<div class="scrollable flex flex-1 flex-col gap-2 py-2">
				{#each rows as row, index (row.id)}
					<div class="flex items-center gap-2">
						<Field.Field class="flex-1">
							<Field.Label
								for={`mapping-type-${row.id}`}
								class="sr-only"
							>
								Annotation Type
							</Field.Label>
							<Input
								id={`mapping-type-${row.id}`}
								placeholder="Annotation Type"
								bind:value={row.type}
								required
							/>
						</Field.Field>
						<Field.Field class="flex-1">
							<Field.Label
								for={`mapping-val-${row.id}`}
								class="sr-only"
							>
								Annotation Value
							</Field.Label>
							<Input
								id={`mapping-val-${row.id}`}
								placeholder="Annotation Value"
								bind:value={row.value}
								required
							/>
						</Field.Field>
						<Button
							type="button"
							variant="destructive"
							size="icon-xs"
							onclick={() => removeRow(index)}
							aria-label="Remove mapping row"
						>
							<Trash2Icon />
						</Button>
					</div>
				{/each}
			</div>
			<Button
				type="button"
				variant="ghost"
				onclick={addRow}
			>
				<PlusIcon data-icon="inline-start" /> Add Mapping
			</Button>
			<Button
				type="submit"
				class="w-full"
				disabled={saving}
			>
				Save
			</Button>
		</form>
	</Dialog.Content>
</Dialog.Root>

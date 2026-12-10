<script lang="ts">
	import type { JobStatus } from "#lib/clients/core/types.gen.ts";
	import { zJobStatus } from "#lib/clients/core/zod.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import ListFilterIcon from "@lucide/svelte/icons/list-filter";
	import { JobFiltersSchema, type JobFilters } from "../schemas.ts";

	let {
		filters,
		onApply,
	}: {
		filters: JobFilters;
		onApply: (filters: JobFilters) => void;
	} = $props();

	const STATUSES = zJobStatus.options;

	let open = $state(false);
	let name = $state("");
	let status = $state<JobStatus | "">("");

	const activeCount = $derived(
		(filters.name.trim() ? 1 : 0) + (filters.status ? 1 : 0),
	);

	function apply(next: JobFilters) {
		const parsed = JobFiltersSchema.safeParse(next);
		if (!parsed.success) return;
		onApply(parsed.data);
		open = false;
	}

	function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		apply({ name, status: status === "" ? null : status });
	}
</script>

<Dialog.Root
	bind:open
	onOpenChange={(nextOpen) => {
		if (nextOpen) {
			name = filters.name;
			status = filters.status ?? "";
		}
	}}
>
	<Dialog.Trigger>
		{#snippet child({ props })}
			<Button
				{...props}
				variant="listButton"
				size="sm"
			>
				<ListFilterIcon /> Filter
				{#if activeCount > 0}
					<span
						class="rounded-full bg-primary px-1.5 text-xs text-primary-foreground"
						>{activeCount}</span
					>
				{/if}
			</Button>
		{/snippet}
	</Dialog.Trigger>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>Job Tracker Filters</Dialog.Title>
			<Dialog.Description class="sr-only">
				Filter jobs by name and status.
			</Dialog.Description>
		</Dialog.Header>
		<form
			onsubmit={handleSubmit}
			class="flex flex-col gap-4"
		>
			<Field.Group>
				<Field.Field>
					<Field.Label for="job-filter-name">Job Name</Field.Label>
					<Input
						id="job-filter-name"
						bind:value={name}
						maxlength={200}
					/>
				</Field.Field>
				<Field.Field>
					<Field.Label for="job-filter-status">Status</Field.Label>
					<NativeSelect.Root
						id="job-filter-status"
						bind:value={status}
						class="w-full"
					>
						<NativeSelect.Option value="">Any</NativeSelect.Option>
						{#each STATUSES as option (option)}
							<NativeSelect.Option value={option}
								>{option}</NativeSelect.Option
							>
						{/each}
					</NativeSelect.Root>
				</Field.Field>
			</Field.Group>
			<Dialog.Footer>
				<Button
					type="button"
					variant="secondary"
					onclick={() => apply({ name: "", status: null })}
					>Clear</Button
				>
				<Button type="submit">Ok</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>

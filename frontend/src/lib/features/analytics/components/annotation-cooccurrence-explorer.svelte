<script lang="ts">
	import { client } from "#lib/api.ts";
	import { analyticsAnnotationCooccurrenceOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { AnalyticsAnnotationCooccurrenceData } from "#lib/clients/core/types.gen.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import CooccurrenceHeatmap from "#lib/features/analytics/components/cooccurrence-heatmap.svelte";
	import {
		annotationCooccurrenceFiltersSchema,
		COOCCURRENCE_BY_OPTIONS,
		type AnnotationCooccurrenceFiltersInput,
	} from "#lib/features/analytics/schemas.ts";
	import { createQuery } from "@tanstack/svelte-query";
	import { z } from "zod";

	type CooccurrenceQuery = AnalyticsAnnotationCooccurrenceData["query"];

	let filters = $state<AnnotationCooccurrenceFiltersInput>({
		by: "value",
		top: "50",
		min_count: "1",
		type: "",
	});

	const parsed = $derived(
		annotationCooccurrenceFiltersSchema.safeParse(filters),
	);
	const fieldErrors = $derived(
		parsed.success ? {} : z.flattenError(parsed.error).fieldErrors,
	);

	// The parameters of the last valid input; invalid input keeps the previous request.
	let applied = $state<CooccurrenceQuery>({
		by: "value",
		top: 50,
		min_count: 1,
	});

	function setFilter<Field extends keyof AnnotationCooccurrenceFiltersInput>(
		field: Field,
		value: AnnotationCooccurrenceFiltersInput[Field],
	) {
		filters[field] = value;
		if (parsed.success) {
			applied = parsed.data;
		}
	}

	const cooccurrenceQuery = createQuery(() =>
		analyticsAnnotationCooccurrenceOptions({ client, query: applied }),
	);
</script>

{#snippet fieldError(id: string, messages: string[] | undefined)}
	{#if messages}
		<p
			{id}
			role="alert"
			class="text-sm text-destructive"
		>
			{messages[0]}
		</p>
	{/if}
{/snippet}

<div class="flex flex-col gap-4">
	<div class="flex flex-wrap items-start gap-4">
		<div class="flex flex-col gap-1">
			<Label for="cooccurrence-by">By</Label>
			<NativeSelect.Root
				id="cooccurrence-by"
				bind:value={() => filters.by, (value) => setFilter("by", value)}
			>
				{#each COOCCURRENCE_BY_OPTIONS as option (option)}
					<NativeSelect.Option value={option}
						>{option}</NativeSelect.Option
					>
				{/each}
			</NativeSelect.Root>
		</div>
		<div class="flex flex-col gap-1">
			<Label for="cooccurrence-top">Top</Label>
			<Input
				id="cooccurrence-top"
				inputmode="numeric"
				aria-invalid={fieldErrors.top ? true : undefined}
				aria-describedby={fieldErrors.top
					? "cooccurrence-top-error"
					: undefined}
				bind:value={
					() => filters.top, (value) => setFilter("top", value)
				}
			/>
			{@render fieldError("cooccurrence-top-error", fieldErrors.top)}
		</div>
		<div class="flex flex-col gap-1">
			<Label for="cooccurrence-min-count">Min count</Label>
			<Input
				id="cooccurrence-min-count"
				inputmode="numeric"
				aria-invalid={fieldErrors.min_count ? true : undefined}
				aria-describedby={fieldErrors.min_count
					? "cooccurrence-min-count-error"
					: undefined}
				bind:value={
					() => filters.min_count,
					(value) => setFilter("min_count", value)
				}
			/>
			{@render fieldError(
				"cooccurrence-min-count-error",
				fieldErrors.min_count,
			)}
		</div>
		<div class="flex flex-col gap-1">
			<Label for="cooccurrence-type">Type</Label>
			<Input
				id="cooccurrence-type"
				bind:value={
					() => filters.type, (value) => setFilter("type", value)
				}
			/>
		</div>
	</div>

	{#if cooccurrenceQuery.isPending}
		<Spinner />
	{:else if cooccurrenceQuery.isError}
		<p
			role="alert"
			class="text-sm text-destructive"
		>
			Failed to load annotation co-occurrence.
		</p>
	{:else if cooccurrenceQuery.data.rows.length === 0}
		<p class="text-sm text-muted-foreground">
			No co-occurring annotations found.
		</p>
	{:else}
		<CooccurrenceHeatmap rows={cooccurrenceQuery.data.rows} />
	{/if}
</div>

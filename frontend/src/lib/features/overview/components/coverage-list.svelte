<script lang="ts">
	import type { AnalyticsOverview } from "#lib/clients/core/types.gen.ts";
	import { coverage } from "#lib/features/overview/overview.ts";

	type Props = { totals: AnalyticsOverview };

	let { totals }: Props = $props();

	const lines = $derived([
		{
			label: "Sentences with a topic",
			part: totals.topic_sentence_count,
			total: totals.sentence_count,
			unit: "sentences",
		},
		{
			label: "Mentions linked to the KB",
			part: totals.kb_linked_mention_count,
			total: totals.kb_eligible_mention_count,
			unit: "mentions",
		},
	]);
</script>

<dl class="grid grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-4">
	{#each lines as { label, part, total, unit } (label)}
		{@const percent = coverage(part, total)}
		<div class="flex flex-col gap-1">
			<dt class="text-muted-foreground">{label}</dt>
			{#if percent === null}
				<dd class="text-muted-foreground">Not available</dd>
			{:else}
				<dd class="text-2xl font-semibold tabular-nums">{percent}</dd>
				<dd class="text-xs text-muted-foreground tabular-nums">
					{part.toLocaleString()} of {total.toLocaleString()}
					{unit}
				</dd>
			{/if}
		</div>
	{/each}
</dl>

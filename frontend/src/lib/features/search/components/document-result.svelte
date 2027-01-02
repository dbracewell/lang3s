<script lang="ts">
	import type { DocumentSearchItem } from "#lib/clients/core/types.gen.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import HighlightedText from "#lib/features/search/components/highlighted-text.svelte";
	import { resolve } from "$app/paths";

	interface Props {
		document: DocumentSearchItem;
		/** The criteria it matched. Empty if that needs no mention. */
		matches: { key: string; label: string }[];
	}

	let { document, matches }: Props = $props();
</script>

<a
	href={resolve("/(main)/documents/[id]", { id: document.id })}
	class="link font-bold"
>
	{sanitizeText(document.title)}
</a>
{#if matches.length > 0}
	<div class="flex max-w-full flex-wrap items-center gap-1 text-sm">
		<span class="text-muted-foreground">Matched</span>
		{#each matches as { key, label } (key)}
			<Badge
				variant="secondary"
				class="max-w-full shrink"
				title={label}
			>
				<span class="truncate">{label}</span>
			</Badge>
		{/each}
	</div>
{/if}
{#each document.sentences as sentence (sentence.id)}
	<p class="text-sm">
		<HighlightedText
			text={sentence.text}
			ranges={sentence.ranges}
		/>
	</p>
{/each}

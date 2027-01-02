<script lang="ts">
	import { Button } from "#lib/components/ui/button/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import { similarSearchQuery } from "#lib/features/common/search-links.ts";
	import type { Lang3sTextAnnotation } from "#lib/features/common/text-classes.ts";
	import TextAnnotation from "#lib/features/documents/components/text-annotation.svelte";
	import { cn } from "#lib/utils.ts";
	import { resolve } from "$app/paths";
	import FileSearchIcon from "@lucide/svelte/icons/file-search";

	interface Props {
		sentence: Lang3sTextAnnotation;
		documentId: string;
		annotations: string[];
		index: number;
		/** Whether the URL points to this sentence. */
		current: boolean;
	}

	let { sentence, documentId, annotations, index, current }: Props = $props();

	const similarQuery = $derived(
		similarSearchQuery({ documentId, sentenceId: sentence.id }),
	);
</script>

<!-- The group has a name because the annotations have their own hover groups. -->
<div
	aria-current={current ? "true" : undefined}
	class="group/sentence flex items-center justify-between gap-2"
>
	<div
		data-sentence="true"
		class={cn(
			"flex min-w-0 flex-1 flex-wrap items-start gap-1 p-2 text-sm",
			index % 2 === 0
				? "bg-white dark:bg-zinc-900"
				: "bg-gray-100 dark:bg-zinc-800",
			current &&
				"bg-yellow-100 ring-2 ring-yellow-500 ring-inset dark:bg-yellow-950",
		)}
	>
		{#each sentence.interleave(annotations) as tokenAnnotation, z (z)}
			<TextAnnotation annotation={tokenAnnotation} />
		{/each}
	</div>
	<Button
		href={resolve(`/(main)/search${similarQuery}`)}
		variant="ghost"
		size="icon-sm"
		aria-label={`Find documents similar to the sentence: ${sanitizeText(sentence.content)}`}
		title="Find similar"
		class="opacity-0 group-hover/sentence:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100"
	>
		<FileSearchIcon />
	</Button>
</div>

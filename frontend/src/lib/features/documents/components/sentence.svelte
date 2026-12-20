<script lang="ts">
	import type { Lang3sTextAnnotation } from "#lib/features/common/text-classes.ts";
	import TextAnnotation from "#lib/features/documents/components/text-annotation.svelte";
	import { cn } from "#lib/utils.ts";

	interface Props {
		sentence: Lang3sTextAnnotation;
		annotations: string[];
		index: number;
	}

	let { sentence, annotations, index }: Props = $props();
</script>

<div class="flex items-center justify-between gap-2">
	<div
		data-sentence="true"
		class={cn(
			"flex flex-1 flex-wrap items-start gap-1 p-2 text-sm",
			index % 2 === 0
				? "bg-white dark:bg-zinc-900"
				: "bg-gray-100 dark:bg-zinc-800",
		)}
	>
		{#each sentence.interleave(annotations) as tokenAnnotation, z (z)}
			<TextAnnotation annotation={tokenAnnotation} />
		{/each}
	</div>
</div>

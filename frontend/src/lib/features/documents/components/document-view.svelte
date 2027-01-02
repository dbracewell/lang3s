<script lang="ts">
	import { client } from "#lib/api.ts";
	import { ontologyGetMappingOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { Document } from "#lib/clients/core/types.gen.ts";
	import { OntologySelectorDialog } from "#lib/components/ontology-selector/index.ts";
	import { ScrollableBox } from "#lib/components/scrollable-box/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		DEFAULT_ENTITY_TYPES,
		DEFAULT_ONTOLOGY_COLOR,
	} from "#lib/features/common/constants.ts";
	import { Lan3gsDocument } from "#lib/features/common/text-classes.ts";
	import Sentence from "#lib/features/documents/components/sentence.svelte";
	import Pallette from "@lucide/svelte/icons/palette";
	import { page } from "$app/state";
	import { createQuery } from "@tanstack/svelte-query";
	import { queryParameters, ssp } from "sveltekit-search-params";
	interface Props {
		documentData: Document;
	}

	let { documentData }: Props = $props();

	const params = queryParameters(
		{
			tags: ssp.array(DEFAULT_ENTITY_TYPES),
		},
		{ showDefaults: false },
	);

	const ontologyMappingQuery = createQuery(() => ({
		...ontologyGetMappingOptions({
			client,
		}),
	}));

	const document = $derived.by(() => {
		const ontologyMapping = ontologyMappingQuery.data;
		if (ontologyMapping == null) {
			return null;
		}

		return new Lan3gsDocument({
			...documentData,
			text: {
				...documentData.text,
				annotations: documentData.text.annotations?.map(
					(annotation) => {
						const mapping =
							`${annotation.type_}:${annotation.value}`.toLowerCase();
						return {
							...annotation,
							value:
								ontologyMapping.mapping[mapping]?.name ??
								annotation.value,
							color:
								ontologyMapping.mapping[mapping]?.color ??
								DEFAULT_ONTOLOGY_COLOR,
						};
					},
				),
			},
		});
	});

	const documentId = $derived(documentData.id);
	const sentenceId = $derived(page.url.searchParams.get("sentence"));

	/** Scrolls the box to the sentence in the URL, or to the top. Runs again only if the sentence or document changes. */
	function scrollToSentence(box: HTMLElement) {
		void [documentId, sentenceId];
		const row = box.querySelector<HTMLElement>('[aria-current="true"]');
		// Offsets, because the page is scaled by an animation while it opens.
		// A sentence that is higher than the box starts at its top.
		box.scrollTop = row
			? row.offsetTop -
				Math.max(0, (box.clientHeight - row.offsetHeight) / 2)
			: 0;
	}
</script>

{#if document == null}
	<Spinner />
{:else}
	<ScrollableBox.Container class="gap-3 bg-background py-2 inset-shadow-sm">
		<ScrollableBox.ScrollArea
			class="gap-2"
			outerClass="relative"
			{@attach scrollToSentence}
		>
			{#each document.text?.sentences ?? [] as sentence, index (index)}
				<Sentence
					{index}
					{sentence}
					{documentId}
					current={sentence.id === sentenceId}
					annotations={params.tags}
				/>
			{/each}
		</ScrollableBox.ScrollArea>

		<OntologySelectorDialog
			size="sm"
			variant="listButton"
			class="w-fit"
			defaultCheckedNodes={params.tags}
			onSelect={(selectedNodes) => {
				params.tags = selectedNodes;
			}}
		>
			{#snippet trigger()}
				<Pallette /> Select annotations to view
			{/snippet}
		</OntologySelectorDialog>
	</ScrollableBox.Container>
{/if}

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

		console.log(JSON.stringify(ontologyMapping));

		return new Lan3gsDocument({
			...documentData,
			text: {
				...documentData.text,
				annotations: documentData.text.annotations?.map(
					(annotation) => {
						const mapping =
							`${annotation.type_}:${annotation.value}`.toLowerCase();
						console.log(mapping, ontologyMapping.mapping[mapping]);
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
</script>

{#if document == null}
	<Spinner />
{:else}
	<ScrollableBox.Container class="gap-3 bg-background py-2 inset-shadow-sm">
		<ScrollableBox.ScrollArea class="gap-2">
			{#each document.text?.sentences ?? [] as sentence, index (index)}
				<Sentence
					{index}
					{sentence}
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

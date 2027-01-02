<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsGetOneOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import * as Card from "#lib/components/ui/card/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import DocumentView from "#lib/features/documents/components/document-view.svelte";
	import FindSimilarButton from "#lib/features/documents/components/find-similar-button.svelte";
	import { createQuery } from "@tanstack/svelte-query";
	import type { PageProps } from "./$types";

	let { params }: PageProps = $props();

	const documentQuery = createQuery(() =>
		documentsGetOneOptions({
			client,
			path: { document_id: params.id },
		}),
	);
</script>

<svelte:head>
	<title>{documentQuery.data?.title ?? "Document"} | Lang3s</title>
</svelte:head>

{#if documentQuery.isLoading}
	<div class="flex flex-col items-center justify-center gap-2 p-4">
		<div class="text-lg font-bold">Loading...</div>
	</div>
{:else if documentQuery.isError}
	<div class="flex flex-col items-center justify-center gap-2 p-4">
		<div class="text-lg font-bold text-destructive">
			Error: {documentQuery.error.reason ?? "Unknown error"}
		</div>
	</div>
{:else if documentQuery.data}
	<div class="flex h-full flex-1 animate-zoomin overflow-hidden">
		<Card.Root class="m-1 flex min-h-0 flex-1 flex-col">
			<Card.Header class="wrap-anywhere">
				<Card.Title>{documentQuery.data.title}</Card.Title>
				<Card.Description
					class="flex flex-wrap gap-2 text-xs text-muted-foreground"
				>
					{#each Object.entries(documentQuery.data.metadata_json ?? {}).filter(([k, _]) => k !== "mime-type") as [k, v] (k)}
						<div>
							<span class="font-medium">{sanitizeText(k)}</span> : {sanitizeText(
								String(v),
							)}
						</div>
					{/each}
				</Card.Description>
				<Card.Action>
					<FindSimilarButton
						documentId={documentQuery.data.id}
						title={documentQuery.data.title}
					/>
				</Card.Action>
			</Card.Header>
			<Card.Content class="flex h-full min-h-0 flex-1">
				<DocumentView documentData={documentQuery.data} />
			</Card.Content>
		</Card.Root>
	</div>
{/if}

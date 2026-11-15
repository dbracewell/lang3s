<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsGetOneOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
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
	<div class="flex flex-col gap-2 p-4">
		<h1 class="text-xl font-bold">{documentQuery.data.title}</h1>
		<p>{documentQuery.data.text.content}</p>
	</div>
{/if}

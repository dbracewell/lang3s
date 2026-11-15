<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsGetOneOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { page } from "$app/state";
	import { createQuery } from "@tanstack/svelte-query";

	if (!page.params.id) {
		throw new Error("Document ID is required");
	}

	const document = createQuery(() => ({
		...documentsGetOneOptions({
			client,
			path: {
				document_id: page.params.id!,
			},
		}),
	}));
</script>

{#if document.isLoading}
	<div class="flex flex-col items-center justify-center gap-2 p-4">
		<div class="text-lg font-bold">Loading...</div>
	</div>
{:else if document.isError}
	<div class="flex flex-col items-center justify-center gap-2 p-4">
		<div class="text-lg font-bold text-red-500">
			Error: {document.error.reason ?? "Unknown error"}
		</div>
	</div>
{:else if document.data}
	<div class="flex flex-col gap-2 p-4">
		<h1 class="text-xl font-bold">{document.data.title}</h1>
		<p>{document.data.text.content}</p>
	</div>
{/if}

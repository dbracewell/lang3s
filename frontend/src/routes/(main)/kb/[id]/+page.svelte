<script lang="ts">
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import {
		KbEntityProfileView,
		parseKbEntityId,
	} from "#lib/features/kb/index.ts";
	import type { PageProps } from "./$types";

	let { params }: PageProps = $props();

	const kbId = $derived(parseKbEntityId(params.id));
</script>

<svelte:head>
	<title>Knowledge Base Entity | Lang3s</title>
</svelte:head>

{#if kbId === null}
	<div class="flex flex-1 flex-col items-center justify-center gap-4 p-4">
		<Alert.Root class="max-w-lg">
			<Alert.Title>Entity not found</Alert.Title>
			<Alert.Description>
				Invalid Knowledge Base entity identifier.
			</Alert.Description>
		</Alert.Root>
		<Button
			variant="outline"
			href="/kb"
		>
			Back to Knowledge Base
		</Button>
	</div>
{:else}
	<KbEntityProfileView {kbId} />
{/if}

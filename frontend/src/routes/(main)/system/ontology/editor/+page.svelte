<script lang="ts">
	import { page } from "$app/state";
	import { OntologyEditor } from "#lib/features/ontology/index.ts";

	let selectedNode = $derived(page.url.searchParams.get("path") ?? undefined);
</script>

<div class="flex h-full min-h-0 w-full flex-1 flex-col gap-3">
	<header class="flex flex-col">
		<h1>Ontology Editor</h1>
		<p class="pageSubheading text-muted-foreground">
			Edit the system Ontology
		</p>
	</header>
	<OntologyEditor {selectedNode} />
</div>

<script lang="ts">
	import { page } from "$app/state";
	import { OntologyViewer } from "#lib/features/ontology/index.ts";

	let path = $derived(page.url.searchParams.get("path") ?? undefined);
</script>

<div class="flex h-full min-h-0 w-full flex-1 flex-col gap-3">
	<header class="flex flex-col">
		<h1>Ontology Viewer</h1>
		<p class="pageSubheading text-muted-foreground">
			View and explore the system ontology
		</p>
	</header>
	<OntologyViewer {path} />
</div>

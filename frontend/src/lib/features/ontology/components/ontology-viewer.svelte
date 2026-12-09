<script lang="ts">
	import { OntologySelector } from "#lib/components/ontology-selector/index.ts";
	import OntologyViewerInformationPanel from "./ontology-viewer-information-panel.svelte";

	let { path }: { path?: string } = $props();
</script>

<div class="flex h-full min-h-0 w-full min-w-0 flex-1 gap-3">
	<OntologySelector.Provider selectedNode={path}>
		<OntologySelector.SelectedInformation
			class="scrollable hidden h-full min-h-0 sm:flex sm:w-75 lg:w-125"
		>
			<OntologyViewerInformationPanel />
		</OntologySelector.SelectedInformation>
		<div
			class="flex h-full min-h-full flex-1 flex-col justify-between gap-2 overflow-hidden"
		>
			<OntologySelector.Container orientation="vertical">
				<OntologySelector.BreadCrumbs maxBreadcrumbs={8} />
				<OntologySelector.Sections
					class="text-base"
					sectionWidth={300}
				/>
			</OntologySelector.Container>
		</div>
	</OntologySelector.Provider>
</div>

<script lang="ts">
	import { buttonVariants } from "#lib/components/ui/button/index.ts";
	import { cn } from "#lib/utils.ts";
	import AddConceptDialog from "./add-concept-dialog.svelte";
	import DeleteConceptButton from "./delete-concept-button.svelte";
	import OntologyEditorInformationPanel from "./ontology-editor-information-panel.svelte";
	import {
		OntologySelector,
		type Section,
		type SectionItem,
	} from "#lib/components/ontology-selector/index.ts";

	let { selectedNode }: { selectedNode?: string } = $props();
</script>

{#snippet sectionFooter(section: Section)}
	{@const pathParts = section[0]?.path.split(".") ?? []}
	{@const parentPath = pathParts.slice(0, pathParts.length - 1).join(".")}
	{#if section[0]}
		<div class="px-2 py-2">
			<AddConceptDialog
				parentId={section[0].parent_id ?? -1}
				{parentPath}
				triggerClassName={cn(
					buttonVariants({
						variant: "outline",
						size: "sm",
					}),
					"w-full",
				)}
			/>
		</div>
	{/if}
{/snippet}

{#snippet entryAddButton(item: SectionItem)}
	<AddConceptDialog
		parentId={item.id}
		parentPath={item.path}
		triggerClassName={buttonVariants({
			variant: "ghost",
			size: "icon-xs",
		})}
	/>
{/snippet}

{#snippet entryDeleteButton(item: SectionItem)}
	{#if item.path.split(".").length !== 2}
		<DeleteConceptButton nodeId={item.id} />
	{/if}
{/snippet}

<div class="flex h-full min-h-0 w-full min-w-0 flex-1 gap-3">
	<OntologySelector.Provider {selectedNode}>
		<OntologySelector.SelectedInformation
			class="scrollable hidden h-full min-h-0 sm:flex sm:w-75 lg:w-125"
		>
			<OntologyEditorInformationPanel />
		</OntologySelector.SelectedInformation>
		<div
			class="flex h-full min-h-full flex-1 flex-col justify-between gap-2 overflow-hidden"
		>
			<OntologySelector.Container orientation="vertical">
				<OntologySelector.BreadCrumbs maxBreadcrumbs={8} />
				<OntologySelector.Sections
					class="text-base"
					sectionWidth={300}
					{sectionFooter}
					entryToolButtons={[entryDeleteButton]}
					entryAlternativeNextButton={entryAddButton}
				/>
			</OntologySelector.Container>
		</div>
	</OntologySelector.Provider>
</div>

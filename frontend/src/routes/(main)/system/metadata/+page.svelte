<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { Button } from "#lib/components/ui/button/index.js";
	import {
		MetadataDialog,
		MetadataTable,
	} from "#lib/features/metadata/index.js";
	import { PlusIcon } from "@lucide/svelte";
</script>

<ScrollableBox.Container class="m-1">
	<ScrollableBox.Header>
		<h1>Metadata Editor</h1>
		<p class="pageSubheading">
			Add, edit, and delete metadata associated with documents, sentences,
			and annotations
		</p>
	</ScrollableBox.Header>
	<div class="flex items-center justify-end">
		<Button
			href="?edit=true"
			variant="listButton"
			size="sm"
			class="mb-3 w-fit"
		>
			<PlusIcon /> Add Metadata
		</Button>
	</div>
	<ScrollableBox.ScrollArea outerClass="p-0! bg-card">
		<MetadataTable />
	</ScrollableBox.ScrollArea>
</ScrollableBox.Container>
<MetadataDialog />

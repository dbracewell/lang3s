<script lang="ts">
	import { Button } from "#lib/components/ui/button/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import { similarSearchQuery } from "#lib/features/common/search-links.ts";
	import { resolve } from "$app/paths";
	import FileSearchIcon from "@lucide/svelte/icons/file-search";

	let { documentId, title }: { documentId: string; title: string } = $props();
</script>

<Button
	href={resolve(`/(main)/search${similarSearchQuery({ documentId })}`)}
	variant="outline"
	size="sm"
	aria-label={`Find similar documents to ${sanitizeText(title)}`}
>
	<FileSearchIcon data-icon="inline-start" />
	Find similar
</Button>

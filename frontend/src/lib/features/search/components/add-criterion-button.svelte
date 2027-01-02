<script lang="ts">
	import { Button } from "#lib/components/ui/button/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import {
		hasCriterion,
		isFull,
		type SearchCriterion,
		type SearchState,
	} from "#lib/features/search/schemas.ts";
	import CheckIcon from "@lucide/svelte/icons/check";
	import PlusIcon from "@lucide/svelte/icons/plus";

	interface Props {
		criterion: SearchCriterion;
		name: string;
		search: SearchState;
		onAdd: (criterion: SearchCriterion) => void;
	}

	let { criterion, name, search, onAdd }: Props = $props();

	const added = $derived(hasCriterion(search, criterion));
	const disabled = $derived(added || isFull(search));
</script>

<!-- Not `disabled`, which would take the focus away from the button that was just used. -->
<Button
	type="button"
	variant="outline"
	size="xs"
	class="aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
	aria-label={`${added ? "Added" : "Add"} ${sanitizeText(name)}`}
	aria-disabled={disabled}
	onclick={() => {
		if (!disabled) onAdd(criterion);
	}}
>
	{#if added}
		<CheckIcon />
		Added
	{:else}
		<PlusIcon />
		Add
	{/if}
</Button>

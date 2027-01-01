<script lang="ts">
	import * as InputGroup from "#lib/components/ui/input-group/index.ts";
	import {
		parseSearchState,
		searchStateQuery,
	} from "#lib/features/search/schemas.ts";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import SearchIcon from "@lucide/svelte/icons/search";

	let { class: className }: { class?: string } = $props();

	// The same parameters mean something else on other pages.
	const search = $derived(
		page.url.pathname === resolve("/(main)/search")
			? parseSearchState(page.url.searchParams)
			: undefined,
	);
	const urlQuery = $derived(search?.q ?? "");
	// Depends only on the query, so that opening a tab keeps what the user is typing.
	let text = $derived(urlQuery);

	function handleSubmit(event: SubmitEvent) {
		event.preventDefault();
		const q = text.trim();
		if (q === "") return;
		const query = searchStateQuery({ ...search, q, offset: 0 });
		void goto(resolve(`/(main)/search${query}`));
	}
</script>

<form
	role="search"
	class={className}
	onsubmit={handleSubmit}
>
	<InputGroup.Root class="bg-background dark:bg-background">
		<InputGroup.Input
			type="search"
			aria-label="Search the corpus"
			placeholder="Search the corpus..."
			bind:value={text}
		/>
		<InputGroup.Addon>
			<SearchIcon aria-hidden="true" />
		</InputGroup.Addon>
	</InputGroup.Root>
</form>

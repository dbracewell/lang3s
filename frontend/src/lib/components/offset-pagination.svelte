<script lang="ts">
	import * as Pagination from "#lib/components/ui/pagination/index.ts";
	import { goto } from "$app/navigation";
	import { page } from "$app/state";

	interface Props {
		/** Total number of rows. */
		total: number;
		/** Current row offset (from the `offset` search param). */
		offset: number;
		perPage: number;
		/** Search param holding the offset. */
		param?: string;
		class?: string;
	}

	let {
		total,
		offset,
		perPage,
		param = "offset",
		class: className = "mt-2 flex justify-end",
	}: Props = $props();

	const currentPage = $derived(Math.floor(offset / perPage) + 1);

	function navigateToOffset(nextOffset: number, replace = false) {
		const url = new URL(page.url.href);
		url.searchParams.set(param, String(nextOffset));
		// eslint-disable-next-line svelte/no-navigation-without-resolve
		void goto(url, { replace, reset: false });
	}

	// If the offset points past the last row (e.g. after deleting the last
	// item on a page, or a hand-edited URL), jump to the last real page.
	$effect(() => {
		if (total > 0 && offset >= total) {
			const lastPageOffset = (Math.ceil(total / perPage) - 1) * perPage;
			navigateToOffset(lastPageOffset, true);
		}
	});
</script>

{#if total > perPage}
	<Pagination.Root
		count={total}
		{perPage}
		page={currentPage}
		onPageChange={(p) => navigateToOffset(Math.max(0, (p - 1) * perPage))}
		class={className}
	>
		{#snippet children({ pages, currentPage: activePage })}
			<Pagination.Content>
				<Pagination.Item>
					<Pagination.Previous />
				</Pagination.Item>
				{#each pages as item (item.key)}
					<Pagination.Item>
						{#if item.type === "ellipsis"}
							<Pagination.Ellipsis />
						{:else}
							<Pagination.Link
								page={item}
								isActive={activePage === item.value}
							>
								{item.value}
							</Pagination.Link>
						{/if}
					</Pagination.Item>
				{/each}
				<Pagination.Item>
					<Pagination.Next />
				</Pagination.Item>
			</Pagination.Content>
		{/snippet}
	</Pagination.Root>
{/if}

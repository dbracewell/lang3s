<script lang="ts">
	import type { ErrorDetail } from "#lib/clients/core/types.gen.ts";
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Empty from "#lib/components/ui/empty/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { isServiceUnavailableError } from "#lib/features/common/errors.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import type { SearchState } from "#lib/features/search/schemas.ts";
	import CircleAlertIcon from "@lucide/svelte/icons/circle-alert";
	import type { CreateQueryResult } from "@tanstack/svelte-query";
	import type { Snippet } from "svelte";

	interface Props {
		search: SearchState;
		/** The query of the open tab. */
		query: Pick<
			CreateQueryResult<{ total?: number }, ErrorDetail>,
			"data" | "error" | "refetch"
		>;
		onWordsOnly: () => void;
		/** The list items of the results. */
		children: Snippet;
	}

	let { search, query, onWordsOnly, children }: Props = $props();

	const total = $derived(query.data?.total ?? 0);
	const unavailable = $derived(isServiceUnavailableError(query.error));
</script>

{#if query.data}
	{#if total === 0}
		<Empty.Root>
			<Empty.Header>
				<Empty.Title>No {search.tab} found</Empty.Title>
				<Empty.Description>
					Try other words, or look in the other tabs.
				</Empty.Description>
			</Empty.Header>
		</Empty.Root>
	{:else}
		<!-- Every page of results starts at the top. -->
		{#key search}
			<ScrollableBox.ScrollArea>
				<ul
					class="flex flex-col gap-4 wrap-anywhere *:flex *:flex-col *:items-start *:gap-1"
				>
					{@render children()}
				</ul>
			</ScrollableBox.ScrollArea>
		{/key}
		<OffsetPagination
			{total}
			offset={search.offset}
			perPage={PAGE_SIZE}
		/>
	{/if}
{:else if query.error}
	<Alert.Root variant="destructive">
		<CircleAlertIcon />
		<Alert.Description>
			{unavailable
				? sanitizeText(query.error.detail)
				: `Could not search the ${search.tab}.`}
			<div class="mt-2 flex flex-wrap gap-2">
				{#if unavailable && !search.wordsOnly}
					<Button
						type="button"
						variant="outline"
						size="xs"
						onclick={onWordsOnly}
					>
						Search by words only
					</Button>
				{/if}
				<Button
					type="button"
					variant="outline"
					size="xs"
					onclick={() => query.refetch()}
				>
					Retry
				</Button>
			</div>
		</Alert.Description>
	</Alert.Root>
{:else}
	<div
		role="status"
		class="flex flex-col gap-4"
	>
		<span class="sr-only">Searching the {search.tab}</span>
		{#each { length: 5 }, index (index)}
			<Skeleton class="h-14 w-full" />
		{/each}
	</div>
{/if}

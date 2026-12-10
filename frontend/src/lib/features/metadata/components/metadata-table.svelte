<script lang="ts">
	import { client } from "#lib/api.ts";
	import { metadataGetBySourceOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { GlobalMetadataLinkedSource } from "#lib/clients/core/types.gen.ts";
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import { buttonVariants } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		TableBody,
		TableCaption,
		TableCell,
	} from "#lib/components/ui/table/index.ts";
	import TableHead from "#lib/components/ui/table/table-head.svelte";
	import TableHeader from "#lib/components/ui/table/table-header.svelte";
	import TableRow from "#lib/components/ui/table/table-row.svelte";
	import Table from "#lib/components/ui/table/table.svelte";
	import type { SortDirection } from "#lib/features/auth/schemas.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import {
		type MetadataSortBy,
		parseMetadataSort,
		sortMetadataRows,
	} from "#lib/features/metadata/schemas.ts";
	import ArrowDownIcon from "@lucide/svelte/icons/arrow-down";
	import ArrowUpIcon from "@lucide/svelte/icons/arrow-up";
	import PencilIcon from "@lucide/svelte/icons/pencil";
	import { createQuery } from "@tanstack/svelte-query";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import DeleteMetadataButton from "./delete-metadata-button.svelte";

	const metadataQuery = createQuery(() => ({
		...metadataGetBySourceOptions({ client }),
	}));

	type MetadataRowEntry = {
		key: string;
		source: string;
		name: string;
		dataType: string;
		formatter: string | null | undefined;
		data: GlobalMetadataLinkedSource;
	};

	let rows = $derived.by<MetadataRowEntry[]>(() => {
		const metadata = metadataQuery.data;
		if (!metadata) return [];
		const list: MetadataRowEntry[] = [];
		for (const [source, items] of Object.entries(metadata)) {
			for (const [name, data] of Object.entries(items)) {
				list.push({
					key: `${source}-${name}`,
					source,
					name,
					dataType: data.data_type,
					formatter: data.formatter,
					data,
				});
			}
		}
		return list;
	});

	let sort = $derived(parseMetadataSort(page.url.searchParams));
	let offset = $derived(
		sanitizeOffsetParam(page.url.searchParams.get("offset")),
	);
	let sortedRows = $derived(
		sortMetadataRows(rows, sort.sortBy, sort.sortDirection),
	);
	let visibleRows = $derived(sortedRows.slice(offset, offset + PAGE_SIZE));

	function setSort(key: MetadataSortBy) {
		let dir: SortDirection = "asc";
		if (sort.sortBy === key && sort.sortDirection === "asc") {
			dir = "desc";
		}
		const url = new URL(page.url.href);
		url.searchParams.set("sort", key);
		url.searchParams.set("dir", dir);
		url.searchParams.delete("offset");
		// eslint-disable-next-line svelte/no-navigation-without-resolve
		void goto(url, { reset: false });
	}

	function ariaSort(key: MetadataSortBy) {
		if (sort.sortBy !== key) return "none";
		return sort.sortDirection === "asc" ? "ascending" : "descending";
	}

	/** The current search params (sort, dir, offset, ...) plus the edit dialog params for `row`. */
	function editSearch(row: MetadataRowEntry) {
		const params = new URL(page.url.href).searchParams;
		params.delete("formatter");
		params.set("edit", "true");
		params.set("id", row.data.id);
		params.set("source", row.data.source);
		params.set("name", row.name);
		params.set("dataType", row.data.data_type);
		if (row.data.formatter) {
			params.set("formatter", row.data.formatter);
		}
		return params.toString();
	}
</script>

{#snippet sortHeader(label: string, key: MetadataSortBy, className: string)}
	<TableHead
		scope="col"
		class={className}
		aria-sort={ariaSort(key)}
	>
		<button
			type="button"
			class="inline-flex items-center gap-1 font-semibold hover:underline"
			onclick={() => setSort(key)}
		>
			{label}
			{#if sort.sortBy === key}
				{#if sort.sortDirection === "asc"}
					<ArrowUpIcon class="size-4" />
				{:else}
					<ArrowDownIcon class="size-4" />
				{/if}
			{/if}
		</button>
	</TableHead>
{/snippet}

{#if metadataQuery.isPending}
	<Spinner />
{:else if metadataQuery.error}
	<p class="text-sm text-destructive">
		{metadataQuery.error.reason ?? "Failed to load metadata"}
	</p>
{:else}
	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<div
		tabindex="0"
		role="region"
		aria-label="Global metadata definitions"
		class="scrollable min-h-0 flex-1 [scrollbar-gutter:stable] overflow-auto rounded-lg border bg-card"
	>
		<Table
			containerClass="overflow-visible"
			class="border-separate border-spacing-0"
		>
			<TableCaption class="sr-only"
				>Global metadata definitions</TableCaption
			>
			<TableHeader class="sticky top-0 z-10">
				<TableRow class="bg-muted">
					{@render sortHeader(
						"Source",
						"source",
						"p-1 pl-4 text-left",
					)}
					{@render sortHeader("Name", "name", "p-1 text-left")}
					{@render sortHeader(
						"Data Type",
						"dataType",
						"p-1 text-left",
					)}
					{@render sortHeader(
						"Formatter",
						"formatter",
						"p-1 text-left",
					)}
					<TableHead scope="col"
						><span class="sr-only">Actions</span></TableHead
					>
				</TableRow>
			</TableHeader>
			<TableBody>
				{#each visibleRows as row (row.key)}
					<TableRow class="bg-alternate-row odd:bg-row">
						<TableCell class="p-1 pl-4">{row.source}</TableCell>
						<TableCell
							scope="row"
							class="p-1 text-left font-normal"
						>
							{row.name}
						</TableCell>
						<TableCell class="p-1">{row.dataType}</TableCell>
						<TableCell class="p-1">{row.formatter ?? ""}</TableCell>
						<TableCell class="w-10 p-1 pr-4">
							<div class="flex items-center gap-2">
								<DeleteMetadataButton
									name={row.name}
									id={row.data.id}
								/>
								<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -->
								<a
									href={resolve(
										`/(main)/system/metadata?${editSearch(row)}`,
									)}
									class={buttonVariants({
										variant: "ghost",
										size: "sm",
									})}
									aria-label={`Edit ${row.name}`}
								>
									<PencilIcon />
								</a>
							</div>
						</TableCell>
					</TableRow>
				{/each}
			</TableBody>
		</Table>
	</div>
	<OffsetPagination
		total={rows.length}
		{offset}
		perPage={PAGE_SIZE}
	/>
{/if}

<script lang="ts">
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import {
		Table,
		TableBody,
		TableCaption,
		TableCell,
		TableHead,
		TableHeader,
		TableRow,
	} from "#lib/components/ui/table/index.ts";
	import type { UserRole } from "#lib/features/auth/permissions.ts";
	import type {
		SortDirection,
		UserSortBy,
	} from "#lib/features/auth/schemas.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import ArrowDownIcon from "@lucide/svelte/icons/arrow-down";
	import ArrowUpIcon from "@lucide/svelte/icons/arrow-up";
	import type { Snippet } from "svelte";
	import { goto } from "$app/navigation";
	import { page } from "$app/state";

	/** A user as returned by `listUsers`. */
	type ListedUser = {
		id: string;
		name: string;
		email: string;
		emailVerified: boolean;
		image: string | null;
		role: UserRole;
		createdAt: Date;
		updatedAt: Date;
	};

	interface Props {
		users: ListedUser[];
		total: number;
		offset: number;
		sortBy: UserSortBy;
		sortDirection: SortDirection;
		/** Per-row actions, rendered in the last column. */
		rowActions: Snippet<[ListedUser]>;
	}

	let { users, total, offset, sortBy, sortDirection, rowActions }: Props =
		$props();

	function setSort(key: UserSortBy) {
		let dir: SortDirection;
		if (sortBy === key) {
			dir = sortDirection === "asc" ? "desc" : "asc";
		} else {
			dir = key === "createdAt" ? "desc" : "asc";
		}
		const url = new URL(page.url.href);
		url.searchParams.set("sort", key);
		url.searchParams.set("dir", dir);
		url.searchParams.delete("offset");
		// eslint-disable-next-line svelte/no-navigation-without-resolve
		void goto(url, { reset: false });
	}

	function ariaSort(key: UserSortBy) {
		if (sortBy !== key) return "none";
		return sortDirection === "asc" ? "ascending" : "descending";
	}
</script>

{#snippet sortButton(label: string, key: UserSortBy)}
	<button
		type="button"
		class="inline-flex items-center gap-1 font-semibold hover:underline"
		onclick={() => setSort(key)}
	>
		{label}
		{#if sortBy === key}
			{#if sortDirection === "asc"}
				<ArrowUpIcon class="size-4" />
			{:else}
				<ArrowDownIcon class="size-4" />
			{/if}
		{/if}
	</button>
{/snippet}

{#snippet sortHeader(label: string, key: UserSortBy, className = "")}
	<TableHead
		scope="col"
		class={className}
		aria-sort={ariaSort(key)}
	>
		{@render sortButton(label, key)}
	</TableHead>
{/snippet}

<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
<div
	class="scrollable min-h-0 flex-1 [scrollbar-gutter:stable] overflow-auto rounded-md border border-border bg-card"
	tabindex="0"
	role="region"
	aria-label="Users"
>
	<Table
		containerClass="overflow-visible"
		class="border-separate border-spacing-0"
	>
		<TableCaption class="sr-only">Registered users directory</TableCaption>
		<TableHeader class="sticky top-0 z-10">
			<TableRow class="bg-muted">
				{@render sortHeader("Name", "name")}
				{@render sortHeader("Email", "email")}
				{@render sortHeader("Role", "role")}
				{@render sortHeader("Created", "createdAt", "text-right")}
				<TableHead
					scope="col"
					class="w-12"
				>
					<span class="sr-only">Actions</span>
				</TableHead>
			</TableRow>
		</TableHeader>
		<TableBody>
			{#each users as user (user.id)}
				<TableRow class="bg-alternate-row odd:bg-row">
					<TableCell class="font-medium whitespace-nowrap">
						{user.name}
					</TableCell>
					<TableCell class="whitespace-nowrap text-muted-foreground">
						{user.email}
					</TableCell>
					<TableCell>
						<Badge
							variant={user.role === "admin"
								? "default"
								: "secondary"}
						>
							{user.role}
						</Badge>
					</TableCell>
					<TableCell
						class="text-right whitespace-nowrap text-muted-foreground"
					>
						{new Date(user.createdAt).toLocaleDateString()}
					</TableCell>
					<TableCell class="text-right">
						{@render rowActions(user)}
					</TableCell>
				</TableRow>
			{:else}
				<TableRow>
					<TableCell
						colspan={5}
						class="h-24 text-center text-muted-foreground"
					>
						No users found.
					</TableCell>
				</TableRow>
			{/each}
		</TableBody>
	</Table>
</div>

<OffsetPagination
	{total}
	{offset}
	perPage={PAGE_SIZE}
/>

<script lang="ts">
	import { Badge } from "#lib/components/ui/badge/index.js";
	import * as Pagination from "#lib/components/ui/pagination/index.js";
	import {
		Table,
		TableBody,
		TableCaption,
		TableCell,
		TableHead,
		TableHeader,
		TableRow,
	} from "#lib/components/ui/table/index.js";
	import { listUsers } from "#lib/features/auth/auth.remote.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";

	function navigateToOffset(targetOffset: number, replaceState = false) {
		goto(resolve(`/(main)/admin/users?offset=${targetOffset}`), {
			replaceState,
		});
	}

	let parsed = $derived(
		sanitizeOffsetParam(page.url.searchParams.get("offset")),
	);
	let usersData = $derived(await listUsers({ offset: parsed }));

	let currentPage = $derived(Math.floor(parsed / PAGE_SIZE) + 1);
	let rangeStart = $derived(usersData.total === 0 ? 0 : parsed + 1);
	let rangeEnd = $derived(Math.min(parsed + PAGE_SIZE, usersData.total));

	function handlePageChange(newPage: number) {
		const newOffset = Math.max(0, (newPage - 1) * PAGE_SIZE);
		navigateToOffset(newOffset);
	}

	$effect(() => {
		if (parsed > rangeEnd) {
			const newOffset = Math.max(
				0,
				Math.ceil(usersData.total / PAGE_SIZE) - 1,
			);
			navigateToOffset(newOffset, true);
		}
	});
</script>

<section class="mx-auto flex w-full flex-col gap-4">
	<header class="flex flex-wrap items-center justify-between gap-2">
		<div>
			<h1
				id="users-table-heading"
				class="text-2xl font-semibold tracking-tight"
			>
				Users
			</h1>
			<p class="text-sm text-muted-foreground">
				Manage and browse registered user accounts.
			</p>
		</div>
		<p class="text-sm text-muted-foreground">
			{#if usersData.total === 0}
				0 users
			{:else}
				Showing {rangeStart}–{rangeEnd} of {usersData.total} users
			{/if}
		</p>
	</header>

	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<div
		class="overflow-x-auto rounded-md border border-border bg-card"
		tabindex="0"
		role="region"
		aria-labelledby="users-table-heading"
	>
		<Table>
			<TableCaption class="sr-only">
				Registered users directory
			</TableCaption>
			<TableHeader>
				<TableRow class="bg-muted/50">
					<TableHead scope="col">Name</TableHead>
					<TableHead scope="col">Email</TableHead>
					<TableHead scope="col">Role</TableHead>
					<TableHead
						scope="col"
						class="text-right">Created</TableHead
					>
				</TableRow>
			</TableHeader>
			<TableBody>
				{#each usersData.users as user (user.id)}
					<TableRow>
						<TableCell class="font-medium whitespace-nowrap">
							{user.name}
						</TableCell>
						<TableCell
							class="whitespace-nowrap text-muted-foreground"
						>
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
					</TableRow>
				{:else}
					<TableRow>
						<TableCell
							colspan={4}
							class="h-24 text-center text-muted-foreground"
						>
							No users found.
						</TableCell>
					</TableRow>
				{/each}
			</TableBody>
		</Table>
	</div>

	{#if usersData.total > PAGE_SIZE}
		<Pagination.Root
			count={usersData.total}
			perPage={PAGE_SIZE}
			page={currentPage}
			onPageChange={handlePageChange}
			class="mt-2 flex justify-end"
		>
			{#snippet children({ pages, currentPage: activePage })}
				<Pagination.Content>
					<Pagination.Item>
						<Pagination.Previous />
					</Pagination.Item>
					{#each pages as item (item.key)}
						{#if item.type === "ellipsis"}
							<Pagination.Item>
								<Pagination.Ellipsis />
							</Pagination.Item>
						{:else}
							<Pagination.Item>
								<Pagination.Link
									page={item}
									isActive={activePage === item.value}
								>
									{item.value}
								</Pagination.Link>
							</Pagination.Item>
						{/if}
					{/each}
					<Pagination.Item>
						<Pagination.Next />
					</Pagination.Item>
				</Pagination.Content>
			{/snippet}
		</Pagination.Root>
	{/if}
</section>

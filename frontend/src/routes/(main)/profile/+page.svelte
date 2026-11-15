<script lang="ts">
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import Button, {
		buttonVariants,
	} from "#lib/components/ui/button/button.svelte";
	import DialogClose from "#lib/components/ui/dialog/dialog-close.svelte";
	import {
		Dialog,
		DialogContent,
		DialogDescription,
		DialogHeader,
		DialogTitle,
		DialogTrigger,
	} from "#lib/components/ui/dialog/index.ts";
	import * as Pagination from "#lib/components/ui/pagination/index.js";
	import { TableCell } from "#lib/components/ui/table/index.ts";
	import TableBody from "#lib/components/ui/table/table-body.svelte";
	import TableHead from "#lib/components/ui/table/table-head.svelte";
	import TableHeader from "#lib/components/ui/table/table-header.svelte";
	import TableRow from "#lib/components/ui/table/table-row.svelte";
	import Table from "#lib/components/ui/table/table.svelte";
	import {
		createApiKey,
		deleteApiKey,
		getApiKeys,
		roleHasPermissions,
	} from "#lib/features/auth/auth.remote.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import CheckIcon from "@lucide/svelte/icons/check";
	import CopyIcon from "@lucide/svelte/icons/copy";
	import MailIcon from "@lucide/svelte/icons/mail";
	import PlusIcon from "@lucide/svelte/icons/plus";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import UserShieldIcon from "@lucide/svelte/icons/user-shield";
	import { toast } from "svelte-sonner";

	let parsed = $derived(
		sanitizeOffsetParam(page.url.searchParams.get("offset")),
	);
	let currentPage = $derived(Math.floor(parsed / PAGE_SIZE) + 1);
	let dialogOpen = $state(false);
	let submitError = $state("");
	let createdKey = $state("");
	let copied = $state(false);
	const apiKeys = $derived(await getApiKeys({ offset: parsed }));
	const user = getUserContext();

	let rangeStart = $derived(apiKeys.total === 0 ? 0 : parsed + 1);
	let rangeEnd = $derived(Math.min(parsed + PAGE_SIZE, apiKeys.total));

	function navigateToOffset(targetOffset: number, replaceState = false) {
		goto(resolve(`/(main)/profile?offset=${targetOffset}`), {
			replaceState,
		});
	}

	function handlePageChange(newPage: number) {
		const newOffset = Math.max(0, (newPage - 1) * PAGE_SIZE);
		navigateToOffset(newOffset);
	}

	$effect(() => {
		if (parsed > rangeEnd) {
			const newOffset = Math.max(
				0,
				Math.ceil(apiKeys.total / PAGE_SIZE) - 1,
			);
			navigateToOffset(newOffset, true);
		}
	});
</script>

{#snippet rowEntry(apiKey: (typeof apiKeys.keys)[number])}
	{@const deleteForm = deleteApiKey.for(apiKey.id)}
	<TableRow class="bg-alternate-row odd:bg-row">
		<TableCell class="p-1">{apiKey.name}</TableCell>
		<TableCell class="p-1"
			>{new Date(apiKey.createdAt).toLocaleDateString()}</TableCell
		>
		<TableCell class="w-10 p-1">
			<form
				{...deleteForm.enhance(async ({ submit }) => {
					try {
						const ok = await confirm({
							title: "Delete API key?",
							description: "This action cannot be undone.",
							confirmText: "Delete",
							confirmVariant: "destructive",
						});
						if (ok) {
							const success = await submit();
							if (success) {
								toast.success("API key deleted successfully.");
							} else {
								toast.error("Failed to delete API key.");
							}
						}
					} catch (err) {
						toast.error(
							err instanceof Error
								? err.message
								: "Failed to delete API key.",
						);
					}
				})}
			>
				<input {...deleteForm.fields.id.as("hidden", apiKey.id)} />
				<Button
					size="icon"
					variant="ghostDestructive"
					type="submit"
					aria-label="Delete API Key"
				>
					<Trash2Icon class="size-4" />
				</Button>
			</form>
		</TableCell>
	</TableRow>
{/snippet}

{#snippet createApiKeyForm()}
	{#if createdKey}
		<div class="flex flex-col gap-3">
			<p class="text-sm text-muted-foreground">
				Copy your new API key now. You will not be able to see it again.
			</p>
			<div class="flex items-center gap-2">
				<input
					type="text"
					readonly
					value={createdKey}
					class="w-full rounded border bg-muted px-2 py-1 font-mono text-sm"
				/>
				<Button
					type="button"
					size="sm"
					variant="outline"
					onclick={async () => {
						await navigator.clipboard.writeText(createdKey);
						copied = true;
						toast.success("API key copied to clipboard.");
					}}
				>
					{#if copied}
						<CheckIcon class="size-4" />
					{:else}
						<CopyIcon class="size-4" />
					{/if}
					{copied ? "Copied" : "Copy"}
				</Button>
			</div>
			<div class="flex justify-end">
				<Button
					type="button"
					size="sm"
					variant="listButton"
					onclick={() => {
						dialogOpen = false;
					}}
				>
					Done
				</Button>
			</div>
		</div>
	{:else}
		<form
			{...createApiKey.enhance(async ({ submit }) => {
				submitError = "";
				try {
					await submit();
					if (
						!createApiKey.fields.allIssues()?.length &&
						createApiKey.result?.key
					) {
						createdKey = createApiKey.result.key;
						copied = false;
					}
				} catch (err) {
					submitError =
						err instanceof Error
							? err.message
							: "Failed to create API key.";
				}
			})}
			class="flex flex-col gap-2"
		>
			<input
				{...createApiKey.fields.name.as(
					"text",
					`${user.current.email}-${Date.now()}`,
				)}
				class="p-1"
			/>
			{#each createApiKey.fields.name.issues() as issue, i (i)}
				<p class="text-sm text-destructive">
					{issue.message}
				</p>
			{/each}
			{#each createApiKey.fields.issues() as issue, i (i)}
				<p class="text-sm text-destructive">
					{issue.message}
				</p>
			{/each}
			{#if submitError}
				<p class="text-sm text-destructive">
					{submitError}
				</p>
			{/if}
			<div class="flex justify-end gap-2">
				<DialogClose>Cancel</DialogClose>
				<Button
					type="submit"
					size="sm"
					variant="listButton">Create</Button
				>
			</div>
		</form>
	{/if}
{/snippet}

<section class="mt-4 flex flex-col">
	<h1>Hello, {user.current.name}</h1>
	<p class="inline-flex items-center gap-2 text-muted-foreground">
		<MailIcon class="size-4" /> Email: {user.current.email}
	</p>
	<p class="inline-flex items-center gap-2 text-muted-foreground">
		<UserShieldIcon class="size-4" /> Role: {user.current.role}
	</p>
</section>

{#await roleHasPermissions( { role: user.current.role, permissions: ["apiKey:create"] } )}
	<!-- Loading permission check -->
{:then hasPermission}
	{#if hasPermission}
		<section class="mt-8">
			<header class="mb-2 flex flex-1 items-center justify-between gap-3">
				<h3 class="text-lg font-medium">API Keys</h3>
				<div class="flex items-center justify-end gap-2">
					<Dialog
						bind:open={dialogOpen}
						onOpenChange={(open) => {
							if (open) {
								submitError = "";
								createdKey = "";
								copied = false;
							}
						}}
					>
						<DialogTrigger
							class={buttonVariants({
								variant: "listButton",
								size: "sm",
							})}
						>
							<PlusIcon /> Generate API Key
						</DialogTrigger>
						<DialogContent class="max-w-md">
							<DialogHeader>
								<DialogTitle>Generate API Key</DialogTitle>
								<DialogDescription>
									Please enter a name for your new API key.
								</DialogDescription>
							</DialogHeader>
							{@render createApiKeyForm()}
						</DialogContent>
					</Dialog>
					<p class="flex justify-end text-sm text-muted-foreground">
						{#if apiKeys.total === 0}
							0 users
						{:else}
							Showing {rangeStart}–{rangeEnd} of {apiKeys.total} API
							keys
						{/if}
					</p>
				</div>
			</header>

			<Table class="border border-border">
				<TableHeader>
					<TableRow class="bg-muted">
						<TableHead>API Key Name</TableHead>
						<TableHead>Created At</TableHead>
						<TableHead class="w-10">Actions</TableHead>
					</TableRow>
				</TableHeader>
				<TableBody>
					{#each apiKeys.keys as apiKey, index (index)}
						{@render rowEntry(apiKey)}
					{:else}
						<TableRow>
							<TableCell colspan={3}
								>No API keys available.</TableCell
							>
						</TableRow>
					{/each}
				</TableBody>
			</Table>

			{#if apiKeys.total > PAGE_SIZE}
				<Pagination.Root
					count={apiKeys.total}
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
	{/if}
{/await}

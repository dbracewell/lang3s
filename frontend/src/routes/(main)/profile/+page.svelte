<script lang="ts">
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import FieldIssues from "#lib/components/field-issues.svelte";
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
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
	import Separator from "#lib/components/ui/separator/separator.svelte";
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
	} from "#lib/features/auth/auth.remote.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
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
	let dialogOpen = $state(false);
	let submitError = $state("");
	let createdKey = $state("");
	let copied = $state(false);
	const apiKeys = $derived(await getApiKeys({ offset: parsed }));
	const user = getUserContext();

	let rangeStart = $derived(apiKeys.total === 0 ? 0 : parsed + 1);
	let rangeEnd = $derived(Math.min(parsed + PAGE_SIZE, apiKeys.total));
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
					`${user.current.email}-${Date.now()}`.substring(0, 64),
				)}
				class="p-1"
			/>
			<FieldIssues issues={createApiKey.fields.name.issues()} />
			<FieldIssues issues={createApiKey.fields.issues()} />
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

{#if user.can("apiKey:create")}
	<Separator class="my-4" />
	<ScrollableBox.Container>
		<ScrollableBox.Header>
			<h2 class="text-2xl font-semibold">API Keys</h2>
			<p class="pageSubheading">
				Add, edit, and delete API keys associated with your account.
			</p>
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
						0 API keys
					{:else}
						Showing {rangeStart}–{rangeEnd} of {apiKeys.total}
						API keys
					{/if}
				</p>
			</div>
		</ScrollableBox.Header>
		<Table
			containerClass="scrollable min-h-0 flex-1 overflow-auto rounded-lg border bg-card [scrollbar-gutter:stable]"
			class="border-separate border-spacing-0"
		>
			<TableHeader class="sticky top-0 z-10">
				<TableRow class="bg-muted">
					<TableHead>API Key Name</TableHead>
					<TableHead>Created At</TableHead>
					<TableHead class="w-10">Actions</TableHead>
				</TableRow>
			</TableHeader>
			<TableBody>
				{#each apiKeys.keys as apiKey (apiKey.id)}
					{@render rowEntry(apiKey)}
				{:else}
					<TableRow>
						<TableCell
							colspan={3}
							class="p-4 text-center text-sm text-muted-foreground"
							>No API keys available.</TableCell
						>
					</TableRow>
				{/each}
			</TableBody>
		</Table>
		<OffsetPagination
			total={apiKeys.total}
			offset={parsed}
			perPage={PAGE_SIZE}
		/>
	</ScrollableBox.Container>
{/if}

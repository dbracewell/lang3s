<script lang="ts">
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import { Badge } from "#lib/components/ui/badge/index.js";
	import { Button } from "#lib/components/ui/button/index.js";
	import {
		Dialog,
		DialogContent,
		DialogDescription,
		DialogFooter,
		DialogHeader,
		DialogTitle,
		DialogTrigger,
	} from "#lib/components/ui/dialog/index.js";
	import { Input } from "#lib/components/ui/input/index.js";
	import { Label } from "#lib/components/ui/label/index.js";
	import * as Pagination from "#lib/components/ui/pagination/index.js";
	import { Spinner } from "#lib/components/ui/spinner/index.js";
	import {
		Table,
		TableBody,
		TableCaption,
		TableCell,
		TableHead,
		TableHeader,
		TableRow,
	} from "#lib/components/ui/table/index.js";
	import {
		createUser,
		deleteUser,
		listUsers,
	} from "#lib/features/auth/auth.remote.ts";
	import { UserRoles } from "#lib/features/auth/permissions.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import { PlusIcon } from "@lucide/svelte";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import { toast } from "svelte-sonner";

	const currentUser = getUserContext();

	let createOpen = $state(false);

	const PASSWORD_LENGTH = 16;
	const PASSWORD_CHARS =
		"ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*";

	function generatePassword(): string {
		const values = new Uint32Array(PASSWORD_LENGTH);
		crypto.getRandomValues(values);
		return Array.from(
			values,
			(v) => PASSWORD_CHARS[v % PASSWORD_CHARS.length],
		).join("");
	}

	function resetCreateForm() {
		createUser.fields.set({
			name: "",
			email: "",
			password: generatePassword(),
			role: "user",
		});
	}

	$effect(() => {
		if (createOpen) resetCreateForm();
	});

	async function copyPassword() {
		try {
			await navigator.clipboard.writeText(
				createUser.fields.password.value() ?? "",
			);
			toast.success("Password copied to clipboard");
		} catch {
			toast.error("Could not copy password");
		}
	}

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

{#snippet createUserDialog()}
	<Dialog bind:open={createOpen}>
		<DialogTrigger>
			{#snippet child({ props })}
				<Button
					{...props}
					variant="listButton"
				>
					<PlusIcon /> Create user
				</Button>
			{/snippet}
		</DialogTrigger>
		<DialogContent>
			<DialogHeader>
				<DialogTitle>Create user</DialogTitle>
				<DialogDescription>
					Add a new account. Share the password with the user
					securely; it won't be shown again.
				</DialogDescription>
			</DialogHeader>
			<form
				{...createUser.enhance(async ({ submit }) => {
					try {
						if (await submit()) {
							toast.success("User created");
							createOpen = false;
						}
					} catch {
						toast.error("Failed to create user");
					}
				})}
				class="space-y-4"
			>
				<div class="space-y-2">
					<Label for="create-name">Name</Label>
					<Input
						id="create-name"
						{...createUser.fields.name.as("text")}
					/>
					{#each createUser.fields.name.issues() as issue, i (i)}
						<p class="text-sm text-destructive">
							{issue.message}
						</p>
					{/each}
				</div>
				<div class="space-y-2">
					<Label for="create-email">Email</Label>
					<Input
						id="create-email"
						{...createUser.fields.email.as("email")}
					/>
					{#each createUser.fields.email.issues() as issue, i (i)}
						<p class="text-sm text-destructive">
							{issue.message}
						</p>
					{/each}
				</div>
				<div class="space-y-2">
					<Label for="create-password">Password</Label>
					<div class="flex gap-2">
						<Input
							id="create-password"
							class="font-mono"
							{...createUser.fields.password.as("text")}
						/>
						<Button
							type="button"
							variant="outline"
							onclick={() =>
								createUser.fields.password.set(
									generatePassword(),
								)}
						>
							Generate
						</Button>
						<Button
							type="button"
							variant="outline"
							onclick={copyPassword}
						>
							Copy
						</Button>
					</div>
					{#each createUser.fields.password.issues() as issue, i (i)}
						<p class="text-sm text-destructive">
							{issue.message}
						</p>
					{/each}
				</div>
				<div class="space-y-2">
					<Label for="create-role">Role</Label>
					<select
						id="create-role"
						class="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
						{...createUser.fields.role.as("select")}
					>
						{#each UserRoles as role (role)}
							<option value={role}>{role}</option>
						{/each}
					</select>
					{#each createUser.fields.role.issues() as issue, i (i)}
						<p class="text-sm text-destructive">
							{issue.message}
						</p>
					{/each}
				</div>
				{#each createUser.fields.allIssues() as issue, i (i)}
					<p class="text-sm text-destructive">
						{issue.message}
					</p>
				{/each}
				<DialogFooter>
					<Button
						type="button"
						variant="outline"
						onclick={() => (createOpen = false)}
					>
						Cancel
					</Button>
					<Button
						type="submit"
						disabled={createUser.pending > 0}
					>
						{#if createUser.pending > 0}
							<Spinner />
						{/if}
						Create
					</Button>
				</DialogFooter>
			</form>
		</DialogContent>
	</Dialog>
{/snippet}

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
		<div class="flex items-center gap-4">
			{@render createUserDialog()}
			<p class="text-sm text-muted-foreground">
				{#if usersData.total === 0}
					0 users
				{:else}
					Showing {rangeStart}–{rangeEnd} of {usersData.total} users
				{/if}
			</p>
		</div>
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
					<TableHead
						scope="col"
						class="w-12"
					>
						<span class="sr-only">Actions</span>
					</TableHead>
				</TableRow>
			</TableHeader>
			<TableBody>
				{#each usersData.users as user (user.id)}
					<TableRow class="bg-alternate-row odd:bg-row">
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
						<TableCell class="text-right">
							{#if user.id !== currentUser.current.id}
								{@const deleteForm = deleteUser.for(user.id)}
								<form
									{...deleteForm.enhance(
										async ({ submit }) => {
											await confirm({
												title: `Delete ${user.name}?`,
												description: `This permanently deletes ${user.email}. This cannot be undone.`,
												confirmText: "Delete",
												confirmVariant: "destructive",
												onConfirm: async () => {
													await submit();
													toast.success(
														"User deleted",
													);
												},
											}).catch(() =>
												toast.error(
													"Failed to delete user",
												),
											);
										},
									)}
								>
									<input
										{...deleteForm.fields.id.as(
											"hidden",
											user.id,
										)}
									/>
									<Button
										type="submit"
										variant="ghostDestructive"
										size="icon"
										aria-label={`Delete ${user.name}`}
									>
										<Trash2Icon />
									</Button>
								</form>
							{/if}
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

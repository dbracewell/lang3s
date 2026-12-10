<script lang="ts">
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import FieldIssues from "#lib/components/field-issues.svelte";
	import { Button } from "#lib/components/ui/button/index.ts";
	import {
		Dialog,
		DialogContent,
		DialogDescription,
		DialogFooter,
		DialogHeader,
		DialogTitle,
		DialogTrigger,
	} from "#lib/components/ui/dialog/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		createUser,
		deleteUser,
		listUsers,
	} from "#lib/features/auth/auth.remote.ts";
	import UsersTable from "#lib/features/auth/components/users-table.svelte";
	import { UserRoles } from "#lib/features/auth/permissions.ts";
	import { parseUserSort } from "#lib/features/auth/schemas.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import { page } from "$app/state";
	import PlusIcon from "@lucide/svelte/icons/plus";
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

	let parsed = $derived(
		sanitizeOffsetParam(page.url.searchParams.get("offset")),
	);
	let sort = $derived(parseUserSort(page.url.searchParams));
	let usersData = $derived(
		await listUsers({
			offset: parsed,
			sortBy: sort.sortBy,
			sortDirection: sort.sortDirection,
		}),
	);
	type ListedUser = (typeof usersData.users)[number];

	let rangeStart = $derived(usersData.total === 0 ? 0 : parsed + 1);
	let rangeEnd = $derived(Math.min(parsed + PAGE_SIZE, usersData.total));
</script>

{#snippet deleteUserAction(user: ListedUser)}
	{#if user.id !== currentUser.current.id}
		{@const deleteForm = deleteUser.for(user.id)}
		<form
			{...deleteForm.enhance(async ({ submit }) => {
				await confirm({
					title: `Delete ${user.name}?`,
					description: `This permanently deletes ${user.email}. This cannot be undone.`,
					confirmText: "Delete",
					confirmVariant: "destructive",
					onConfirm: async () => {
						if (await submit()) {
							toast.success("User deleted");
						} else {
							toast.error("Failed to delete user");
						}
					},
				}).catch(() => toast.error("Failed to delete user"));
			})}
		>
			<input {...deleteForm.fields.id.as("hidden", user.id)} />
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
{/snippet}

{#snippet createUserDialog()}
	<Dialog
		bind:open={createOpen}
		onOpenChange={(open) => {
			if (open) resetCreateForm();
		}}
	>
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
					<FieldIssues issues={createUser.fields.name.issues()} />
				</div>
				<div class="space-y-2">
					<Label for="create-email">Email</Label>
					<Input
						id="create-email"
						{...createUser.fields.email.as("email")}
					/>
					<FieldIssues issues={createUser.fields.email.issues()} />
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
					<FieldIssues issues={createUser.fields.password.issues()} />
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
					<FieldIssues issues={createUser.fields.role.issues()} />
				</div>
				<FieldIssues issues={createUser.fields.allIssues()} />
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

<section class="mx-auto flex min-h-0 w-full flex-1 flex-col gap-4">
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

	<UsersTable
		users={usersData.users}
		total={usersData.total}
		offset={parsed}
		sortBy={sort.sortBy}
		sortDirection={sort.sortDirection}
		rowActions={deleteUserAction}
	/>
</section>

<script lang="ts">
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import logo from "#lib/assets/image.png";
	import NavbarMenu from "#lib/components/navbar-menu.svelte";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { getNavigationContext } from "#lib/features/common/navigation-context.ts";
	import LogoutIcon from "@lucide/svelte/icons/log-out";
	import UserIcon from "@lucide/svelte/icons/user";
	import * as Avatar from "#lib/components/ui/avatar/index.js";
	import MoonIcon from "@lucide/svelte/icons/moon";
	import SunIcon from "@lucide/svelte/icons/sun";
	import {
		DropdownMenu,
		DropdownMenuContent,
		DropdownMenuGroup,
		DropdownMenuTrigger,
	} from "#lib/components/ui/dropdown-menu/index.ts";
	import DropdownMenuItem from "#lib/components/ui/dropdown-menu/dropdown-menu-item.svelte";
	import { setMode } from "mode-watcher";
	import DropdownMenuSeparator from "#lib/components/ui/dropdown-menu/dropdown-menu-separator.svelte";
	import { logout } from "#lib/features/auth/auth.remote.ts";

	const user = getUserContext(); // access user.current
	const navigation = getNavigationContext();
	async function handleSignOut() {
		await logout();
		await goto(resolve("/auth"), { invalidateAll: true });
	}
</script>

<nav class="flex items-center justify-between gap-1 px-1 py-1">
	<div class="flex flex-1 items-center gap-2">
		<a
			href={resolve("/(main)")}
			class="group flex items-center gap-2 rounded border border-transparent px-2 py-1 transition-all hover:border-dodger-blue-700 hover:bg-dodger-blue-500 hover:text-white hover:inset-shadow-sm hover:inset-shadow-blue-300"
		>
			<div class="flex items-center gap-2 font-bold select-none">
				<img
					src={logo}
					alt="Lang3s logo"
					class="h-6 w-auto dark:invert"
				/> Lang3s
			</div>
		</a>

		<div class="flex items-center gap-1">
			{#each navigation.current as section (section.title)}
				<NavbarMenu {section} />
			{/each}
		</div>
	</div>

	<DropdownMenu>
		<DropdownMenuTrigger>
			<Avatar.Root>
				<Avatar.Image
					src={user.current.image}
					alt={user.current.name}
				/>
				<Avatar.Fallback>{user.current.name.charAt(0)}</Avatar.Fallback>
			</Avatar.Root>
		</DropdownMenuTrigger>
		<DropdownMenuContent
			align="end"
			class="w-fit"
		>
			<DropdownMenuItem>
				{#snippet child({ props })}
					<a
						href={resolve("/(main)/profile")}
						class="flex items-center gap-2"
						{...props}
					>
						<UserIcon class="size-4" /> Profile
					</a>
				{/snippet}
			</DropdownMenuItem>
			<DropdownMenuSeparator />
			<DropdownMenuGroup>
				<div
					class="my-2 mb-1 flex w-full items-center justify-center rounded-full"
				>
					<button
						type="button"
						class="flex w-1/2 items-center justify-center rounded-full rounded-r-none border border-r-0 bg-accent p-1 px-2 text-accent-foreground dark:cursor-pointer dark:bg-transparent dark:hover:bg-accent/50"
						onclick={() => {
							setMode("light");
						}}
					>
						<SunIcon class="size-4" />
					</button>
					<button
						type="button"
						class="flex w-1/2 cursor-pointer items-center justify-center rounded-full rounded-l-none border border-l-0 bg-transparent p-1 px-2 transition-all hover:bg-accent/50 dark:cursor-default dark:bg-accent"
						onclick={() => {
							setMode("dark");
						}}
					>
						<MoonIcon class="size-4" />
					</button>
				</div>
			</DropdownMenuGroup>
			<DropdownMenuSeparator />
			<DropdownMenuItem onclick={handleSignOut}>
				<LogoutIcon /> Sign Out
			</DropdownMenuItem>
		</DropdownMenuContent>
	</DropdownMenu>
</nav>

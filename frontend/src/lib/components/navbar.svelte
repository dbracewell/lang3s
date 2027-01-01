<script lang="ts">
	import logo from "#lib/assets/image.png";
	import NavbarMenu from "#lib/components/navbar-menu.svelte";
	import * as Avatar from "#lib/components/ui/avatar/index.ts";
	import DropdownMenuItem from "#lib/components/ui/dropdown-menu/dropdown-menu-item.svelte";
	import DropdownMenuSeparator from "#lib/components/ui/dropdown-menu/dropdown-menu-separator.svelte";
	import {
		DropdownMenu,
		DropdownMenuContent,
		DropdownMenuGroup,
		DropdownMenuTrigger,
	} from "#lib/components/ui/dropdown-menu/index.ts";
	import { logout } from "#lib/features/auth/auth.remote.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { appEventStream } from "#lib/features/common/events/index.ts";
	import { getNavigationContext } from "#lib/features/common/navigation-context.ts";
	import { SearchBox } from "#lib/features/search/index.ts";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import LogoutIcon from "@lucide/svelte/icons/log-out";
	import MoonIcon from "@lucide/svelte/icons/moon";
	import SunIcon from "@lucide/svelte/icons/sun";
	import UserIcon from "@lucide/svelte/icons/user";
	import { setMode } from "mode-watcher";

	const user = getUserContext(); // access user.current
	const navigation = getNavigationContext();
	async function handleSignOut() {
		// Close the shared event stream for every tab before the session ends.
		appEventStream.signOut();
		await logout();
		await goto(resolve("/(public)/auth"), { invalidateAll: true });
	}
</script>

<!-- On narrow screens the search box moves to a row of its own. -->
<nav
	class="flex flex-wrap items-center justify-between gap-1 px-1 py-1 md:flex-nowrap"
>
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

	<SearchBox
		class="order-last w-full md:order-none md:mx-2 md:w-64 md:min-w-32 lg:w-96"
	/>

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
			<DropdownMenuItem onclick={handleSignOut}>
				<LogoutIcon /> Sign Out
			</DropdownMenuItem>
			<DropdownMenuSeparator />
			<DropdownMenuGroup>
				<div
					class="my-2 mb-1 flex w-full items-center justify-center gap-1"
				>
					<button
						aria-label="Set light mode"
						type="button"
						class="flex w-1/2 items-center justify-center rounded-full border-r-0 bg-accent p-1 text-accent-foreground dark:cursor-pointer dark:bg-transparent dark:hover:bg-accent/50"
						onclick={() => {
							setMode("light");
						}}
					>
						<SunIcon class="size-4" />
					</button>
					<button
						aria-label="Set dark mode"
						type="button"
						class="flex w-1/2 cursor-pointer items-center justify-center rounded-full bg-transparent p-1 transition-all hover:bg-accent/50 dark:cursor-default dark:bg-accent"
						onclick={() => {
							setMode("dark");
						}}
					>
						<MoonIcon class="size-4" />
					</button>
				</div>
			</DropdownMenuGroup>
		</DropdownMenuContent>
	</DropdownMenu>
</nav>

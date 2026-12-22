<script lang="ts">
	import { page } from "$app/state";
	import { Button } from "#lib/components/ui/button/index.ts";
	import {
		DropdownMenu,
		DropdownMenuContent,
		DropdownMenuItem,
		DropdownMenuSeparator,
		DropdownMenuTrigger,
	} from "#lib/components/ui/dropdown-menu/index.ts";
	import type { NavigationGroup } from "#lib/features/common/navigation.ts";
	import { cn } from "#lib/utils.ts";
	import BinocularsIcon from "@lucide/svelte/icons/binoculars";
	import ChartAreaIcon from "@lucide/svelte/icons/chart-area";
	import UserCircleIcon from "@lucide/svelte/icons/circle-user";
	import CogIcon from "@lucide/svelte/icons/cog";
	import DatabaseIcon from "@lucide/svelte/icons/database";
	import FileIcon from "@lucide/svelte/icons/file";
	import FileBracesCornerIcon from "@lucide/svelte/icons/file-braces-corner";
	import HammerIcon from "@lucide/svelte/icons/hammer";
	import HardHatIcon from "@lucide/svelte/icons/hard-hat";
	import HatGlassesIcon from "@lucide/svelte/icons/hat-glasses";
	import NetworkIcon from "@lucide/svelte/icons/network";
	import NotebookPenIcon from "@lucide/svelte/icons/notebook-pen";
	import ShieldIcon from "@lucide/svelte/icons/shield";
	import UsersRoundIcon from "@lucide/svelte/icons/users-round";
	import type { Component } from "svelte";

	const ICONS: Record<string, Component<{ class?: string }>> = {
		BinocularsIcon,
		ChartAreaIcon,
		CogIcon,
		DatabaseIcon,
		FileBracesCornerIcon,
		FileIcon,
		HammerIcon,
		HardHatIcon,
		HatGlassesIcon,
		NetworkIcon,
		NotebookPenIcon,
		ShieldIcon,
		UserCircleIcon,
		UsersRoundIcon,
	};

	let { section }: { section: NavigationGroup } = $props();

	const pathname = $derived(page.url.pathname);
	const SectionIcon = $derived(ICONS[section.icon]);
</script>

<DropdownMenu>
	<DropdownMenuTrigger>
		{#snippet child({ props })}
			<Button
				{...props}
				variant="ghost"
				size="sm"
				class="group hover:bg-dodger-blue-500 hover:text-white   dark:hover:bg-dodger-blue-500 dark:hover:text-white"
			>
				{#if SectionIcon}
					<SectionIcon />
				{/if}
				{section.title}
			</Button>
		{/snippet}
	</DropdownMenuTrigger>
	<DropdownMenuContent
		align="center"
		class="group w-fit"
	>
		<div class="dropdown-arrow"></div>
		{#each section.links as link, i (i)}
			{#if link.separator}
				<DropdownMenuSeparator />
			{:else}
				{@const isActive = link.exact
					? pathname === link.href
					: pathname.startsWith(link.href)}
				{@const LinkIcon = ICONS[link.icon]}
				<DropdownMenuItem
					class={cn(
						isActive &&
							"bg-dodger-blue-500 text-white focus:bg-dodger-blue-500/80 focus:text-white",
					)}
				>
					{#snippet child({ props })}
						<a
							{...props}
							href={link.href}
							class={cn(
								props.class as string | undefined,
								"flex w-full cursor-pointer items-center gap-2 text-nowrap",
							)}
						>
							{#if LinkIcon}
								<LinkIcon />
							{/if}
							{link.title}
						</a>
					{/snippet}
				</DropdownMenuItem>
			{/if}
		{/each}
	</DropdownMenuContent>
</DropdownMenu>

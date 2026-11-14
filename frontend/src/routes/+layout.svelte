<script lang="ts">
	import "./layout.css";
	import favicon from "#lib/assets/favicon.svg";
	import type { LayoutProps } from "./$types";
	import { ModeWatcher } from "mode-watcher";
	import TooltipProvider from "#lib/components/ui/tooltip/tooltip-provider.svelte";
	import { Toaster } from "#lib/components/ui/sonner/index.ts";
	import { ConfirmationDialog } from "#lib/components/confirmation-dialog/index.ts";
	let { children }: LayoutProps = $props();
</script>

<svelte:head>
	<link
		rel="icon"
		href={favicon}
	/>
</svelte:head>
<ModeWatcher />

<TooltipProvider>
	<Toaster
		position="top-center"
		richColors
		closeButton
		visibleToasts={3}
	/>
	<ConfirmationDialog />
	<div class="flex h-screen w-screen flex-col overflow-hidden">
		{@render children()}
	</div>
</TooltipProvider>

<script lang="ts">
	import favicon from "#lib/assets/favicon.svg";
	import { ConfirmationDialog } from "#lib/components/confirmation-dialog/index.ts";
	import { Toaster } from "#lib/components/ui/sonner/index.ts";
	import TooltipProvider from "#lib/components/ui/tooltip/tooltip-provider.svelte";
	import { browser } from "$app/env";
	import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
	import { ModeWatcher } from "mode-watcher";
	import type { LayoutProps } from "./$types";
	import "./layout.css";

	// Queries aren't dehydrated into the SSR payload, and the API client needs a
	// browser-side auth token, so only run them in the browser.
	const queryClient = new QueryClient({
		defaultOptions: { queries: { enabled: browser } },
	});
	let { children }: LayoutProps = $props();
</script>

<svelte:head>
	<link
		rel="icon"
		href={favicon}
	/>
</svelte:head>
<ModeWatcher />

<QueryClientProvider client={queryClient}>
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
</QueryClientProvider>

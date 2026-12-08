<script lang="ts">
	import Navbar from "#lib/components/navbar.svelte";
	import type { CurrentUser } from "#lib/features/auth/user-context.ts";
	import { setUserContext } from "#lib/features/auth/user-context.ts";
	import { appEventStream } from "#lib/features/common/events/index.ts";
	import { setNavigationContext } from "#lib/features/common/navigation-context.ts";
	import type { LayoutProps } from "./$types";
	let { children, data }: LayoutProps = $props();

	setUserContext(
		() => data.user as CurrentUser,
		() => data.permissions,
	);
	setNavigationContext(() => data.navigation);

	// The shared event stream only connects for a signed-in user, and follows user switches.
	$effect(() => {
		appEventStream.signIn(data.user.id);
	});
</script>

<div class="flex min-h-0 flex-1 flex-col bg-sidebar p-1.5">
	<Navbar />
	<main
		class="flex min-h-0 flex-1 flex-col overflow-hidden rounded-lg border bg-background p-4 inset-shadow-xs inset-shadow-insert-shadow-border"
	>
		{@render children()}
	</main>
</div>

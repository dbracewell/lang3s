<script lang="ts">
	import logo from "#lib/assets/image.png";
	import type { LayoutProps } from "./$types";

	let { children }: LayoutProps = $props();
</script>

<div class="grid min-h-dvh grid-cols-1 md:grid-cols-[37.5%_62.5%]">
	<aside
		class="brand-panel flex flex-col items-center justify-center px-8 py-12"
	>
		<div class="flex flex-col items-center gap-4">
			<img
				src={logo}
				alt="Lang3s logo"
				class="h-28 w-auto brightness-0 invert select-none"
			/>
			<span class="text-4xl font-bold tracking-tight text-white"
				>Lang3s</span
			>
		</div>
	</aside>

	<main class="flex items-center justify-center px-6 py-12">
		{@render children()}
	</main>
</div>

<style>
	.brand-panel {
		background: radial-gradient(circle at 50% 50%, #1a2744 0%, #11192c 75%);
	}
</style>

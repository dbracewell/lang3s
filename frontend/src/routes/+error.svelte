<script lang="ts">
	import { page } from "$app/state";
</script>

<div
	class="mx-auto flex h-full w-full max-w-3xl flex-col justify-center gap-4 p-6"
>
	<div class="rounded-lg border border-destructive/50 bg-destructive/10 p-6">
		<h1 class="text-2xl font-bold text-destructive">
			{page.status}: {page.error?.message ?? "Unexpected Error"}
		</h1>
		{#if page.error?.stack}
			<pre
				class="mt-4 overflow-x-auto rounded bg-background/80 p-3 font-mono text-xs text-foreground">{page
					.error.stack}</pre>
		{/if}
	</div>
</div>

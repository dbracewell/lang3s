<script lang="ts">
	let {
		issues,
		id,
	}: {
		/** Validation issues, e.g. from `form.fields.email.issues()`. */
		issues: { message: string }[] | undefined;
		/** Optional id so inputs can reference it via `aria-describedby`. */
		id?: string;
	} = $props();
</script>

{#if issues?.length}
	<div
		{id}
		class="space-y-1"
		role="alert"
	>
		{#each issues as issue, i (i)}
			<p class="text-sm text-destructive">{issue.message}</p>
		{/each}
	</div>
{/if}

<script lang="ts">
	let { count }: { count: number } = $props();
</script>

<p class="text-sm text-muted-foreground">
	{count.toLocaleString()}
	{count === 1 ? "document" : "documents"}
</p>

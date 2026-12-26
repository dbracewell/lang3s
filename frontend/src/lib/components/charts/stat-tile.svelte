<script lang="ts">
	import * as Card from "#lib/components/ui/card/index.ts";
	import { cn } from "#lib/utils.ts";

	type Props = {
		label: string;
		value: number;
		secondary?: string;
		/** Turns the whole tile into one link. */
		href?: string;
	};

	let { label, value, secondary, href }: Props = $props();
</script>

{#snippet tile()}
	<Card.Root class={cn("h-full", href && "transition-colors hover:bg-muted")}>
		<Card.Header>
			<Card.Description class="wrap-anywhere">{label}</Card.Description>
			<Card.Title
				class="text-xl font-semibold wrap-anywhere tabular-nums @[8rem]/card-header:text-2xl"
			>
				{value.toLocaleString()}
			</Card.Title>
			{#if secondary}
				<p class="text-xs wrap-anywhere text-muted-foreground">
					{secondary}
				</p>
			{/if}
		</Card.Header>
	</Card.Root>
{/snippet}

{#if href}
	<!-- eslint-disable svelte/no-navigation-without-resolve -- callers resolve the href -->
	<a
		{href}
		class="block h-full rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-ring"
	>
		{@render tile()}
	</a>
	<!-- eslint-enable svelte/no-navigation-without-resolve -->
{:else}
	{@render tile()}
{/if}

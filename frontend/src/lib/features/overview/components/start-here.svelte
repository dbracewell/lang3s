<script lang="ts">
	import * as Card from "#lib/components/ui/card/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import type { StartingPoint } from "#lib/features/overview/overview.ts";

	type Props = {
		/** One entry per suggestion, in order. One without a `point` is only shown while loading. */
		suggestions: {
			id: StartingPoint["id"];
			point?: StartingPoint;
			loading: boolean;
		}[];
	};

	let { suggestions }: Props = $props();

	const shown = $derived(
		suggestions.filter(({ point, loading }) => point || loading),
	);
	const busy = $derived(shown.some(({ loading }) => loading));
</script>

{#if shown.length > 0}
	<Card.Root>
		<Card.Header>
			<Card.Title>Start here</Card.Title>
		</Card.Header>
		<Card.Content aria-busy={busy}>
			{#if busy}
				<!-- Outside the list, which may only hold list items. -->
				<span
					role="status"
					class="sr-only">Loading</span
				>
			{/if}
			<ul
				role="list"
				aria-label="Start here"
				class="flex flex-col gap-1"
			>
				{#each shown as { id, point } (id)}
					{#if point}
						<li>
							<!-- eslint-disable svelte/no-navigation-without-resolve -- callers resolve the href -->
							<a
								href={point.href}
								class="-mx-1 block w-fit rounded-md px-1 py-0.5 wrap-anywhere underline decoration-primary underline-offset-4 outline-none hover:decoration-2 focus-visible:ring-2 focus-visible:ring-ring"
							>
								{point.text}
							</a>
							<!-- eslint-enable svelte/no-navigation-without-resolve -->
						</li>
					{:else}
						<!-- As tall as a suggestion of one line. -->
						<li aria-hidden="true">
							<Skeleton class="h-6 w-4/5" />
						</li>
					{/if}
				{/each}
			</ul>
		</Card.Content>
	</Card.Root>
{/if}

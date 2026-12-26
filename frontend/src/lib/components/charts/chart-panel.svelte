<script lang="ts">
	import type { Snippet } from "svelte";
	import CircleAlertIcon from "@lucide/svelte/icons/circle-alert";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Card from "#lib/components/ui/card/index.ts";
	import * as Empty from "#lib/components/ui/empty/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";

	type Props = {
		title: string;
		description?: string;
		status: "loading" | "empty" | "error" | "ready";
		emptyMessage?: string;
		errorMessage?: string;
		/** Shows a Retry button in the error state. */
		onRetry?: () => void;
		/** The chart, shown when `status` is `ready`. */
		children: Snippet;
	};

	let {
		title,
		description,
		status,
		emptyMessage = "There is nothing to show yet.",
		errorMessage = "This chart could not be loaded.",
		onRetry,
		children,
	}: Props = $props();
</script>

<Card.Root>
	<Card.Header>
		<Card.Title class="wrap-anywhere">{title}</Card.Title>
		{#if description}
			<Card.Description class="wrap-anywhere">
				{description}
			</Card.Description>
		{/if}
	</Card.Header>
	<Card.Content aria-busy={status === "loading"}>
		{#if status === "loading"}
			<div
				role="status"
				class="flex flex-col gap-3"
			>
				<span class="sr-only">Loading</span>
				<Skeleton class="h-6 w-full" />
				<Skeleton class="h-6 w-4/5" />
				<Skeleton class="h-6 w-3/5" />
				<Skeleton class="h-6 w-2/5" />
			</div>
		{:else if status === "empty"}
			<Empty.Root>
				<Empty.Header>
					<Empty.Description class="wrap-anywhere"
						>{emptyMessage}</Empty.Description
					>
				</Empty.Header>
			</Empty.Root>
		{:else if status === "error"}
			<Alert.Root variant="destructive">
				<CircleAlertIcon />
				<Alert.Description class="wrap-anywhere"
					>{errorMessage}</Alert.Description
				>
				{#if onRetry}
					<Alert.Action>
						<Button
							variant="outline"
							size="xs"
							onclick={() => onRetry()}
						>
							Retry
						</Button>
					</Alert.Action>
				{/if}
			</Alert.Root>
		{:else}
			{@render children()}
		{/if}
	</Card.Content>
</Card.Root>

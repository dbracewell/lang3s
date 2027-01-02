<script
	lang="ts"
	module
>
	/** A criterion as the list shows it. */
	export type CriterionItem = {
		key: string;
		kind: string;
		name: string;
		required: boolean;
		notFound: boolean;
		error: string | undefined;
	};
</script>

<script lang="ts">
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import XIcon from "@lucide/svelte/icons/x";

	interface Props {
		items: CriterionItem[];
		onRequire: (position: number, required: boolean) => void;
		onRemove: (position: number) => void;
		onRemoveAll: () => void;
	}

	let { items, onRequire, onRemove, onRemoveAll }: Props = $props();

	let list: HTMLUListElement;

	/** Moves the focus to the criterion at `position`, or to the last one. */
	export function focus(position: number) {
		const buttons =
			list.querySelectorAll<HTMLButtonElement>("[data-remove]");
		buttons[Math.min(position, buttons.length - 1)]?.focus();
	}
</script>

<div class="flex shrink-0 flex-col gap-2">
	<!-- Scrolls, so that a long list leaves space for the results. -->
	<ul
		bind:this={list}
		aria-label="Search criteria"
		class="flex max-h-[25vh] flex-wrap gap-2 overflow-y-auto"
	>
		{#each items as item, position (item.key)}
			<li class="max-w-full rounded-lg border px-2 py-1 text-sm">
				<div class="flex items-center gap-2">
					<!-- Wraps, so that a long kind leaves space for the name. -->
					<div
						class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1"
					>
						<Badge
							variant="outline"
							class="max-w-full shrink"
						>
							<span class="truncate">{item.kind}</span>
						</Badge>
						<span
							class="line-clamp-2 min-w-0 wrap-anywhere"
							title={item.name}
						>
							{item.name}
						</span>
						{#if item.notFound}
							<Badge variant="destructive">Not found</Badge>
						{/if}
					</div>
					<Label class="shrink-0 gap-1 font-normal">
						<Checkbox
							aria-label={`Required: ${item.kind} ${item.name}`}
							bind:checked={
								() => item.required,
								(required) => onRequire(position, required)
							}
						/>
						Required
					</Label>
					<Button
						type="button"
						variant="ghost"
						size="icon-xs"
						aria-label={`Remove ${item.kind} ${item.name}`}
						data-remove
						onclick={() => onRemove(position)}
					>
						<XIcon />
					</Button>
				</div>
				{#if item.error !== undefined}
					<p
						role="alert"
						class="wrap-anywhere text-destructive"
					>
						{item.error}
					</p>
				{/if}
			</li>
		{/each}
	</ul>
	<div class="flex flex-wrap items-center gap-2">
		<p class="text-sm text-muted-foreground">
			Documents must match all required criteria, and the others then only
			affect the order. If none are required, documents match at least
			one.
		</p>
		<Button
			type="button"
			variant="outline"
			size="xs"
			onclick={onRemoveAll}
		>
			Remove all
		</Button>
	</div>
</div>

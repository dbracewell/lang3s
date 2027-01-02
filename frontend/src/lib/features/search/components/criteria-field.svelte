<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		searchKbEntitiesOptions,
		searchTopicsOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import * as InputGroup from "#lib/components/ui/input-group/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import {
		MAX_SEARCH_CRITERIA,
		MAX_SEARCH_QUERY_LENGTH,
		searchQuerySchema,
		type SearchCriterion,
	} from "#lib/features/search/schemas.ts";
	import { browser } from "$app/env";
	import PlusIcon from "@lucide/svelte/icons/plus";
	import { createQuery } from "@tanstack/svelte-query";
	import { Combobox } from "bits-ui";

	interface Props {
		/** Whether no more criteria can be added. */
		full: boolean;
		onAdd: (criterion: SearchCriterion) => void;
	}

	let { full, onAdd }: Props = $props();

	const PAUSE_MS = 300;
	const SUGGESTIONS_PER_KIND = 5;
	const uid = $props.id();

	let input = $state<HTMLElement | null>(null);
	let text = $state("");
	/** The text after the last pause in typing. */
	let settledText = $state("");
	let open = $state(false);

	const q = $derived(text.trim());
	const tooLong = $derived(!searchQuerySchema.safeParse(q).success);
	const settled = $derived(settledText === q);

	$effect(() => {
		const next = q;
		const timer = setTimeout(() => (settledText = next), PAUSE_MS);
		return () => clearTimeout(timer);
	});

	const request = $derived({
		client,
		query: {
			q: settledText,
			mode: "keyword" as const,
			limit: SUGGESTIONS_PER_KIND,
		},
	});
	const settings = $derived({
		enabled: browser && settled && q !== "" && !tooLong,
		retry: false,
		staleTime: 60_000,
		refetchOnWindowFocus: false,
	});
	const topics = createQuery(() => ({
		...searchTopicsOptions(request),
		...settings,
	}));
	const entities = createQuery(() => ({
		...searchKbEntitiesOptions(request),
		...settings,
	}));

	type Option = {
		key: string;
		criterion: SearchCriterion;
		name: string;
		kind?: string;
		entityType?: string;
	};
	// The text comes first, so that suggestions that arrive do not move it. Its key does not depend on what is typed,
	// so that it stays the active option while the user types.
	const TEXT_KEY = "text";
	const options = $derived<Option[]>([
		{
			key: TEXT_KEY,
			criterion: { type: "text", q, required: false },
			name: `Add "${q}" as text`,
		},
		...((settled && topics.data?.items) || []).map(({ name }) => ({
			key: `topic:${name}`,
			criterion: { type: "topic" as const, name, required: false },
			name,
			kind: "Topic",
		})),
		...((settled && entities.data?.items) || []).map((entity) => ({
			key: `entity:${entity.id}`,
			criterion: {
				type: "kb_entity" as const,
				kbEntityId: entity.id,
				required: false,
			},
			name: entity.canonical_name,
			kind: "KB entity",
			entityType: entity.ontology_name,
		})),
	]);

	function choose(key: string) {
		const option = options.find((each) => each.key === key);
		if (!option) return;
		text = "";
		onAdd(option.criterion);
	}

	/** Enter adds the text as long as no option is active, such as before the list has opened. */
	function handleKeydown(event: KeyboardEvent & { currentTarget: Element }) {
		if (
			event.key !== "Enter" ||
			event.isComposing ||
			q === "" ||
			tooLong ||
			event.currentTarget.hasAttribute("aria-activedescendant")
		) {
			return;
		}
		event.preventDefault();
		open = false;
		choose(TEXT_KEY);
	}

	export function focus() {
		input?.focus();
	}
</script>

<div class="flex shrink-0 flex-col gap-1">
	<Combobox.Root
		type="single"
		disabled={full}
		bind:value={() => "", choose}
		bind:open={
			() => open && q !== "" && !tooLong && !full, (next) => (open = next)
		}
	>
		<InputGroup.Root>
			<Combobox.Input
				bind:ref={input}
				aria-label="Add a criterion"
				aria-describedby={`${uid}-problem`}
				aria-invalid={tooLong}
				placeholder="Add a topic, KB entity or text..."
				onkeydown={handleKeydown}
				oninput={() => (open = true)}
				onclick={() => (open = true)}
			>
				{#snippet child({ props })}
					<InputGroup.Input
						{...props}
						autocomplete="off"
						bind:value={text}
					/>
				{/snippet}
			</Combobox.Input>
			<InputGroup.Addon>
				<PlusIcon aria-hidden="true" />
			</InputGroup.Addon>
		</InputGroup.Root>
		<Combobox.Portal>
			<Combobox.Content
				aria-label="Suggestions"
				sideOffset={4}
				class="z-50 max-h-(--bits-combobox-content-available-height) w-(--bits-combobox-anchor-width) overflow-hidden rounded-lg bg-popover text-popover-foreground shadow-md ring-1 ring-foreground/10"
			>
				<Combobox.Viewport class="max-h-72 p-1">
					{#each options as option (option.key)}
						<Combobox.Item
							value={option.key}
							class="flex cursor-default items-center gap-2 rounded-md px-2 py-1.5 text-sm outline-hidden select-none data-highlighted:bg-accent data-highlighted:text-accent-foreground"
						>
							<span class="line-clamp-2 min-w-0 wrap-anywhere">
								{sanitizeText(option.name)}
							</span>
							{#if option.kind}
								<Badge
									variant="secondary"
									class="ml-auto"
								>
									{option.kind}
								</Badge>
							{/if}
							{#if option.entityType}
								<Badge
									variant="outline"
									class="max-w-32 shrink"
								>
									<span class="truncate">
										{sanitizeText(option.entityType)}
									</span>
								</Badge>
							{/if}
						</Combobox.Item>
					{/each}
				</Combobox.Viewport>
			</Combobox.Content>
		</Combobox.Portal>
	</Combobox.Root>
	<p
		id={`${uid}-problem`}
		aria-live="polite"
		class="text-sm empty:hidden"
	>
		{#if full}
			The limit of {MAX_SEARCH_CRITERIA} criteria is reached. Remove one to
			add another.
		{:else if tooLong}
			The text is too long to add. Use at most {MAX_SEARCH_QUERY_LENGTH} characters.
		{/if}
	</p>
</div>

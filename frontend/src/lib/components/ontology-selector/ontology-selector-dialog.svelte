<script lang="ts">
	import {
		Button,
		buttonVariants,
		type ButtonSize,
		type ButtonVariant,
	} from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import { cn } from "#lib/utils.ts";
	import type { Snippet } from "svelte";
	import { type SetCheckedNodesFn } from "./context.ts";
	import OntologySelectorBreadCrumbs from "./ontology-selector-breadcrumbs.svelte";
	import OntologySelectorContainer from "./ontology-selector-container.svelte";
	import OntologySelectorProvider from "./ontology-selector-provider.svelte";
	import OntologySelectorSections from "./ontology-selector-sections.svelte";
	import OntologySelectorSelectedInformation from "./ontology-selector-selected-information.svelte";
	import OntologySelectorSelectionSummary from "./ontology-selector-selected-summary.svelte";

	let {
		open = $bindable(false),
		onOpenChange,
		rootNode,
		trigger,
		defaultCheckedNodes,
		class: className,
		onSelect,
		variant,
		size,
	}: {
		open?: boolean;
		onOpenChange?: (value: boolean) => void;
		rootNode?: string;
		trigger?: Snippet;
		defaultCheckedNodes?: string[];
		class?: string;
		onSelect?: (values: string[]) => void;
		variant?: ButtonVariant;
		size?: ButtonSize;
	} = $props();

	let checkedNodes = $derived(defaultCheckedNodes ?? []);

	const setCheckedNodes: SetCheckedNodesFn = (updater) => {
		checkedNodes =
			typeof updater === "function" ? updater(checkedNodes) : updater;
	};

	function handleOpenChange(nextOpen: boolean) {
		if (nextOpen) {
			checkedNodes = defaultCheckedNodes ?? [];
		}
		open = nextOpen;
		onOpenChange?.(nextOpen);
	}
</script>

<Dialog.Root
	bind:open
	onOpenChange={handleOpenChange}
>
	{#if trigger}
		<Dialog.Trigger
			class={cn(buttonVariants({ variant, size }), className)}
		>
			{@render trigger()}
		</Dialog.Trigger>
	{/if}
	<Dialog.Content
		class="scrollable flex h-full w-full max-w-full! flex-col sm:h-[90%] lg:max-w-192.5!"
	>
		<Dialog.Header>
			<Dialog.Title>Ontology Selector</Dialog.Title>
			<Dialog.Description class="sr-only">
				Select the ontology elements to use.
			</Dialog.Description>
		</Dialog.Header>
		<div class="flex min-h-0 w-full flex-1 flex-col justify-between gap-2">
			<OntologySelectorProvider
				{rootNode}
				checkedNodes={onSelect ? checkedNodes : undefined}
				setCheckedNodes={onSelect ? setCheckedNodes : undefined}
			>
				<OntologySelectorContainer>
					<OntologySelectorBreadCrumbs />
					<OntologySelectorSections />
					<OntologySelectorSelectedInformation
						class="min-w-full p-1!"
						showPath={false}
						showName={false}
					/>
					<OntologySelectorSelectionSummary />
					{#if onSelect}
						<Button
							type="button"
							onclick={() => {
								handleOpenChange(false);
								onSelect(checkedNodes);
							}}
						>
							Select
						</Button>
					{/if}
				</OntologySelectorContainer>
			</OntologySelectorProvider>
		</div>
	</Dialog.Content>
</Dialog.Root>

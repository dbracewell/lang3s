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
	import {
		OntologySelector,
		type SetCheckedNodesFn,
	} from "./ontology-selector";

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
			<OntologySelector.Provider
				{rootNode}
				checkedNodes={onSelect ? checkedNodes : undefined}
				setCheckedNodes={onSelect ? setCheckedNodes : undefined}
			>
				<OntologySelector.Container>
					<OntologySelector.BreadCrumbs />
					<OntologySelector.Sections />
					<OntologySelector.SelectedInformation
						class="min-w-full p-1!"
						showPath={false}
						showName={false}
					/>
					<OntologySelector.SelectionSummary />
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
				</OntologySelector.Container>
			</OntologySelector.Provider>
		</div>
	</Dialog.Content>
</Dialog.Root>

<script lang="ts">
	import { client } from "#lib/api.ts";
	import { ontologyGetOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import { ONTOLOGY_ROOT } from "#lib/features/common/constants.ts";
	import { createQuery } from "@tanstack/svelte-query";
	import type { Snippet } from "svelte";
	import {
		setOntologyContext,
		type Section,
		type SetCheckedNodesFn,
	} from "./context.svelte.ts";

	let {
		rootNode = ONTOLOGY_ROOT,
		selectedNode,
		checkedNodes,
		setCheckedNodes,
		children,
	}: {
		rootNode?: string;
		selectedNode?: string;
		checkedNodes?: string[];
		setCheckedNodes?: SetCheckedNodesFn;
		children?: Snippet;
	} = $props();

	const ontologyQuery = createQuery(() => ({
		...ontologyGetOptions({ client }),
	}));

	let current = $state<string | undefined>(undefined);
	let effectiveCurrent = $derived(current ?? selectedNode ?? rootNode);

	const setCurrent = (value: string) => {
		current = value;
	};

	let validPaths = $derived.by(() => {
		if (ontologyQuery.data) {
			return new Set(ontologyQuery.data.paths);
		}
		return new Set<string>();
	});

	$effect(() => {
		const ontology = ontologyQuery.data;
		if (!ontology || !checkedNodes || !setCheckedNodes) return;
		const filteredNodes = checkedNodes.filter((path) =>
			validPaths.has(path),
		);
		if (filteredNodes.length !== checkedNodes.length) {
			setCheckedNodes(filteredNodes);
		}
	});

	let currentNode = $derived.by(() => {
		const ontology = ontologyQuery.data;
		if (ontology == null) return undefined;
		if (effectiveCurrent === rootNode) {
			return ontology.nodes[rootNode];
		}
		return ontology.nodes[effectiveCurrent];
	});

	let breadcrumbs = $derived.by(() => {
		const ontology = ontologyQuery.data;
		if (ontology == null) return [];
		if (!ontology.nodes[effectiveCurrent]) return [rootNode];
		const parts = effectiveCurrent.split(".");
		const topIndex = parts.findIndex((n) => n === rootNode);
		return parts.slice(topIndex >= 0 ? topIndex : 0);
	});

	let sections = $derived.by<Section[]>(() => {
		const ontology = ontologyQuery.data;
		if (ontology == null) {
			return [];
		}

		const rootEntry = ontology.nodes[rootNode];
		if (!rootEntry) return [];
		const ALL_NODE = rootEntry.id;
		const allNodes = Object.values(ontology.nodes);
		const parentIds = new Set(allNodes.map((n) => n.parent_id));

		const firstSection: Section = allNodes
			.filter((o) => o.parent_id === ALL_NODE)
			.map((o) => ({
				...o,
				id: o.id ?? -1,
				color: o.color ?? "",
				parent_id: o.parent_id ?? undefined,
				hasChildren: parentIds.has(o.id),
			}))
			.sort((a, b) => a.path.localeCompare(b.path));

		const builtSections: Section[] = [firstSection];

		if (effectiveCurrent === rootNode) {
			return builtSections;
		}

		const parts = effectiveCurrent.split(".").slice(1);
		for (const currentPart of parts) {
			const lastPart = builtSections[builtSections.length - 1].filter(
				(o) => o.name === currentPart,
			);
			if (lastPart.length === 0) {
				continue;
			}
			const lastId = lastPart[0].id;
			const childrenItems: Section = allNodes
				.filter((o) => o.parent_id === lastId)
				.map((o) => ({
					...o,
					id: o.id ?? -1,
					color: o.color ?? "",
					parent_id: o.parent_id ?? undefined,
					hasChildren: parentIds.has(o.id),
				}));
			if (childrenItems.length > 0) {
				builtSections.push(
					childrenItems.sort((a, b) => a.path.localeCompare(b.path)),
				);
			}
		}
		return builtSections;
	});

	setOntologyContext({
		get ontology() {
			return ontologyQuery.data;
		},
		get breadcrumbs() {
			return breadcrumbs;
		},
		get rootNode() {
			return rootNode;
		},
		get current() {
			return effectiveCurrent;
		},
		get currentNode() {
			return currentNode;
		},
		get checkedNodes() {
			return checkedNodes ?? [];
		},
		get setCheckedNodes() {
			return setCheckedNodes;
		},
		setCurrent,
		get sections() {
			return sections;
		},
	});
</script>

{#if ontologyQuery.isPending}
	<Spinner />
{:else}
	{@render children?.()}
{/if}

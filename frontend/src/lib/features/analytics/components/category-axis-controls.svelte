<script
	lang="ts"
	module
>
	import type { AnalyticsShow } from "#lib/clients/core/types.gen.ts";
	import {
		DEFAULT_SHOWS,
		metadataSourceFor,
		nodePathSchema,
		type CountsCategory,
	} from "#lib/features/analytics/schemas.ts";

	export type NodeMode = "all" | "specific";
	export type NodePathField = { id: number; value: string };

	/** The category, key, show and node choices of one axis. */
	export type AxisState = {
		category: CountsCategory;
		key: string;
		show: AnalyticsShow;
		nodeMode: NodeMode;
		paths: NodePathField[];
	};

	/** What one axis sends, or why it cannot be sent yet. `show` is left out while it is the category default. */
	export type AxisSelection =
		| {
				status: "ready";
				key?: string;
				nodes?: string[];
				show?: AnalyticsShow;
		  }
		| { status: "needs-key" | "needs-path" | "invalid-path" };

	/** The default axis: Ontology nodes shown as nodes, All nodes and one blank path. */
	export function newAxis(): AxisState {
		return {
			category: "node",
			key: "",
			show: "node",
			nodeMode: "all",
			paths: [{ id: 0, value: "" }],
		};
	}

	/** Checks each path: `undefined` for a blank path, otherwise the result of the API's rule. */
	function checkPaths(paths: readonly NodePathField[]) {
		return paths.map((path) =>
			path.value.trim() === ""
				? undefined
				: nodePathSchema.safeParse(path.value),
		);
	}

	/** The show of an axis, or nothing while it is the category default. */
	function chosenShow(axis: AxisState): { show?: AnalyticsShow } {
		return axis.show === DEFAULT_SHOWS[axis.category]
			? {}
			: { show: axis.show };
	}

	/** The key or valid node paths and the show of an axis (none for topics), or why it is incomplete or invalid. */
	export function axisSelection(axis: AxisState): AxisSelection {
		if (axis.category === "topic") {
			return { status: "ready" };
		}
		if (metadataSourceFor(axis.category) !== undefined) {
			return axis.key
				? { status: "ready", key: axis.key, ...chosenShow(axis) }
				: { status: "needs-key" };
		}
		if (axis.nodeMode === "all") {
			return { status: "ready", ...chosenShow(axis) };
		}
		const checks = checkPaths(axis.paths);
		if (checks.some((check) => check !== undefined && !check.success)) {
			return { status: "invalid-path" };
		}
		const nodes = checks.flatMap((check) =>
			check?.success ? [check.data] : [],
		);
		return nodes.length > 0
			? { status: "ready", nodes, ...chosenShow(axis) }
			: { status: "needs-path" };
	}
</script>

<script lang="ts">
	import { client } from "#lib/api.ts";
	import { metadataGetBySourceOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import * as RadioGroup from "#lib/components/ui/radio-group/index.ts";
	import {
		CATEGORY_SHOWS,
		COUNTS_CATEGORIES,
		MAX_NODES,
		metadataKeyNames,
	} from "#lib/features/analytics/schemas.ts";
	import { createQuery } from "@tanstack/svelte-query";
	import type { Snippet } from "svelte";

	let {
		axis = $bindable(),
		idPrefix,
		labelPrefix = "",
		onchange,
		afterCategory,
	}: {
		/** The axis choices, changed in place. */
		axis: AxisState;
		/** Prefix of every element id, unique per axis on the page. */
		idPrefix: string;
		/** Prefix of every accessible name (e.g. "Rows"), or empty for the plain names. */
		labelPrefix?: string;
		/** Called after a change that changes the request. */
		onchange: () => void;
		/** Controls drawn right after the Category select. */
		afterCategory?: Snippet;
	} = $props();

	/** "Category" becomes "Rows category" with the prefix "Rows". */
	function name(base: string): string {
		return labelPrefix
			? `${labelPrefix} ${base[0]!.toLowerCase()}${base.slice(1)}`
			: base;
	}

	const isMetadata = $derived(metadataSourceFor(axis.category) !== undefined);
	const usesNodes = $derived(axis.category === "node");
	const pathChecks = $derived(checkPaths(axis.paths));
	const showOptions = $derived(CATEGORY_SHOWS[axis.category]);

	function setCategory(value: CountsCategory) {
		axis.category = value;
		axis.key = "";
		axis.show = DEFAULT_SHOWS[value];
		onchange();
	}

	function setShow(value: AnalyticsShow) {
		axis.show = value;
		onchange();
	}

	function setKey(value: string) {
		axis.key = value;
		onchange();
	}

	function setNodeMode(value: string) {
		axis.nodeMode = value as NodeMode;
		onchange();
	}

	function setPath(index: number, value: string) {
		axis.paths[index]!.value = value;
		onchange();
	}

	function addPath() {
		const id = Math.max(...axis.paths.map((path) => path.id)) + 1;
		axis.paths.push({ id, value: "" });
	}

	function removePath(index: number) {
		axis.paths.splice(index, 1);
		onchange();
	}

	const metadataQuery = createQuery(() => ({
		...metadataGetBySourceOptions({ client }),
		enabled: isMetadata,
	}));
	const keyNames = $derived(
		metadataKeyNames(metadataQuery.data, axis.category),
	);
</script>

<div class="flex flex-wrap items-start gap-4">
	<div class="flex flex-col gap-1">
		<Label for={`${idPrefix}-category`}>{name("Category")}</Label>
		<NativeSelect.Root
			id={`${idPrefix}-category`}
			bind:value={() => axis.category, setCategory}
		>
			{#each COUNTS_CATEGORIES as option (option.value)}
				<NativeSelect.Option value={option.value}
					>{option.label}</NativeSelect.Option
				>
			{/each}
		</NativeSelect.Root>
	</div>
	{@render afterCategory?.()}
	{#if isMetadata}
		<div class="flex flex-col gap-1">
			<Label for={`${idPrefix}-key`}>{name("Key")}</Label>
			<NativeSelect.Root
				id={`${idPrefix}-key`}
				bind:value={() => axis.key, setKey}
			>
				<NativeSelect.Option value="">Choose a key</NativeSelect.Option>
				{#each keyNames as keyName (keyName)}
					<NativeSelect.Option value={keyName}
						>{keyName}</NativeSelect.Option
					>
				{/each}
			</NativeSelect.Root>
			{#if metadataQuery.isError}
				<p
					role="alert"
					class="text-sm text-destructive"
				>
					Failed to load metadata keys.
				</p>
			{/if}
		</div>
	{/if}
	{#if showOptions.length > 0}
		<div class="flex flex-col gap-1">
			<Label for={`${idPrefix}-show`}>{name("Show")}</Label>
			<NativeSelect.Root
				id={`${idPrefix}-show`}
				bind:value={() => axis.show, setShow}
			>
				{#each showOptions as option (option.value)}
					<NativeSelect.Option value={option.value}
						>{option.label}</NativeSelect.Option
					>
				{/each}
			</NativeSelect.Root>
		</div>
	{/if}
</div>

{#if usesNodes}
	<fieldset class="flex flex-col gap-2">
		<legend class="mb-2 text-sm font-medium">{name("Nodes")}</legend>
		<RadioGroup.Root
			class="flex flex-wrap gap-4"
			bind:value={() => axis.nodeMode, setNodeMode}
		>
			<div class="flex items-center gap-2">
				<RadioGroup.Item
					id={`${idPrefix}-nodes-all`}
					value="all"
				/>
				<Label for={`${idPrefix}-nodes-all`}>{name("All nodes")}</Label>
			</div>
			<div class="flex items-center gap-2">
				<RadioGroup.Item
					id={`${idPrefix}-nodes-specific`}
					value="specific"
				/>
				<Label for={`${idPrefix}-nodes-specific`}
					>{name("Specific nodes")}</Label
				>
			</div>
		</RadioGroup.Root>
		{#if axis.nodeMode === "specific"}
			{#each axis.paths as path, index (path.id)}
				{@const check = pathChecks[index]}
				{@const invalid = check !== undefined && !check.success}
				{@const inputId = `${idPrefix}-node-path-${path.id}`}
				{@const errorId = `${inputId}-error`}
				<div class="flex flex-col gap-1">
					<Label for={inputId}>{name(`Node path ${index + 1}`)}</Label
					>
					<div class="flex items-center gap-2">
						<Input
							id={inputId}
							aria-invalid={invalid ? true : undefined}
							aria-describedby={invalid ? errorId : undefined}
							bind:value={
								() => path.value,
								(value) => setPath(index, value)
							}
						/>
						<Button
							variant="outline"
							aria-label={name(`Remove path ${index + 1}`)}
							disabled={axis.paths.length === 1}
							onclick={() => removePath(index)}>Remove</Button
						>
					</div>
					{#if invalid}
						<p
							id={errorId}
							role="alert"
							class="text-sm text-destructive"
						>
							{check.error.issues[0]?.message}
						</p>
					{/if}
				</div>
			{/each}
			<p class="text-sm text-muted-foreground">
				Each path includes the nodes below it.
			</p>
			<div>
				<Button
					variant="outline"
					aria-label={name("Add path")}
					disabled={axis.paths.length >= MAX_NODES}
					onclick={addPath}>Add path</Button
				>
			</div>
		{/if}
	</fieldset>
{/if}

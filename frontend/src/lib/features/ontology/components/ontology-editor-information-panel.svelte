<script lang="ts">
	import { client } from "#lib/api.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		AnnotationColors,
		ONTOLOGY_ROOT,
	} from "#lib/features/common/constants.ts";
	import {
		jobsGetRunningCountOptions,
		jobsGetRunningCountQueryKey,
		updateAnalytics,
		updateOntologyEntryMutation,
	} from "#lib/features/ontology/stubs.ts";
	import { cn } from "#lib/utils.ts";
	import { replaceState } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import ArrowUpFromLineIcon from "@lucide/svelte/icons/arrow-up-from-line";
	import RouteIcon from "@lucide/svelte/icons/route";
	import TablePropertiesIcon from "@lucide/svelte/icons/table-properties";
	import {
		createMutation,
		createQuery,
		useQueryClient,
	} from "@tanstack/svelte-query";
	import { untrack } from "svelte";
	import { toast } from "svelte-sonner";
	import AddPropertyDialog from "./add-property-dialog.svelte";
	import AnnotationTypeValueFormDialog from "./annotation-type-value-form-dialog.svelte";
	import ColorPickerDialog from "./color-picker-dialong.svelte";
	import { useOntology } from "./ontology-selector";

	const ctx = useOntology();
	const queryClient = useQueryClient();

	const updateOntology = createMutation(() => ({
		...updateOntologyEntryMutation({ client }),
		onSuccess: async () => {
			await queryClient.invalidateQueries();
			toast.success("Successfully updated ontology");
		},
		onError: () => toast.error("Failed to update ontology"),
	}));

	const runningJobsQuery = createQuery(() => ({
		...jobsGetRunningCountOptions({
			client,
			path: {
				job_type: "analyticsupdate",
			},
		}),
	}));

	const startUpdate = createMutation(() => ({
		mutationFn: updateAnalytics,
		onSuccess: () => {
			queryClient.setQueryData(
				jobsGetRunningCountQueryKey({
					path: {
						job_type: "analyticsupdate",
					},
				}),
				() => 1,
			);
		},
		onError: () => {
			toast.error("Failed to publish changes");
		},
	}));

	$effect(() => {
		const nextPath = ctx.currentNode ? ctx.currentNode.path : "";
		const rootNode = ctx.rootNode;
		untrack(() => {
			const currentParam = page.url.searchParams.get("path") ?? rootNode;
			if (!nextPath || nextPath === rootNode) {
				if (page.url.searchParams.has("path")) {
					replaceState(
						resolve("/(main)/system/ontology/editor"),
						page.state,
					);
				}
			} else if (currentParam !== nextPath) {
				replaceState(
					resolve(
						`/(main)/system/ontology/editor?path=${encodeURIComponent(nextPath)}`,
					),
					page.state,
				);
			}
		});
	});
</script>

{#if ctx.currentNode != null}
	{@const currentNode = ctx.currentNode}
	{@const propertyEntries = Object.entries(currentNode.properties ?? {})}
	{@const mappings = currentNode.mappings ?? []}
	{@const updateCount = runningJobsQuery.data ?? 0}
	<div class="flex flex-1 flex-col gap-3 pt-3">
		<div class="flex flex-col gap-1 border-b pb-2">
			<div class="mb-2 flex flex-col gap-1">
				<Button
					disabled={startUpdate.isPending || updateCount > 0}
					type="button"
					variant="ghost"
					size="sm"
					onclick={() => {
						if (updateCount <= 0) {
							startUpdate.mutate();
						}
					}}
				>
					{#if startUpdate.isPending}
						<Spinner data-icon="inline-start" />
					{:else}
						<ArrowUpFromLineIcon data-icon="inline-start" />
					{/if}
					Publish changes to analytics
				</Button>
				<span class="px-2 text-xs text-muted-foreground">
					* Perform if the mappings are modified or concepts are moved
					or renamed. <br />
					(This operation can take some time. You may close the page.)
				</span>
			</div>
			<h4 class="truncate text-xs font-medium">Visualization Color</h4>
			<div class="flex items-center justify-between gap-2 pb-2">
				<div class="flex items-center gap-2">
					<div
						class={cn(
							"size-4 border",
							AnnotationColors[currentNode.color ?? ""],
						)}
					></div>
					<div>{currentNode.color}</div>
				</div>
				{#snippet colorDialogTitle()}
					<div>
						Visualization color for
						<span class="font-bold text-dodger-blue-500">
							{currentNode.name}
						</span>
					</div>
				{/snippet}
				<ColorPickerDialog
					title={colorDialogTitle}
					defaultColor={currentNode.color}
					onSelect={(color) =>
						updateOntology.mutate({
							body: {
								id: currentNode.id!,
								color,
							},
						})}
				/>
			</div>
		</div>

		<div
			class={cn(
				"flex flex-col gap-1 border-b pb-2",
				propertyEntries.length > 0 && "pb-5!",
			)}
		>
			<div class="flex items-center justify-between gap-2 pb-2">
				<h4
					id="editor-properties-heading"
					class="truncate text-xs font-medium"
				>
					Properties
				</h4>
				{#if currentNode.path !== ONTOLOGY_ROOT}
					{#snippet propDialogTitle()}
						Properties for
						<span class="font-bold text-dodger-blue-500">
							{currentNode.name}
						</span>
					{/snippet}
					<AddPropertyDialog
						title={propDialogTitle}
						defaultValues={currentNode.properties}
						onSelect={(properties) => {
							updateOntology.mutate({
								body: {
									id: currentNode.id!,
									properties,
								},
							});
						}}
					/>
				{/if}
			</div>
			{#if propertyEntries.length > 0}
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div
					tabindex="0"
					role="region"
					aria-labelledby="editor-properties-heading"
					class="@container max-w-full overflow-x-auto"
				>
					<table class="w-full border text-sm">
						<thead class="inset-block-start-0 sticky z-1">
							<tr class="bg-heading text-white">
								<th
									scope="col"
									class="p-1"
								>
									Property
								</th>
								<th
									scope="col"
									class="p-1"
								>
									Value
								</th>
							</tr>
						</thead>
						<tbody>
							{#each propertyEntries as [k, v] (k)}
								<tr class="bg-row odd:bg-alternate-row">
									<th
										scope="row"
										class="p-1 text-left font-normal"
									>
										{k}
									</th>
									<td class="p-1">
										{String(v.value)}
										{#if v.definedBy}
											({v.definedBy})
										{/if}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{:else}
				<div
					class="flex h-25 w-full flex-col items-center justify-center gap-2"
				>
					<TablePropertiesIcon class="text-muted-foreground" />
					<h4 class="truncate font-medium text-muted-foreground">
						No Properties
					</h4>
				</div>
			{/if}
		</div>

		<div class="flex flex-col gap-1">
			<div class="flex items-center justify-between gap-2 pb-2">
				<h4
					id="editor-mappings-heading"
					class="truncate text-xs font-medium"
				>
					Annotation Mappings
				</h4>
				{#if currentNode.path !== ONTOLOGY_ROOT}
					{#snippet mappingDialogTitle()}
						<div>
							Annotation Mappings for
							<span class="font-bold text-dodger-blue-500">
								{currentNode.name}
							</span>
						</div>
					{/snippet}
					<AnnotationTypeValueFormDialog
						title={mappingDialogTitle}
						defaultValues={currentNode.mappings?.map(
							(m) => m.mapping,
						) ?? []}
						onSelectAction={(mapping) => {
							updateOntology.mutate({
								body: {
									id: currentNode.id!,
									mapping,
								},
							});
						}}
					/>
				{/if}
			</div>
			{#if mappings.length > 0}
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div
					tabindex="0"
					role="region"
					aria-labelledby="editor-mappings-heading"
					class="@container max-w-full overflow-x-auto"
				>
					<table class="w-full border text-sm">
						<thead class="inset-block-start-0 sticky z-1">
							<tr class="bg-heading text-white">
								<th
									scope="col"
									class="p-1"
								>
									Annotation Type
								</th>
								<th
									scope="col"
									class="p-1"
								>
									Annotation Value
								</th>
							</tr>
						</thead>
						<tbody>
							{#each mappings as m, idx (m.id ?? `${m.mapping}-${idx}`)}
								<tr class="bg-row odd:bg-alternate-row">
									<th
										scope="row"
										class="p-1 text-left font-normal"
									>
										{m.mapping.split(":")[0]}
									</th>
									<td class="p-1">
										{m.mapping
											.split(":")
											.slice(1)
											.join(":")}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{:else}
				<div
					class="flex h-25 w-full flex-col items-center justify-center gap-2"
				>
					<RouteIcon class="text-muted-foreground" />
					<h4 class="truncate font-medium text-muted-foreground">
						No Mappings
					</h4>
				</div>
			{/if}
		</div>
	</div>
{/if}

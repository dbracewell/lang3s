<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		jobsGetRunningCountOptions,
		jobsGetRunningCountQueryKey,
		ontologyGetQueryKey,
		ontologyUpdateConceptMutation,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type {
		OntologyConceptUpdate,
		OntologyProperty,
	} from "#lib/clients/core/types.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		AnnotationColors,
		ONTOLOGY_ROOT,
	} from "#lib/features/common/constants.ts";
	import { isConflictError } from "#lib/features/ontology/errors.ts";
	import { cn } from "#lib/utils.ts";
	import { resolve } from "$app/paths";
	import ArrowUpFromLineIcon from "@lucide/svelte/icons/arrow-up-from-line";
	import RouteIcon from "@lucide/svelte/icons/route";
	import TablePropertiesIcon from "@lucide/svelte/icons/table-properties";
	import {
		createMutation,
		createQuery,
		useQueryClient,
	} from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";
	import AddPropertyDialog from "./add-property-dialog.svelte";
	import AnnotationTypeValueFormDialog from "./annotation-type-value-form-dialog.svelte";
	import ColorPickerDialog from "./color-picker-dialog.svelte";
	import { useOntology } from "./ontology-selector";
	import { useSyncPathParam } from "./ontology-selector/use-sync-path-param.svelte.ts";

	const ctx = useOntology();
	const queryClient = useQueryClient();

	const updateConcept = createMutation(() => ({
		...ontologyUpdateConceptMutation({ client }),
	}));

	/** Saves one edited field. Rejects on failure so the dialog stays open with the form values. */
	async function saveConcept(conceptId: number, body: OntologyConceptUpdate) {
		try {
			await updateConcept.mutateAsync({
				path: { concept_id: conceptId },
				body,
			});
		} catch (error) {
			toast.error(
				"mapping" in body && isConflictError(error)
					? "A mapping is already used by another concept"
					: "Failed to update ontology",
			);
			throw error;
		}
		// Refetch only the ontology, so the toast follows the refreshed values and the running count is untouched.
		await queryClient.invalidateQueries({
			queryKey: ontologyGetQueryKey({ client }),
		});
		toast.success("Successfully updated ontology");
	}

	/** A property is the concept's own unless an ancestor defined it; inherited ones are edited on that ancestor. */
	function isOwnProperty(prop: OntologyProperty, path: string) {
		return !prop.definedBy || prop.definedBy === path;
	}

	function ownProperties(
		properties: Record<string, OntologyProperty> | undefined,
		path: string,
	): Record<string, OntologyProperty> {
		return Object.fromEntries(
			Object.entries(properties ?? {}).filter(([, prop]) =>
				isOwnProperty(prop, path),
			),
		);
	}

	const runningCountKey = jobsGetRunningCountQueryKey({
		client,
		path: { job_type: "analyticsupdate" },
	});

	const runningJobsQuery = createQuery(() => ({
		...jobsGetRunningCountOptions({
			client,
			path: { job_type: "analyticsupdate" },
		}),
	}));

	// Placeholder until the analytics update job exists: it sends no request and marks one update as running.
	async function updateAnalytics() {
		return { status: "started" };
	}

	const startUpdate = createMutation(() => ({
		mutationFn: updateAnalytics,
		onSuccess: () => {
			queryClient.setQueryData(runningCountKey, () => 1);
		},
		onError: () => {
			toast.error("Failed to publish changes");
		},
	}));

	useSyncPathParam(resolve("/(main)/system/ontology/editor"));
</script>

{#if ctx.currentNode != null}
	{@const currentNode = ctx.currentNode}
	{@const propertyEntries = Object.entries(currentNode.properties ?? {})}
	{@const mappings = currentNode.mappings ?? []}
	{@const updateCount = runningJobsQuery.isError
		? 0
		: (runningJobsQuery.data ?? 0)}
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
						saveConcept(currentNode.id!, { color })}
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
						defaultValues={ownProperties(
							currentNode.properties,
							currentNode.path,
						)}
						onSelect={(properties) =>
							saveConcept(currentNode.id!, { properties })}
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
										{#if !isOwnProperty(v, currentNode.path)}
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
						onSelectAction={(mapping) =>
							saveConcept(currentNode.id!, { mapping })}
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

<script lang="ts">
	import { AnnotationColors } from "#lib/features/common/constants.ts";
	import { cn } from "#lib/utils.ts";
	import { replaceState } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import RouteIcon from "@lucide/svelte/icons/route";
	import TablePropertiesIcon from "@lucide/svelte/icons/table-properties";
	import { untrack } from "svelte";
	import { useOntology } from "./ontology-selector";

	const ctx = useOntology();

	$effect(() => {
		const nextPath = ctx.currentNode ? ctx.currentNode.path : "";
		const rootNode = ctx.rootNode;
		untrack(() => {
			const currentParam = page.url.searchParams.get("path") ?? rootNode;
			if (!nextPath || nextPath === rootNode) {
				if (page.url.searchParams.has("path")) {
					replaceState(
						resolve("/(main)/system/ontology/viewer"),
						page.state,
					);
				}
			} else if (currentParam !== nextPath) {
				replaceState(
					resolve(
						`/(main)/system/ontology/viewer?path=${encodeURIComponent(nextPath)}`,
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
	<div class="flex flex-1 flex-col gap-3 pt-3">
		<div class="flex flex-col gap-1 border-b pb-2">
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
					id="viewer-properties-heading"
					class="truncate text-xs font-medium"
				>
					Properties
				</h4>
			</div>
			{#if propertyEntries.length > 0}
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div
					tabindex="0"
					role="region"
					aria-labelledby="viewer-properties-heading"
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
									<td class="p-1">{JSON.stringify(v)}</td>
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
					id="viewer-mappings-heading"
					class="truncate text-xs font-medium"
				>
					Annotation Mappings
				</h4>
			</div>
			{#if mappings.length > 0}
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div
					tabindex="0"
					role="region"
					aria-labelledby="viewer-mappings-heading"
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

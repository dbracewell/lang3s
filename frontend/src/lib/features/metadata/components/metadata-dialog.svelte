<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		metadataCreateMutation,
		metadataGetBySourceQueryKey,
		metadataProbeQueryKey,
		metadataProbeOptions,
		metadataUpdateMutation,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type {
		DataType,
		MetadataSource,
	} from "#lib/clients/core/types.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import * as Field from "#lib/components/ui/field/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import * as Select from "#lib/components/ui/select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import {
		DataTypeNames,
		MetadataSchema,
		MetadataSources,
	} from "#lib/features/metadata/schemas.ts";
	import { capitalize } from "#lib/formatters.ts";
	import { cn } from "#lib/utils.ts";
	import { browser } from "$app/env";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import {
		createMutation,
		createQuery,
		useQueryClient,
	} from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";
	import { SvelteURLSearchParams } from "svelte/reactivity";

	const DEFAULT_DATE_FORMAT = "%Y-%m-%d";

	const DATE_TOKENS = [
		{
			token: "%Y",
			description: "Year with century as a decimal number",
			example: "2026",
		},
		{
			token: "%y",
			description: "Year without century (00-99)",
			example: "26",
		},
		{
			token: "%m",
			description: "Month as a zero-padded decimal number",
			example: "02",
		},
		{
			token: "%b",
			description: "Abbreviated month name",
			example: "Feb",
		},
		{
			token: "%B",
			description: "Full month name",
			example: "February",
		},
		{
			token: "%d",
			description: "Day of the month as a zero-padded decimal",
			example: "04",
		},
		{
			token: "%a",
			description: "Abbreviated weekday name",
			example: "Wed",
		},
		{
			token: "%A",
			description: "Full weekday name",
			example: "Wednesday",
		},
		{
			token: "%H",
			description: "Hour (24-hour clock) as a zero-padded decimal",
			example: "11",
		},
		{
			token: "%I",
			description: "Hour (12-hour clock) as a zero-padded decimal",
			example: "11",
		},
		{
			token: "%M",
			description: "Minute as a zero-padded decimal number",
			example: "47",
		},
		{
			token: "%S",
			description: "Second as a zero-padded decimal number",
			example: "20",
		},
		{
			token: "%p",
			description: "Locale's equivalent of either AM or PM",
			example: "AM",
		},
		{
			token: "%j",
			description: "Day of the year as a zero-padded decimal",
			example: "035",
		},
		{
			token: "%f",
			description: "Microsecond as a decimal number",
			example: "000000",
		},
	] as const;

	const queryClient = useQueryClient();

	let urlOpen = $derived(page.url.searchParams.get("edit") === "true");

	// Only probe for available metadata names while the dialog is open.
	const probeQuery = createQuery(() => ({
		...metadataProbeOptions({ client }),
		enabled: browser && urlOpen,
	}));
	let urlId = $derived(page.url.searchParams.get("id"));
	let urlName = $derived(page.url.searchParams.get("name"));
	let urlDataType = $derived.by<DataType>(() => {
		const raw = page.url.searchParams.get("dataType");
		return (DataTypeNames as readonly string[]).includes(raw ?? "")
			? (raw as DataType)
			: "string";
	});
	let urlSource = $derived.by<MetadataSource>(() => {
		const raw = page.url.searchParams.get("source");
		return (MetadataSources as readonly string[]).includes(raw ?? "")
			? (raw as MetadataSource)
			: "document";
	});
	let urlFormatter = $derived(page.url.searchParams.get("formatter"));

	let isEdit = $derived(Boolean(urlId));

	let name = $derived(urlName ?? "");
	let source = $derived<MetadataSource>(urlSource);
	let dataType = $derived<DataType>(urlDataType);
	// Formatters are Python strftime patterns (see DATE_TOKENS).
	let formatter = $derived(urlFormatter ?? DEFAULT_DATE_FORMAT);
	let errorMessage = $state<string | null>(null);

	let nameOptions = $derived.by<string[]>(() => {
		if (isEdit && urlName) {
			return [urlName];
		}
		if (!probeQuery.data) {
			return [];
		}
		return probeQuery.data
			.filter((s) => s.source === source)
			.map((s) => s.key);
	});

	let sourceOptions = $derived<readonly MetadataSource[]>(
		isEdit && urlSource ? [urlSource] : MetadataSources,
	);

	async function onClose() {
		errorMessage = null;
		const params = new SvelteURLSearchParams(
			page.url.searchParams.toString(),
		);
		for (const key of [
			"edit",
			"id",
			"name",
			"dataType",
			"source",
			"formatter",
		]) {
			params.delete(key);
		}
		const search = params.toString();
		const nextUrl = `${resolve("/(main)/system/metadata")}${search ? `?${search}` : ""}`;
		// eslint-disable-next-line svelte/no-navigation-without-resolve
		await goto(nextUrl, { replace: true });
	}

	const createMetadata = createMutation(() => ({
		...metadataCreateMutation({ client }),
		onSuccess: async () => {
			toast.success("Metadata created successfully");
			void queryClient.invalidateQueries({
				queryKey: metadataGetBySourceQueryKey({ client }),
			});
			void queryClient.invalidateQueries({
				queryKey: metadataProbeQueryKey({ client }),
			});
			await onClose();
		},
		onError: () => toast.error("Error creating metadata"),
	}));

	const updateMetadata = createMutation(() => ({
		...metadataUpdateMutation({ client }),
		onSuccess: async () => {
			toast.success("Metadata updated successfully");
			void queryClient.invalidateQueries({
				queryKey: metadataGetBySourceQueryKey({ client }),
			});
			void queryClient.invalidateQueries({
				queryKey: metadataProbeQueryKey({ client }),
			});
			await onClose();
		},
		onError: () => toast.error("Error updating metadata"),
	}));

	function handleDataTypeChange(nextType: string) {
		dataType = nextType as DataType;
		if (nextType === "date") {
			formatter = DEFAULT_DATE_FORMAT;
		} else if (nextType === "float") {
			formatter = "2";
		}
	}

	function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		errorMessage = null;

		const parsed = MetadataSchema.safeParse({
			name,
			source,
			dataType,
			formatter: formatter.trim() === "" ? null : formatter,
		});

		if (!parsed.success) {
			errorMessage =
				parsed.error.issues[0]?.message ?? "Invalid metadata values.";
			return;
		}

		const values = parsed.data;
		if (isEdit && urlId) {
			updateMetadata.mutate({
				path: { metadata_id: urlId },
				body: {
					id: urlId,
					name: values.name,
					data_type: values.dataType,
					formatter: values.formatter ?? null,
					source: values.source,
				},
			});
		} else {
			createMetadata.mutate({
				body: {
					name: values.name,
					data_type: values.dataType,
					formatter: values.formatter ?? undefined,
					source: values.source,
				},
			});
		}
	}

	let isSaving = $derived(
		createMetadata.isPending || updateMetadata.isPending,
	);
</script>

<Dialog.Root
	open={urlOpen}
	onOpenChange={(nextOpen) => {
		if (!nextOpen) {
			void onClose();
		}
	}}
>
	<Dialog.Content class={cn("", dataType === "date" && "max-w-215!")}>
		<Dialog.Header>
			<Dialog.Title>Metadata Editor</Dialog.Title>
			<Dialog.Description>
				{isEdit
					? "Update global metadata configuration."
					: "Configure a global metadata field."}
			</Dialog.Description>
		</Dialog.Header>

		{#if probeQuery.isPending}
			<Spinner />
		{:else if probeQuery.error}
			<p class="text-sm text-destructive">
				{probeQuery.error.detail ??
					"Failed to probe available metadata"}
			</p>
		{:else}
			<form
				onsubmit={handleSubmit}
				class={cn(
					"grid h-fit gap-6",
					dataType === "date" ? "grid-cols-2" : "grid-cols-1",
				)}
			>
				<div class="flex h-full flex-col gap-4">
					{#if errorMessage}
						<Field.Error>{errorMessage}</Field.Error>
					{/if}

					<Field.Field>
						<Field.Label for="metadata-name">
							Metadata name
						</Field.Label>
						<Select.Root
							type="single"
							bind:value={name}
							required
						>
							<Select.Trigger
								id="metadata-name"
								class="w-full"
							>
								{name || "Select metadata name"}
							</Select.Trigger>
							<Select.Content>
								<Select.Group>
									{#each nameOptions as opt (opt)}
										<Select.Item value={opt}>
											{opt}
										</Select.Item>
									{/each}
								</Select.Group>
							</Select.Content>
						</Select.Root>
					</Field.Field>

					<Field.Field>
						<Field.Label for="metadata-source">Source</Field.Label>
						<Select.Root
							type="single"
							bind:value={source}
							required
						>
							<Select.Trigger
								id="metadata-source"
								class="w-full"
							>
								{capitalize(source)}
							</Select.Trigger>
							<Select.Content>
								<Select.Group>
									{#each sourceOptions as opt (opt)}
										<Select.Item value={opt}>
											{capitalize(opt)}
										</Select.Item>
									{/each}
								</Select.Group>
							</Select.Content>
						</Select.Root>
					</Field.Field>

					<Field.Field>
						<Field.Label for="metadata-data-type">
							Data Type
						</Field.Label>
						<Select.Root
							type="single"
							value={dataType}
							onValueChange={handleDataTypeChange}
							required
						>
							<Select.Trigger
								id="metadata-data-type"
								class="w-full"
							>
								{capitalize(dataType)}
							</Select.Trigger>
							<Select.Content>
								<Select.Group>
									{#each DataTypeNames as opt (opt)}
										<Select.Item value={opt}>
											{capitalize(opt)}
										</Select.Item>
									{/each}
								</Select.Group>
							</Select.Content>
						</Select.Root>
						<Field.Description>
							How this metadata value should be represented
						</Field.Description>
					</Field.Field>

					{#if dataType === "date"}
						<Field.Field>
							<Field.Label for="metadata-date-formatter">
								Date Formatter
							</Field.Label>
							<Input
								id="metadata-date-formatter"
								type="text"
								bind:value={formatter}
							/>
							<Field.Description>
								Format of the date/datetime field.
							</Field.Description>
						</Field.Field>
					{/if}

					{#if dataType === "float"}
						<Field.Field>
							<Field.Label for="metadata-float-formatter">
								Decimal Places
							</Field.Label>
							<Input
								id="metadata-float-formatter"
								type="number"
								bind:value={formatter}
							/>
							<Field.Description>
								How many decimal places to use.
							</Field.Description>
						</Field.Field>
					{/if}

					<Button
						type="submit"
						disabled={isSaving}
					>
						{#if isSaving}
							<Spinner />
						{/if}
						{isEdit ? "Save Changes" : "Create"}
					</Button>
				</div>

				{#if dataType === "date"}
					<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
					<div
						tabindex="0"
						role="region"
						aria-label="Date format tokens reference"
						class="scrollable h-100 rounded-md border font-mono text-xs lg:w-100"
					>
						<table class="w-full border-separate border-spacing-0">
							<caption class="sr-only">
								Date format tokens reference
							</caption>
							<thead class="inset-block-start-0 sticky z-1">
								<tr class="bg-heading font-bold text-white">
									<th
										scope="col"
										class="p-1 text-center"
									>
										Token
									</th>
									<th
										scope="col"
										class="p-1 text-left"
									>
										Description
									</th>
									<th
										scope="col"
										class="p-1 text-left"
									>
										Example
									</th>
								</tr>
							</thead>
							<tbody class="divide-y divide-border">
								{#each DATE_TOKENS as item (item.token)}
									<tr>
										<th
											scope="row"
											class="p-1 text-center font-normal"
										>
											{item.token}
										</th>
										<td class="p-1">{item.description}</td>
										<td class="p-1">{item.example}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
				{/if}
			</form>
		{/if}
	</Dialog.Content>
</Dialog.Root>

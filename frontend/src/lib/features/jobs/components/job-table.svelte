<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		jobsDeleteJobMutation,
		jobsListJobsOptions,
		jobsListJobsQueryKey,
		jobsUpdateJobMutation,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { Job, JobListResponse } from "#lib/clients/core/types.gen.ts";
	import { zJobStatus } from "#lib/clients/core/zod.gen.ts";
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import * as Pagination from "#lib/components/ui/pagination/index.ts";
	import { Progress } from "#lib/components/ui/progress/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { useSubscribeEvent } from "#lib/features/common/events/index.ts";
	import { cn } from "#lib/utils.ts";
	import ArrowDownIcon from "@lucide/svelte/icons/arrow-down";
	import ArrowUpIcon from "@lucide/svelte/icons/arrow-up";
	import BanIcon from "@lucide/svelte/icons/ban";
	import RefreshCwIcon from "@lucide/svelte/icons/refresh-cw";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import XIcon from "@lucide/svelte/icons/x";
	import {
		createMutation,
		createQuery,
		keepPreviousData,
		useQueryClient,
	} from "@tanstack/svelte-query";
	import { SvelteMap } from "svelte/reactivity";
	import { toast } from "svelte-sonner";
	import { queryParameters } from "sveltekit-search-params";
	import {
		formatDuration,
		formatTimestamp,
		isJobActive,
		jobElapsedMs,
		jobProgress,
		patchJobPage,
		type JobUpdatePayload,
	} from "../jobs.ts";
	import {
		JobFiltersSchema,
		JobPageParamSchema,
		JobSortKeySchema,
		SortDirectionSchema,
		type JobFilters,
		type JobSortKey,
		type SortDirection,
	} from "../schemas.ts";
	import JobFilterDialog from "./job-filter-dialog.svelte";
	import JobStatusBadge from "./job-status-badge.svelte";

	const params = queryParameters({
		page: {
			encode: (value: number) => String(value),
			decode: (value: string | null) =>
				JobPageParamSchema.safeParse(value).data ?? 1,
			defaultValue: 1,
		},
		sort: {
			encode: (value: JobSortKey) => value,
			decode: (value: string | null) =>
				JobSortKeySchema.safeParse(value).data ?? "id",
			defaultValue: "id" as JobSortKey,
		},
		dir: {
			encode: (value: SortDirection) => value,
			decode: (value: string | null) =>
				SortDirectionSchema.safeParse(value).data ?? "desc",
			defaultValue: "desc" as SortDirection,
		},
		name: {
			encode: (value: string) => (value === "" ? undefined : value),
			decode: (value: string | null) =>
				JobFiltersSchema.shape.name.safeParse(value).success
					? (value ?? "")
					: "",
			defaultValue: "",
		},
		status: {
			encode: (value: Job["status"] | null) => value ?? undefined,
			decode: (value: string | null) =>
				zJobStatus.safeParse(value).data ?? null,
			defaultValue: null as Job["status"] | null,
		},
	});

	const queryClient = useQueryClient();

	const filters = $derived<JobFilters>({
		name: params.name,
		status: params.status,
	});

	const listOptions = $derived({
		client,
		query: {
			cursor: params.page,
			limit: PAGE_SIZE,
			order_by: params.sort,
			order: params.dir,
			name: params.name.trim() || undefined,
			status: params.status ?? undefined,
		},
	});

	const jobsQuery = createQuery(() => ({
		...jobsListJobsOptions(listOptions),
		placeholderData: keepPreviousData,
	}));

	const rows = $derived(jobsQuery.data?.items ?? []);
	const total = $derived(jobsQuery.data?.total ?? 0);
	const totalPages = $derived(jobsQuery.data?.total_pages ?? 0);

	// A URL page past the end (a hand-edited URL, or jobs deleted elsewhere) moves to the
	// last real page once the server has answered for the current query.
	$effect(() => {
		if (jobsQuery.data == null || jobsQuery.isPlaceholderData) return;
		const last = jobsQuery.data.total_pages ?? 0;
		if (last > 0 && params.page > last) {
			params.page = last;
		} else if (last === 0 && params.page > 1) {
			params.page = 1;
		}
	});

	/** Matches every cached `GET /job` page, whatever its query. */
	const allJobPages = { queryKey: [{ _id: "jobsListJobs" }] };

	// Collapses bursts of job events into one refetch per second.
	let refetchTimer: ReturnType<typeof setTimeout> | undefined;
	function scheduleRefetch() {
		if (refetchTimer !== undefined) return;
		refetchTimer = setTimeout(() => {
			refetchTimer = undefined;
			void queryClient.invalidateQueries(allJobPages);
		}, 1000);
	}
	$effect(() => () => clearTimeout(refetchTimer));

	/** Refetches every job page now, dropping any pending throttled refetch. */
	async function refetchAll() {
		clearTimeout(refetchTimer);
		refetchTimer = undefined;
		await queryClient.invalidateQueries(allJobPages);
	}

	/** Shows a changed job: patches the visible page when possible, otherwise refetches it. */
	function applyUpdate(job: JobUpdatePayload) {
		if (job.deleting) selected.delete(job.id);
		else if (selected.has(job.id)) selected.set(job.id, job);

		const key = jobsListJobsQueryKey(listOptions);
		const page = queryClient.getQueryData<JobListResponse>(key);
		const patched = page ? patchJobPage(page.items, job, filters) : null;
		if (page && patched) {
			queryClient.setQueryData<JobListResponse>(key, {
				...page,
				items: patched,
			});
		}
		if (!patched) scheduleRefetch();
	}

	useSubscribeEvent({ type: "job:update", handler: applyUpdate });

	// Ticks once a second while any visible job is running, so elapsed times stay live.
	let now = $state(Date.now());
	const hasActive = $derived(rows.some((job) => job.status === "running"));
	$effect(() => {
		if (!hasActive) return;
		now = Date.now();
		const timer = setInterval(() => {
			now = Date.now();
		}, 1000);
		return () => clearInterval(timer);
	});

	// Bulk selection, kept across pages.
	let selecting = $state(false);
	const selected = new SvelteMap<number, Job>();
	const allSelected = $derived(
		rows.length > 0 && rows.every((job) => selected.has(job.id)),
	);
	const someSelected = $derived(
		rows.some((job) => selected.has(job.id)) && !allSelected,
	);
	const cancellableSelected = $derived(
		[...selected.values()].filter(isJobActive),
	);

	function exitSelection() {
		selecting = false;
		selected.clear();
	}

	function togglePage(checked: boolean) {
		for (const job of rows) {
			if (checked) selected.set(job.id, job);
			else selected.delete(job.id);
		}
	}

	function toggleOne(job: Job, checked: boolean) {
		if (checked) selected.set(job.id, job);
		else selected.delete(job.id);
	}

	const deleteJob = createMutation(() => jobsDeleteJobMutation({ client }));
	const updateJob = createMutation(() => jobsUpdateJobMutation({ client }));
	let busy = $state(false);

	async function runBulk(
		ids: number[],
		action: (id: number) => Promise<unknown>,
		verb: { past: string; base: string },
	): Promise<void> {
		busy = true;
		try {
			const results = await Promise.allSettled(ids.map(action));
			const succeeded = results.filter(
				(r) => r.status === "fulfilled",
			).length;
			const failed = ids.length - succeeded;
			if (succeeded > 0)
				toast.success(
					`${verb.past} ${succeeded} job${succeeded === 1 ? "" : "s"}`,
				);
			if (failed > 0)
				toast.error(
					`Failed to ${verb.base} ${failed} job${failed === 1 ? "" : "s"}`,
				);
		} finally {
			busy = false;
		}
	}

	async function handleBulkDelete() {
		const ids = [...selected.keys()];
		if (ids.length === 0) return;
		const confirmed = await confirm({
			title: `Delete ${ids.length} job${ids.length === 1 ? "" : "s"}?`,
			description: "This operation cannot be undone",
			confirmText: "Delete",
			confirmVariant: "destructive",
		});
		if (!confirmed) return;
		await runBulk(
			ids,
			(id) => deleteJob.mutateAsync({ path: { job_id: id } }),
			{ past: "Deleted", base: "delete" },
		);
		exitSelection();
		await refetchAll();
	}

	/** Cancels jobs; a bulk cancel also leaves selection mode and refetches the list. */
	async function cancelJobs(jobs: Job[], bulk = false) {
		if (jobs.length === 0) return;
		const confirmed = await confirm({
			title:
				jobs.length === 1
					? `Cancel ${jobs[0]?.name}?`
					: `Cancel ${jobs.length} jobs?`,
			description: "Cancelled jobs stop processing and cannot be resumed",
			confirmText: "Cancel job",
			confirmVariant: "destructive",
		});
		if (!confirmed) return;
		await runBulk(
			jobs.map((job) => job.id),
			async (id) =>
				applyUpdate(
					await updateJob.mutateAsync({
						body: { id, status: "cancelled" },
					}),
				),
			{ past: "Cancelled", base: "cancel" },
		);
		if (bulk) {
			exitSelection();
			await refetchAll();
		}
	}

	function setSort(key: JobSortKey) {
		if (params.sort === key) {
			params.dir = params.dir === "asc" ? "desc" : "asc";
		} else {
			params.sort = key;
			params.dir = key === "name" ? "asc" : "desc";
		}
		params.page = 1;
	}

	function ariaSort(key: JobSortKey) {
		if (params.sort !== key) return "none";
		return params.dir === "asc" ? "ascending" : "descending";
	}

	function applyFilters(next: JobFilters) {
		params.name = next.name;
		params.status = next.status;
		params.page = 1;
	}
</script>

{#snippet sortButton(label: string, key: JobSortKey)}
	<button
		type="button"
		class="inline-flex items-center gap-1 font-semibold hover:underline"
		onclick={() => setSort(key)}
	>
		{label}
		{#if params.sort === key}
			{#if params.dir === "asc"}
				<ArrowUpIcon class="size-4" />
			{:else}
				<ArrowDownIcon class="size-4" />
			{/if}
		{/if}
	</button>
{/snippet}

{#snippet sortHeader(label: string, key: JobSortKey, className = "")}
	<Table.Head
		scope="col"
		class={className}
		aria-sort={ariaSort(key)}
	>
		{@render sortButton(label, key)}
	</Table.Head>
{/snippet}

<div class="mb-2 flex items-center justify-between gap-2">
	{#if selecting}
		<div class="flex items-center gap-2 rounded-lg border p-1 pl-2">
			<div class="flex items-center gap-2 text-sm">
				<Checkbox
					aria-label="Select All"
					checked={allSelected}
					indeterminate={someSelected}
					onCheckedChange={(checked) => togglePage(checked)}
					disabled={rows.length === 0}
				/>
				<span aria-hidden="true">Select All</span>
				{#if selected.size > 0}
					<span class="text-muted-foreground"
						>({selected.size} selected)</span
					>
				{/if}
			</div>
			<Button
				variant="ghost"
				size="icon-sm"
				aria-label="Exit selection"
				onclick={exitSelection}
			>
				<XIcon />
			</Button>
			<Button
				variant="outline"
				size="icon-sm"
				aria-label="Cancel selected jobs"
				title="Cancel selected jobs"
				disabled={busy || cancellableSelected.length === 0}
				onclick={() => cancelJobs(cancellableSelected, true)}
			>
				<BanIcon />
			</Button>
			<Button
				variant="destructive"
				size="icon-sm"
				aria-label="Delete selected jobs"
				title="Delete selected jobs"
				disabled={busy || selected.size === 0}
				onclick={handleBulkDelete}
			>
				<Trash2Icon />
			</Button>
		</div>
	{:else}
		<Button
			variant="listButton"
			size="sm"
			onclick={() => {
				selecting = true;
			}}
		>
			<Trash2Icon /> Bulk Delete
		</Button>
	{/if}
	<JobFilterDialog
		{filters}
		onApply={applyFilters}
	/>
</div>

<div class="flex min-h-0 flex-1 flex-col overflow-clip rounded-lg border">
	{#if jobsQuery.isPending}
		<div class="flex flex-1 flex-col gap-1">
			<Skeleton class="h-10 w-full" />
			{#each Array(PAGE_SIZE) as _, index (index)}
				<Skeleton class="h-8 w-full" />
			{/each}
		</div>
	{:else if jobsQuery.isError}
		<div class="flex flex-1 items-center justify-center p-4">
			<Alert.Root variant="destructive">
				<Alert.Title>Failed to load jobs</Alert.Title>
				<Alert.Description>Failed to load jobs.</Alert.Description>
			</Alert.Root>
		</div>
	{:else}
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<div
			tabindex="0"
			role="region"
			aria-label="Jobs"
			class="scrollable min-h-0 flex-1 [scrollbar-gutter:stable] overflow-auto"
		>
			<Table.Root
				containerClass="overflow-visible"
				class="border-separate border-spacing-0"
			>
				<Table.Header class="sticky top-0 z-10">
					<Table.Row class="bg-muted">
						{#if selecting}
							<Table.Head class="w-8 pl-4"
								><span class="sr-only">Select</span></Table.Head
							>
						{/if}
						{@render sortHeader("Id", "id", "w-16 pl-4")}
						{@render sortHeader("Name", "name")}
						{@render sortHeader("Status", "status", "w-32")}
						{@render sortHeader("Start Time", "started_at", "w-48")}
						{@render sortHeader("Elapsed", "elapsed", "w-28")}
						{@render sortHeader("Progress", "progress", "w-80")}
						<Table.Head
							scope="col"
							class="w-12 pr-4"
						>
							<Button
								variant="ghost"
								size="icon-xs"
								aria-label="Refresh jobs"
								title="Refresh jobs"
								disabled={jobsQuery.isFetching}
								onclick={() => refetchAll()}
							>
								<RefreshCwIcon
									class={cn(
										jobsQuery.isFetching && "animate-spin",
									)}
								/>
							</Button>
						</Table.Head>
					</Table.Row>
				</Table.Header>
				<Table.Body>
					{#each rows as job (job.id)}
						{@const progress = jobProgress(job)}
						<Table.Row class="bg-alternate-row odd:bg-row">
							{#if selecting}
								<Table.Cell class="pl-4">
									<Checkbox
										aria-label={`Select ${job.name}`}
										checked={selected.has(job.id)}
										onCheckedChange={(checked) =>
											toggleOne(job, checked)}
									/>
								</Table.Cell>
							{/if}
							<Table.Cell class="pl-4">{job.id}</Table.Cell>
							<Table.Cell
								class="max-w-0 truncate"
								title={job.name}>{job.name}</Table.Cell
							>
							<Table.Cell
								><JobStatusBadge
									status={job.status}
								/></Table.Cell
							>
							<Table.Cell
								>{formatTimestamp(job.started_at)}</Table.Cell
							>
							<Table.Cell
								>{formatDuration(
									jobElapsedMs(job, now),
								)}</Table.Cell
							>
							<Table.Cell>
								<div class="flex items-center gap-2">
									<Progress
										value={progress}
										class="h-2 flex-1"
										aria-label={`${job.name} progress`}
									/>
									<span
										class="w-28 text-right text-xs text-muted-foreground tabular-nums"
									>
										{job.completed}/{job.total}
										{#if job.failed > 0}
											<span class="text-destructive"
												>({job.failed} failed)</span
											>
										{/if}
									</span>
								</div>
							</Table.Cell>
							<Table.Cell class="pr-4">
								{#if isJobActive(job)}
									<Button
										variant="ghostDestructive"
										size="icon-sm"
										aria-label={`Cancel ${job.name}`}
										title="Cancel job"
										disabled={busy}
										onclick={() => cancelJobs([job])}
									>
										<BanIcon />
									</Button>
								{/if}
							</Table.Cell>
						</Table.Row>
					{:else}
						<Table.Row>
							<Table.Cell
								colspan={selecting ? 8 : 7}
								class="py-8 text-center text-muted-foreground"
							>
								No jobs found.
							</Table.Cell>
						</Table.Row>
					{/each}
				</Table.Body>
			</Table.Root>
		</div>
		<div
			class="flex items-center justify-between gap-4 border-t bg-muted p-2"
		>
			<span class="text-sm whitespace-nowrap text-muted-foreground">
				{total} job{total === 1 ? "" : "s"}
			</span>
			<Pagination.Root
				count={total}
				perPage={PAGE_SIZE}
				page={Math.min(params.page, Math.max(totalPages, 1))}
				onPageChange={(page) => {
					params.page = page;
				}}
				class="mx-0 w-auto"
			>
				{#snippet children({ pages, currentPage: active })}
					<Pagination.Content>
						<Pagination.Item>
							<Pagination.Previous />
						</Pagination.Item>
						{#each pages as page (page.key)}
							{#if page.type === "ellipsis"}
								<Pagination.Item>
									<Pagination.Ellipsis />
								</Pagination.Item>
							{:else}
								<Pagination.Item>
									<Pagination.Link
										{page}
										isActive={active === page.value}
									/>
								</Pagination.Item>
							{/if}
						{/each}
						<Pagination.Item>
							<Pagination.Next />
						</Pagination.Item>
					</Pagination.Content>
				{/snippet}
			</Pagination.Root>
		</div>
	{/if}
</div>

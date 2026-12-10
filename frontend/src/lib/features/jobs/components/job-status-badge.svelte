<script lang="ts">
	import type { JobStatus } from "#lib/clients/core/types.gen.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { cn } from "#lib/utils.ts";
	import { JOB_STATUS_COLORS } from "../jobs.ts";

	let { status }: { status: JobStatus } = $props();
</script>

<Badge
	variant="outline"
	class={cn("capitalize", JOB_STATUS_COLORS[status])}
	data-status={status}
>
	{status}
</Badge>

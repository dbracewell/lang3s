<script lang="ts">
	import { client } from "#lib/api.ts";
	import { kbRebuildMutation } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { isConflictError } from "#lib/features/common/errors.ts";
	import RefreshCwIcon from "@lucide/svelte/icons/refresh-cw";
	import { createMutation, useQueryClient } from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";

	const user = getUserContext();
	const queryClient = useQueryClient();

	const rebuild = createMutation(() => ({
		...kbRebuildMutation({ client }),
		onSuccess: async () => {
			toast.success("Knowledge Base rebuild started.");
			await queryClient.invalidateQueries();
		},
		onError: (error) => {
			toast.error(
				isConflictError(error)
					? "A Knowledge Base rebuild is already running."
					: "Failed to start Knowledge Base rebuild.",
			);
		},
	}));

	async function handleRebuild() {
		const confirmed = await confirm({
			title: "Rebuild Knowledge Base?",
			description:
				"This will re-cluster entity mentions across all documents in a background job.",
			confirmText: "Rebuild KB",
		});
		if (confirmed) {
			rebuild.mutate({});
		}
	}
</script>

{#if user.can("kb:rebuild")}
	<Button
		variant="outline"
		size="sm"
		type="button"
		disabled={rebuild.isPending}
		onclick={handleRebuild}
	>
		{#if rebuild.isPending}
			<Spinner data-icon="inline-start" />
		{:else}
			<RefreshCwIcon data-icon="inline-start" />
		{/if}
		Rebuild KB
	</Button>
{/if}

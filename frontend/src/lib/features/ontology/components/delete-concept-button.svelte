<script lang="ts">
	import { client } from "#lib/api.ts";
	import { ontologyDeleteConceptMutation } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import { isConflictError } from "#lib/features/ontology/errors.ts";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import { createMutation, useQueryClient } from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";

	let { nodeId }: { nodeId: number } = $props();

	const queryClient = useQueryClient();

	const deleteConcept = createMutation(() => ({
		...ontologyDeleteConceptMutation({ client }),
		onSuccess: async () => {
			toast.success("Concept deleted successfully");
			await queryClient.invalidateQueries();
		},
		onError: (error) =>
			toast.error(
				isConflictError(error)
					? "This concept has child concepts; delete them first"
					: "Failed to delete concept",
			),
	}));

	async function handleDelete(e: MouseEvent) {
		e.stopPropagation();
		const confirmed = await confirm({
			title: "Delete concept?",
			description: "This action cannot be undone.",
			confirmText: "Delete",
			confirmVariant: "destructive",
		});
		if (confirmed) {
			deleteConcept.mutate({ path: { concept_id: nodeId } });
		}
	}
</script>

<div>
	<Button
		variant="ghost"
		class="rounded-md hover:bg-destructive! hover:text-white"
		size="icon-xs"
		type="button"
		disabled={deleteConcept.isPending}
		onclick={handleDelete}
		aria-label="Delete concept"
	>
		{#if deleteConcept.isPending}
			<Spinner />
		{:else}
			<Trash2Icon />
		{/if}
	</Button>
</div>

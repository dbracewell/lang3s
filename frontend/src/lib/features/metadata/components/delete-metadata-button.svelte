<script lang="ts">
	import { client } from "#lib/api.ts";
	import { metadataDeleteMutation } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import Trash2Icon from "@lucide/svelte/icons/trash-2";
	import { createMutation, useQueryClient } from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";

	let { name, id }: { name: string; id: string } = $props();

	const queryClient = useQueryClient();

	const deleteMetadata = createMutation(() => ({
		...metadataDeleteMutation({ client }),
		onSuccess: async () => {
			await queryClient.invalidateQueries();
			toast.success("Successfully deleted metadata");
		},
		onError: () => toast.error("Failed to delete metadata"),
	}));

	async function handleClick() {
		const confirmed = await confirm({
			title: `Are you sure you want to delete ${name}`,
			description: "This operation cannot be undone",
			confirmText: "Delete",
			confirmVariant: "destructive",
		});
		if (confirmed) {
			deleteMetadata.mutate({
				path: {
					metadata_id: id,
				},
			});
		}
	}
</script>

<Button
	type="button"
	variant="ghostDestructive"
	size="icon-sm"
	disabled={deleteMetadata.isPending}
	onclick={handleClick}
	aria-label={`Delete ${name}`}
>
	{#if deleteMetadata.isPending}
		<Spinner />
	{:else}
		<Trash2Icon />
	{/if}
</Button>

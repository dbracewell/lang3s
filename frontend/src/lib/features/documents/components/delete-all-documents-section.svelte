<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsDeleteAllMutation } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { confirm } from "#lib/components/confirmation-dialog/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { isConflictError } from "#lib/features/common/errors.ts";
	import { createMutation, useQueryClient } from "@tanstack/svelte-query";
	import { toast } from "svelte-sonner";

	const user = getUserContext();
	const queryClient = useQueryClient();

	const deleteAll = createMutation(() => ({
		...documentsDeleteAllMutation({ client }),
		onSuccess: async (data) => {
			toast.success(
				data.deleted === 1
					? "Deleted 1 document"
					: `Deleted ${data.deleted} documents`,
			);
			await queryClient.invalidateQueries();
		},
		onError: (error) =>
			toast.error(
				isConflictError(error)
					? "Can't delete while jobs or an analytics rebuild are running"
					: "Failed to delete documents",
			),
	}));

	async function handleDelete() {
		const confirmed = await confirm({
			title: "Delete all documents?",
			description:
				"All documents, annotations, topics and analytics data will be deleted. This cannot be undone.",
			confirmText: "Delete all",
			confirmVariant: "destructive",
		});
		if (confirmed) {
			deleteAll.mutate({});
		}
	}
</script>

{#if user.can("document:delete-all")}
	<section class="flex flex-col gap-4">
		<h2 class="text-lg font-semibold">Danger</h2>
		<div>
			<Button
				variant="destructive"
				type="button"
				disabled={deleteAll.isPending}
				onclick={handleDelete}
			>
				{#if deleteAll.isPending}
					<Spinner />
				{/if}
				Delete all documents
			</Button>
		</div>
	</section>
{/if}

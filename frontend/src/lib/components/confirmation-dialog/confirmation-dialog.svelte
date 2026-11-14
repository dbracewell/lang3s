<script lang="ts">
	import {
		AlertDialog,
		AlertDialogAction,
		AlertDialogCancel,
		AlertDialogContent,
		AlertDialogDescription,
		AlertDialogFooter,
		AlertDialogHeader,
		AlertDialogTitle,
	} from "#lib/components/ui/alert-dialog/index.js";
	import { Spinner } from "#lib/components/ui/spinner/index.js";
	import { confirmationState } from "./confirmation-dialog.svelte.ts";

	const options = $derived(confirmationState.options);
	const pending = $derived(confirmationState.pending);
</script>

<AlertDialog
	open={confirmationState.open}
	onOpenChange={confirmationState.handleOpenChange}
>
	{#if options}
		<AlertDialogContent>
			<AlertDialogHeader>
				<AlertDialogTitle>{options.title}</AlertDialogTitle>
				{#if options.description}
					<AlertDialogDescription
						>{options.description}</AlertDialogDescription
					>
				{/if}
			</AlertDialogHeader>
			<AlertDialogFooter>
				<AlertDialogCancel
					variant={options.cancelVariant ?? "outline"}
					disabled={pending}
					onclick={confirmationState.handleCancel}
				>
					{options.cancelText ?? "Cancel"}
				</AlertDialogCancel>
				<AlertDialogAction
					variant={options.confirmVariant ?? "default"}
					disabled={pending}
					onclick={confirmationState.handleConfirm}
				>
					{#if pending}
						<Spinner />
					{/if}
					{options.confirmText ?? "Confirm"}
				</AlertDialogAction>
			</AlertDialogFooter>
		</AlertDialogContent>
	{/if}
</AlertDialog>

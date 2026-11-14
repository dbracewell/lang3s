import type { ButtonVariant } from "#lib/components/ui/button/index.js";

export type ConfirmOptions = {
	title: string;
	description?: string;
	confirmText?: string;
	cancelText?: string;
	confirmVariant?: ButtonVariant;
	cancelVariant?: ButtonVariant;
	onConfirm?: () => void | Promise<void>;
};

type QueuedConfirmation = {
	options: ConfirmOptions;
	resolve: (confirmed: boolean) => void;
	reject: (reason?: unknown) => void;
};

class ConfirmationDialogState {
	open = $state(false);
	pending = $state(false);
	options = $state<ConfirmOptions | null>(null);

	private current: QueuedConfirmation | null = null;
	private queue: QueuedConfirmation[] = [];

	confirm = (input: ConfirmOptions | string): Promise<boolean> => {
		const options: ConfirmOptions =
			typeof input === "string" ? { title: input } : input;

		return new Promise<boolean>((resolve, reject) => {
			const entry: QueuedConfirmation = { options, resolve, reject };
			if (this.current) {
				this.queue.push(entry);
				return;
			}
			this.present(entry);
		});
	};

	handleConfirm = async () => {
		if (!this.current || this.pending) return;

		const onConfirm = this.current.options.onConfirm;
		if (!onConfirm) {
			this.settle(true);
			return;
		}

		this.pending = true;
		try {
			await onConfirm();
			this.pending = false;
			this.settle(true);
		} catch (error) {
			this.pending = false;
			this.rejectCurrent(error);
		}
	};

	handleCancel = () => {
		if (!this.current || this.pending) return;
		this.settle(false);
	};

	handleOpenChange = (nextOpen: boolean) => {
		if (!nextOpen && this.pending) {
			this.open = true;
			return;
		}

		this.open = nextOpen;
		if (!nextOpen && this.current) {
			this.settle(false);
		}
	};

	private present(entry: QueuedConfirmation) {
		this.current = entry;
		this.options = entry.options;
		this.open = true;
	}

	private settle(confirmed: boolean) {
		const finished = this.current;
		this.current = null;
		this.open = false;
		finished?.resolve(confirmed);
		this.advanceQueue();
	}

	private rejectCurrent(error: unknown) {
		const finished = this.current;
		this.current = null;
		this.open = false;
		finished?.reject(error);
		this.advanceQueue();
	}

	private advanceQueue() {
		const next = this.queue.shift();
		if (!next) return;
		queueMicrotask(() => {
			if (!this.current) {
				this.present(next);
			} else {
				this.queue.unshift(next);
			}
		});
	}
}

export const confirmationState = new ConfirmationDialogState();

/**
 * Opens a confirmation dialog and resolves to `true` if confirmed or `false` if canceled/dismissed.
 */
export const confirm = confirmationState.confirm;

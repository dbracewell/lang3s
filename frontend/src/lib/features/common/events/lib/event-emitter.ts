import { EventEmitter } from "node:events";
import type { EventMessage } from "../schemas.ts";

export const MAX_SSE_LISTENERS = 50;
export const MAX_SSE_LISTENERS_PER_USER = 10;

type MessageListener = (data: EventMessage) => void;

const globalWithEmitter = globalThis as typeof globalThis & {
	sseEmitter?: EventEmitter;
	sseUserCounts?: Map<string, number>;
	sseClosers?: Set<() => void>;
};

if (!globalWithEmitter.sseEmitter) {
	globalWithEmitter.sseEmitter = new EventEmitter();
	globalWithEmitter.sseEmitter.setMaxListeners(MAX_SSE_LISTENERS);
}
if (!globalWithEmitter.sseUserCounts) {
	globalWithEmitter.sseUserCounts = new Map<string, number>();
}
if (!globalWithEmitter.sseClosers) {
	globalWithEmitter.sseClosers = new Set();
}

export const sseEmitter = globalWithEmitter.sseEmitter;
const sseUserCounts = globalWithEmitter.sseUserCounts;
const sseClosers = globalWithEmitter.sseClosers;

/**
 * Adds a stream's message listener. `onClose` must end that stream; `closeSseStreams` calls it. Returns a function
 * that removes both, or null when the server or the user has too many streams.
 */
export function subscribeSse(
	listener: MessageListener,
	userId?: string,
	onClose?: () => void,
): (() => void) | null {
	if (sseEmitter.listenerCount("message") >= MAX_SSE_LISTENERS) return null;
	if (userId) {
		const currentForUser = sseUserCounts.get(userId) ?? 0;
		if (currentForUser >= MAX_SSE_LISTENERS_PER_USER) return null;
		sseUserCounts.set(userId, currentForUser + 1);
	}
	sseEmitter.on("message", listener);
	if (onClose) sseClosers.add(onClose);
	let active = true;
	return () => {
		if (!active) return;
		active = false;
		sseEmitter.off("message", listener);
		if (onClose) sseClosers.delete(onClose);
		if (userId) {
			const remaining = (sseUserCounts.get(userId) ?? 1) - 1;
			if (remaining <= 0) {
				sseUserCounts.delete(userId);
			} else {
				sseUserCounts.set(userId, remaining);
			}
		}
	};
}

export function sseListenerCount(userId?: string): number {
	if (userId) {
		return sseUserCounts.get(userId) ?? 0;
	}
	return sseEmitter.listenerCount("message");
}

/** Ends every open stream, for a server that is shutting down. */
export function closeSseStreams(): void {
	for (const close of [...sseClosers]) close();
}

export function resetSseListenersForTests(): void {
	sseEmitter.removeAllListeners("message");
	sseUserCounts.clear();
	sseClosers.clear();
}

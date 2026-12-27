import { closeSseStreams } from "#lib/features/common/events/lib/event-emitter.ts";
import { stopRedisEventSubscriber } from "#lib/server/redis-events.ts";

/** Below the 10 seconds Docker waits before it kills a container. */
const EXIT_TIMEOUT_MS = 8_000;

function shutdown(): void {
	closeSseStreams();
	stopRedisEventSubscriber();
	// The process ends by itself once adapter-node's server has closed. The timer only covers what keeps it open.
	setTimeout(() => process.exit(0), EXIT_TIMEOUT_MS).unref();
}

/** Ends what would keep the process alive when it is told to stop. adapter-node closes the HTTP server itself. */
export function registerShutdown(): void {
	process.on("SIGTERM", shutdown);
	process.on("SIGINT", shutdown);
}

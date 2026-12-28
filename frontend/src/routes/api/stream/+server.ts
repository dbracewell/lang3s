import {
	MAX_SSE_LISTENERS,
	MAX_SSE_LISTENERS_PER_USER,
	sseListenerCount,
	subscribeSse,
} from "#lib/features/common/events/lib/event-emitter.ts";
import { SESSION_RECHECK_MS } from "#lib/features/common/events/lib/sse-session.ts";
import type { EventMessage } from "#lib/features/common/events/schemas.ts";
import { auth, currentOrigin } from "#lib/server/auth.ts";
import { ensureRedisEventSubscriber } from "#lib/server/redis-events.ts";
import type { RequestHandler } from "./$types";

export const OPTIONS: RequestHandler = async () => {
	return Response.json(
		{},
		{
			headers: {
				"Access-Control-Allow-Origin": currentOrigin(),
				"Access-Control-Allow-Methods": "GET, OPTIONS",
				"Access-Control-Allow-Headers": "*",
			},
		},
	);
};

/**
 * True when the re-checked session is still the one the stream was opened with, for the
 * same user, and that user is not banned.
 */
function sessionStillValid(
	current: Awaited<ReturnType<typeof auth.api.getSession>>,
	sessionId: string | undefined,
	userId: string,
): boolean {
	return (
		current != null &&
		current.session.id === sessionId &&
		current.user.id === userId &&
		!current.user.banned
	);
}

export const GET: RequestHandler = async ({ request, locals }) => {
	const user = locals.user;
	const sessionId = locals.session?.id;
	if (!user) {
		return Response.json({ message: "Unauthorized" }, { status: 401 });
	}
	if (user.banned) {
		return Response.json({ message: "Forbidden" }, { status: 403 });
	}

	if (
		sseListenerCount() >= MAX_SSE_LISTENERS ||
		sseListenerCount(user.id) >= MAX_SSE_LISTENERS_PER_USER
	) {
		return Response.json(
			{ message: "SSE capacity reached" },
			{ status: 503 },
		);
	}

	ensureRedisEventSubscriber();

	// `auth` depends on the current request's origin, so choose it now rather than in the timer below.
	const { api } = auth;

	let cleanup = () => {};
	const stream = new ReadableStream({
		start(controller) {
			let closed = false;
			let heartbeat: ReturnType<typeof setInterval> | undefined;
			let sessionRecheck: ReturnType<typeof setInterval> | undefined;
			let unsubscribe: (() => void) | null = null;
			const encoder = new TextEncoder();
			const abort = () => cleanup();

			cleanup = () => {
				if (closed) return;
				closed = true;
				if (heartbeat) clearInterval(heartbeat);
				if (sessionRecheck) clearInterval(sessionRecheck);
				unsubscribe?.();
				request.signal.removeEventListener("abort", abort);
				try {
					controller.close();
				} catch {
					// Closing an already-closed stream is harmless.
				}
			};

			const enqueue = (value: string) => {
				if (closed) return;
				try {
					controller.enqueue(encoder.encode(value));
				} catch {
					cleanup();
				}
			};

			// Fail closed: a missing, revoked, or banned session, or a failed check, ends the stream.
			const recheckSession = async () => {
				try {
					const current = await api.getSession({
						headers: request.headers,
						query: {
							disableCookieCache: true,
							disableRefresh: true,
						},
					});
					if (!sessionStillValid(current, sessionId, user.id)) {
						cleanup();
					}
				} catch {
					cleanup();
				}
			};

			const onMessage = (data: EventMessage) => {
				if (data.userId == null || data.userId === user.id) {
					enqueue(`data: ${JSON.stringify(data)}\n\n`);
				}
			};

			try {
				unsubscribe = subscribeSse(onMessage, user.id, cleanup);
				if (!unsubscribe) {
					cleanup();
					return;
				}
				request.signal.addEventListener("abort", abort, { once: true });
				enqueue(
					`data: ${JSON.stringify({
						type: "connection:status",
						payload: { status: true },
					} satisfies EventMessage)}\n\n`,
				);
				heartbeat = setInterval(() => enqueue(":\n\n"), 15_000);
				sessionRecheck = setInterval(
					() => void recheckSession(),
					SESSION_RECHECK_MS,
				);
			} catch {
				cleanup();
			}
		},
		cancel() {
			cleanup();
		},
	});

	return new Response(stream, {
		headers: {
			"Content-Type": "text/event-stream",
			"Cache-Control": "no-cache",
			Connection: "keep-alive",
			"X-Accel-Buffering": "no",
		},
	});
};

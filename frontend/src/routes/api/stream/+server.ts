import {
	MAX_SSE_LISTENERS,
	MAX_SSE_LISTENERS_PER_USER,
	sseEmitter,
	sseListenerCount,
	subscribeSse,
} from "#lib/features/common/events/lib/event-emitter.ts";
import {
	checkRateLimit,
	clientIpKey,
} from "#lib/features/common/events/lib/rate-limiter.ts";
import { SESSION_RECHECK_MS } from "#lib/features/common/events/lib/sse-session.ts";
import {
	EventMessageSchema,
	type EventMessage,
} from "#lib/features/common/events/schemas.ts";
import { auth } from "#lib/server/auth.ts";
import { ORIGIN, SYSTEM_KEY } from "$app/env/private";
import { createHash, timingSafeEqual } from "node:crypto";
import type { RequestHandler } from "./$types";

function hashMatch(
	input: string | null,
	expected: string | undefined,
): boolean {
	if (!input || !expected) return false;
	const a = createHash("sha256").update(input).digest();
	const b = createHash("sha256").update(expected).digest();
	return timingSafeEqual(a, b);
}

export const OPTIONS: RequestHandler = async () => {
	return Response.json(
		{},
		{
			headers: {
				"Access-Control-Allow-Origin": ORIGIN,
				"Access-Control-Allow-Methods": "GET, POST, OPTIONS",
				"Access-Control-Allow-Headers": "*",
			},
		},
	);
};

export const POST: RequestHandler = async ({ request, locals }) => {
	const user = locals.user;
	const systemKey = request.headers.get("x-lang3s-system-key");
	const isAuthorizedSystem = hashMatch(systemKey, SYSTEM_KEY);

	if (!user && !isAuthorizedSystem) {
		return Response.json({ message: "Unauthorized" }, { status: 401 });
	}

	const rateKey = isAuthorizedSystem
		? clientIpKey(request.headers.get("x-forwarded-for"))
		: `user:${user!.id}`;

	if (!checkRateLimit(rateKey)) {
		return Response.json(
			{ message: "Too many requests" },
			{ status: 429, headers: { "Retry-After": "60" } },
		);
	}

	let body: unknown;
	try {
		body = await request.json();
	} catch {
		return Response.json({ message: "Bad Request Body" }, { status: 400 });
	}

	const { success, data } = EventMessageSchema.safeParse(body);
	if (success) {
		// Non-system callers can only emit events scoped to their own user ID.
		const scopedMessage: EventMessage = isAuthorizedSystem
			? data
			: { ...data, userId: user!.id };
		sseEmitter.emit("message", scopedMessage);
		return Response.json({ message: "Event accepted" }, { status: 200 });
	}
	return Response.json({ message: "Bad Request Body" }, { status: 400 });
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
					const current = await auth.api.getSession({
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
				unsubscribe = subscribeSse(onMessage, user.id);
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

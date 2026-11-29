import { auth, getPermissionsForRole } from "#lib/server/auth.ts";
import { verifyLimiter } from "#lib/server/rate-limit.ts";
import { hashMatch } from "#lib/server/system-key.ts";
import { SYSTEM_KEY } from "$app/env/private";
import { isIP } from "node:net";
import type { RequestHandler } from "./$types";

/**
 * The client IP the limit keys on. The backend verifies API keys for its own callers, so it sends the system key
 * and the caller's IP in `x-lang3s-client-ip`; only then, and only for a single valid IP, is that header trusted.
 * Anyone else could set it, so otherwise the limit keys on the connection address.
 */
function clientIp(headers: Headers, getClientAddress: () => string): string {
	if (hashMatch(headers.get("x-lang3s-system-key"), SYSTEM_KEY)) {
		const forwarded = headers.get("x-lang3s-client-ip");
		if (forwarded && isIP(forwarded) !== 0) return forwarded;
	}
	return getClientAddress();
}

export const GET: RequestHandler = async ({ request, getClientAddress }) => {
	const limitKey = `ip:${clientIp(request.headers, getClientAddress)}`;
	if (verifyLimiter.isLimited(limitKey)) {
		return Response.json({ valid: false }, { status: 429 });
	}
	verifyLimiter.hit(limitKey);

	const apiKey = request.headers.get("lang3s-api-key");
	if (!apiKey) {
		return Response.json({ valid: false });
	}

	try {
		const data = await auth.api.verifyApiKey({
			headers: request.headers,
			body: {
				key: apiKey,
			},
		});
		if (!data.valid || data.error) {
			return Response.json({ valid: false });
		}

		const session = await auth.api.getSession({
			headers: request.headers,
		});

		if (session == null) {
			return Response.json({ valid: false });
		}

		return Response.json({
			valid: data.valid,
			id: session.user.id,
			role: session.user.role ?? "user",
			permissions: getPermissionsForRole(session.user.role),
		});
	} catch (error) {
		console.error(error);
		return Response.json({ valid: false });
	}
};

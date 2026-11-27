import { auth, getPermissionsForRole } from "#lib/server/auth.ts";
import { verifyLimiter } from "#lib/server/rate-limit.ts";
import type { RequestHandler } from "./$types";

export const GET: RequestHandler = async ({ request, getClientAddress }) => {
	const limitKey = `ip:${getClientAddress()}`;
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

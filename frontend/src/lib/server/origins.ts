/** The origin `entry` names, without a trailing slash or default port. Throws when it is anything but an origin. */
function parseOrigin(entry: string): string {
	const url = URL.parse(entry);
	const isOrigin =
		url !== null &&
		["http:", "https:"].includes(url.protocol) &&
		!url.hostname.includes("*") &&
		// A URL without credentials, path, query or hash is its origin and a slash.
		url.href === `${url.origin}/`;
	if (!isOrigin) {
		throw new Error(
			`ALLOWED_ORIGINS has an entry that is not an http(s) origin such as https://lang3s.example.com: ${JSON.stringify(entry)}`,
		);
	}
	return url.origin;
}

/**
 * The origins in the comma-separated `value`, in order, each once, in the form browsers send. A blank `value` gives
 * only `fallback`, unchanged. Empty entries are ignored.
 */
export function parseAllowedOrigins(
	value: string | undefined,
	fallback: string,
): string[] {
	if (!value?.trim()) return [fallback];
	const entries = value
		.split(",")
		.map((entry) => entry.trim())
		.filter(Boolean);
	if (entries.length === 0) {
		throw new Error("ALLOWED_ORIGINS has no origins");
	}
	return [...new Set(entries.map(parseOrigin))];
}

/**
 * Throws, naming the wrong setting, when the server could not tell which origin a request is for. adapter-node gives
 * every request the origin `ORIGIN` when that is set, and without `PROTOCOL_HEADER` it takes every request for HTTPS.
 */
export function checkOriginSettings({
	allowedOrigins,
	origin,
	protocolHeader,
}: {
	allowedOrigins?: string;
	origin?: string;
	protocolHeader?: string;
}): void {
	if (!allowedOrigins?.trim()) {
		if (!origin) throw new Error("Set ORIGIN or ALLOWED_ORIGINS");
		return;
	}
	if (origin) {
		throw new Error("ORIGIN must not be set when ALLOWED_ORIGINS is set");
	}
	if (!protocolHeader) {
		throw new Error(
			"PROTOCOL_HEADER must be set when ALLOWED_ORIGINS is set",
		);
	}
}

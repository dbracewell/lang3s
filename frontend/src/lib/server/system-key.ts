import { createHash, timingSafeEqual } from "node:crypto";

/**
 * True when `input` equals `expected`, compared in constant time over their SHA-256 digests (so the lengths
 * always match). A missing or empty value on either side never matches, so an unset key authorizes nothing.
 */
export function hashMatch(
	input: string | null,
	expected: string | undefined,
): boolean {
	if (!input || !expected) return false;
	const a = createHash("sha256").update(input).digest();
	const b = createHash("sha256").update(expected).digest();
	return timingSafeEqual(a, b);
}

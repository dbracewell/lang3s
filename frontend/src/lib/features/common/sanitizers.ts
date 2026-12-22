import { pageOffsetSchema } from "#lib/features/common/schemas.ts";

export function sanitizeOffsetParam(raw: string | null): number {
	if (raw === null) {
		return 0;
	}
	const r = pageOffsetSchema.safeParse(raw);
	if (!r.success) {
		return 0;
	}
	return r.data ?? 0;
}

// Strip unsafe C0/DEL control characters (preserving tab, LF, CR) and Unicode bidi overrides.
// Always render the returned string via Svelte text interpolation, never `{@html}`.
/* eslint-disable no-control-regex */
const UNSAFE_TEXT_CHARS =
	/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\u202A-\u202E\u2066-\u2069]/g;
/* eslint-enable no-control-regex */

export function sanitizeText(raw: string): string {
	return raw.replace(UNSAFE_TEXT_CHARS, "");
}

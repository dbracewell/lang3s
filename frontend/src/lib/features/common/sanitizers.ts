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

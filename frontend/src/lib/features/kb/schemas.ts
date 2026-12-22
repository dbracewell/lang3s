import { z } from "zod";

export const MAX_KB_PAGE = 10_000;

export const kbEntityIdSchema = z
	.string()
	.regex(/^\d+$/)
	.transform(Number)
	.pipe(
		z
			.number()
			.int()
			.positive()
			.refine((n) => Number.isSafeInteger(n)),
	);

export function parseKbEntityId(raw: string): number | null {
	const parsed = kbEntityIdSchema.safeParse(raw);
	return parsed.success ? parsed.data : null;
}

export function kbOffsetToPage(offset: number, pageSize: number): number {
	const safeOffset = Math.max(0, offset);
	return Math.min(Math.floor(safeOffset / pageSize) + 1, MAX_KB_PAGE);
}

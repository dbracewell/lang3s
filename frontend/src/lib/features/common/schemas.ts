import z from "zod";

export const pageOffsetSchema = z.coerce
	.number()
	.int()
	.min(0)
	.max(Number.MAX_SAFE_INTEGER)
	.optional();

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

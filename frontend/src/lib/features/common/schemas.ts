import z from "zod";

export const pageOffsetSchema = z.coerce
	.number()
	.int()
	.min(0)
	.max(Number.MAX_SAFE_INTEGER)
	.optional();

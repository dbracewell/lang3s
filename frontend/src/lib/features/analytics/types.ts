import type { EntityCountOrderBy } from "#lib/clients/core/index.ts";

export const ORDER_BY_MAP = {
	mention_count: true,
	sentence_count: true,
	document_count: true,
	mentions_per_document: true,
} as const satisfies Record<EntityCountOrderBy, true>;

export const isValidOrderBy = (
	value: string | null,
): value is EntityCountOrderBy => {
	if (value === null) return false;
	return Object.hasOwn(ORDER_BY_MAP, value);
};

import type { KbEntityOrderBy } from "#lib/clients/core/types.gen.ts";
import {
	AnnotationColors,
	DEFAULT_ONTOLOGY_COLOR,
} from "#lib/features/common/constants.ts";

export const KB_ORDER_BY_VALUES: readonly KbEntityOrderBy[] = [
	"mention_count",
	"document_count",
	"canonical_name",
];

export function isValidKbOrderBy(
	value: string | null,
): value is KbEntityOrderBy {
	return (
		value !== null &&
		(KB_ORDER_BY_VALUES as readonly string[]).includes(value)
	);
}

export function getOntologyBadgeClass(color?: string | null): string {
	if (color != null && Object.hasOwn(AnnotationColors, color)) {
		return AnnotationColors[color];
	}
	return AnnotationColors[DEFAULT_ONTOLOGY_COLOR];
}

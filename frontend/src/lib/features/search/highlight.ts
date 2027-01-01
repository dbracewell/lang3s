import type { TextRange } from "#lib/clients/core/types.gen.ts";
import { sanitizeText } from "#lib/features/common/sanitizers.ts";

export type TextPart = { text: string; highlighted: boolean };

/**
 * Splits `text` into plain and highlighted parts, sanitized and ready to render as text.
 *
 * `ranges` count code points, as the API does, while JavaScript strings count UTF-16 units. They may
 * overlap, be unsorted, or reach outside the text.
 */
export function splitByRanges(
	text: string,
	ranges: readonly TextRange[],
): TextPart[] {
	const points = [...text];
	const highlighted = points.map(() => false);
	for (const { start, end } of ranges) {
		// `fill` counts negative positions from the end.
		highlighted.fill(true, Math.max(0, start), Math.max(0, end));
	}

	const parts: TextPart[] = [];
	let start = 0;
	for (let end = 1; end <= points.length; end++) {
		if (highlighted[end] === highlighted[start]) continue;
		// Sanitize last, because the ranges count the characters this removes.
		const part = sanitizeText(points.slice(start, end).join(""));
		if (part !== "") {
			parts.push({ text: part, highlighted: highlighted[start] });
		}
		start = end;
	}
	return parts;
}

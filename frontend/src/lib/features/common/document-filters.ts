import { z } from "zod";
import { kbEntityIdSchema } from "#lib/features/common/schemas.ts";

/** A topic name `GET /doc` can filter by. zod counts code points here, as the API does. */
export const topicFilterSchema = z.string().min(1).max(255);

/** Which documents `/documents` lists. A document must match every filter given. */
export type DocumentFilters = { topic?: string; kbId?: number };

/** Reads the filters from the URL of `/documents`. Invalid values are left out. */
export function parseDocumentFilters(
	params: Pick<URLSearchParams, "get">,
): DocumentFilters {
	return {
		topic: topicFilterSchema.safeParse(params.get("topic")).data,
		kbId: kbEntityIdSchema.safeParse(params.get("kb_id")).data,
	};
}

/** The query string, with its `?`, that opens `/documents` with `filters`. Empty without filters. */
export function documentFilterQuery({
	topic,
	kbId,
}: DocumentFilters): "" | `?${string}` {
	const params = new URLSearchParams();
	if (topic !== undefined) params.set("topic", topic);
	if (kbId !== undefined) params.set("kb_id", String(kbId));
	return params.size > 0 ? `?${params}` : "";
}

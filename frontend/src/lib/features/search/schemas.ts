import { z } from "zod";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";

/** The longest query the API accepts, in code points. */
export const MAX_SEARCH_QUERY_LENGTH = 500;
/** The highest page number (`cursor`) the API accepts. */
const MAX_SEARCH_PAGE = 1_000_000;
const MAX_OFFSET = (MAX_SEARCH_PAGE - 1) * PAGE_SIZE;

export const SEARCH_TABS = [
	"documents",
	"sentences",
	"topics",
	"entities",
] as const;
export type SearchTab = (typeof SEARCH_TABS)[number];

/** What the URL of `/search` holds. */
export type SearchState = {
	q: string;
	tab: SearchTab;
	offset: number;
	/** Search by words only, not also by meaning. */
	wordsOnly: boolean;
};

/** A query that is not too long. zod counts code points here, as the API does. */
export const searchQuerySchema = z.string().max(MAX_SEARCH_QUERY_LENGTH);
const tabSchema = z.enum(SEARCH_TABS);
const keywordModeSchema = z.literal("keyword");

/** Reads the search from the URL of `/search`. Invalid values become the default. */
export function parseSearchState(
	params: Pick<URLSearchParams, "get">,
): SearchState {
	return {
		q: (params.get("q") ?? "").trim(),
		tab: tabSchema.safeParse(params.get("tab")).data ?? "documents",
		offset: Math.min(sanitizeOffsetParam(params.get("offset")), MAX_OFFSET),
		wordsOnly: keywordModeSchema.safeParse(params.get("mode")).success,
	};
}

/** The query string, with its `?`, that opens `/search` with this search. Defaults are left out. */
export function searchStateQuery({
	q,
	tab = "documents",
	offset = 0,
	wordsOnly = false,
}: Pick<SearchState, "q"> & Partial<SearchState>): "" | `?${string}` {
	const params = new URLSearchParams();
	if (q !== "") params.set("q", q);
	if (tab !== "documents") params.set("tab", tab);
	if (offset > 0) params.set("offset", String(offset));
	if (wordsOnly) params.set("mode", "keyword");
	return params.size > 0 ? `?${params}` : "";
}

import { z } from "zod";
import type { DocumentSearchRequest } from "#lib/clients/core/types.gen.ts";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
import { kbEntityIdSchema } from "#lib/features/common/schemas.ts";
import { similarExampleParam } from "#lib/features/common/search-links.ts";

/** The longest query the API accepts, in code points. */
export const MAX_SEARCH_QUERY_LENGTH = 500;
/** The most criteria the API accepts, with the text of the search box. */
export const MAX_SEARCH_CRITERIA = 20;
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

/** One thing to look for in documents. They must match all `required` criteria. */
export type SearchCriterion =
	| { type: "text"; q: string; required: boolean }
	| { type: "topic"; name: string; required: boolean }
	| { type: "kb_entity"; kbEntityId: number; required: boolean }
	| { type: "similar_document"; documentId: string; required: boolean }
	| {
			type: "similar_sentence";
			sentenceId: string;
			/** The document of the sentence, which the API can only return as a whole. */
			documentId: string;
			required: boolean;
	  };

/** What the URL of `/search` holds. */
export type SearchState = {
	/** The text of the search box. */
	q: string;
	/** Whether documents must match `q`. */
	required: boolean;
	/** The criteria that were added to `q`. */
	criteria: SearchCriterion[];
	tab: SearchTab;
	offset: number;
	/** Search by words only, not also by meaning. */
	wordsOnly: boolean;
};

/** A query that is not too long. zod counts code points here, as the API does. */
export const searchQuerySchema = z.string().max(MAX_SEARCH_QUERY_LENGTH);
const tabSchema = z.enum(SEARCH_TABS);
const keywordModeSchema = z.literal("keyword");

const criterionTextSchema = z.string().trim().min(1).pipe(searchQuerySchema);
/** Not trimmed, because names and ids must match exactly. */
const exactTextSchema = z.string().refine((text) => text.trim() !== "");

/** The `c` parameter of a criterion, such as `topic!:Climate`. The `!` marks it as required. */
function criterionParam(criterion: SearchCriterion): string {
	const mark = criterion.required ? "!" : "";
	switch (criterion.type) {
		case "text":
			return `text${mark}:${criterion.q}`;
		case "topic":
			return `topic${mark}:${criterion.name}`;
		case "kb_entity":
			return `entity${mark}:${criterion.kbEntityId}`;
		case "similar_document":
		case "similar_sentence":
			return similarExampleParam(criterion, criterion.required);
	}
}

function parseCriterion(param: string): SearchCriterion | undefined {
	const [, kind, mark, value = ""] =
		/^(text|topic|entity|document|sentence)(!?):(.*)$/s.exec(param) ?? [];
	const required = mark === "!";
	if (kind === "text") {
		const q = criterionTextSchema.safeParse(value).data;
		return q === undefined ? undefined : { type: "text", q, required };
	}
	if (kind === "topic") {
		const name = exactTextSchema.safeParse(value).data;
		return name === undefined
			? undefined
			: { type: "topic", name, required };
	}
	if (kind === "document") {
		const documentId = exactTextSchema.safeParse(value).data;
		return documentId === undefined
			? undefined
			: { type: "similar_document", documentId, required };
	}
	if (kind === "sentence") {
		const [, sentence, document] = /^([^/]*)\/(.*)$/s.exec(value) ?? [];
		const sentenceId = exactTextSchema.safeParse(sentence).data;
		const documentId = exactTextSchema.safeParse(document).data;
		return sentenceId === undefined || documentId === undefined
			? undefined
			: { type: "similar_sentence", sentenceId, documentId, required };
	}
	const kbEntityId = kbEntityIdSchema.safeParse(value).data;
	return kbEntityId === undefined
		? undefined
		: { type: "kb_entity", kbEntityId, required };
}

/** The same for two criteria that look for the same thing. */
export function criterionKey(criterion: SearchCriterion): string {
	return criterionParam({ ...criterion, required: false });
}

/** Merges duplicates into the first. The result is required if any of them was. */
function mergeDuplicates(criteria: SearchCriterion[]): SearchCriterion[] {
	const merged = new Map<string, SearchCriterion>();
	for (const criterion of criteria) {
		const key = criterionKey(criterion);
		const required = criterion.required || !!merged.get(key)?.required;
		merged.set(key, { ...criterion, required });
	}
	return [...merged.values()];
}

/** The criteria of a document search, in the order in which they are sent: the search box, then the others. */
export function listCriteria({
	q,
	required,
	criteria,
}: Pick<SearchState, "q" | "required" | "criteria">): SearchCriterion[] {
	return q === "" ? criteria : [{ type: "text", q, required }, ...criteria];
}

/** Reads the search from the URL of `/search`. Invalid values become the default or are left out. */
export function parseSearchState(
	params: Pick<URLSearchParams, "get" | "getAll">,
): SearchState {
	const q = (params.get("q") ?? "").trim();
	const all = mergeDuplicates(
		listCriteria({
			q,
			required: params.get("q_required") === "true",
			criteria: params
				.getAll("c")
				.flatMap((param) => parseCriterion(param) ?? []),
		}),
	);
	const added = q === "" ? all : all.slice(1);
	return {
		q,
		required: q !== "" && all[0].required,
		criteria: added.slice(0, MAX_SEARCH_CRITERIA),
		tab: tabSchema.safeParse(params.get("tab")).data ?? "documents",
		offset: Math.min(sanitizeOffsetParam(params.get("offset")), MAX_OFFSET),
		wordsOnly: keywordModeSchema.safeParse(params.get("mode")).success,
	};
}

/** The query string, with its `?`, that opens `/search` with this search. Defaults are left out. */
export function searchStateQuery({
	q,
	required = false,
	criteria = [],
	tab = "documents",
	offset = 0,
	wordsOnly = false,
}: Pick<SearchState, "q"> & Partial<SearchState>): "" | `?${string}` {
	const params = new URLSearchParams();
	if (q !== "") params.set("q", q);
	if (q !== "" && required) params.set("q_required", "true");
	for (const criterion of criteria) {
		params.append("c", criterionParam(criterion));
	}
	if (tab !== "documents") params.set("tab", tab);
	if (offset > 0) params.set("offset", String(offset));
	if (wordsOnly) params.set("mode", "keyword");
	return params.size > 0 ? `?${params}` : "";
}

export function hasCriterion(
	search: SearchState,
	criterion: SearchCriterion,
): boolean {
	const key = criterionKey(criterion);
	return listCriteria(search).some((each) => criterionKey(each) === key);
}

export function isFull(search: SearchState): boolean {
	return listCriteria(search).length >= MAX_SEARCH_CRITERIA;
}

/** The search with `criterion` at the end. The same object if it is already there or the search is full. */
export function addCriterion(
	search: SearchState,
	criterion: SearchCriterion,
): SearchState {
	if (isFull(search) || hasCriterion(search, criterion)) return search;
	return { ...search, criteria: [...search.criteria, criterion] };
}

/** Where the criterion at a position of `listCriteria` is in `criteria`. Negative for the search box. */
const addedIndex = (search: SearchState, position: number) =>
	search.q === "" ? position : position - 1;

/** What changes when the criterion at `position` of `listCriteria` is removed. */
export function removeCriterion(
	search: SearchState,
	position: number,
): Partial<SearchState> {
	const index = addedIndex(search, position);
	return index < 0
		? { q: "", required: false }
		: { criteria: search.criteria.filter((_, other) => other !== index) };
}

/** What changes when the criterion at `position` of `listCriteria` becomes required or optional. */
export function requireCriterion(
	search: SearchState,
	position: number,
	required: boolean,
): Partial<SearchState> {
	const index = addedIndex(search, position);
	return index < 0
		? { required }
		: {
				criteria: search.criteria.map((criterion, other) =>
					other === index ? { ...criterion, required } : criterion,
				),
			};
}

/** The criteria as the API takes them. */
export function toApiCriteria(
	criteria: SearchCriterion[],
	mode: "keyword" | "hybrid",
): DocumentSearchRequest["criteria"] {
	return criteria.map((criterion) => {
		const { type, required } = criterion;
		switch (type) {
			case "text":
				return { ...criterion, mode };
			case "topic":
				return criterion;
			case "kb_entity":
				return { type, kb_entity_id: criterion.kbEntityId, required };
			case "similar_document":
				return { type, document_id: criterion.documentId, required };
			case "similar_sentence":
				return { type, sentence_id: criterion.sentenceId, required };
		}
	});
}

/** Splits a 422 of the document search into the position of the criterion, if it names one, and the reason. */
export function parseRejection(detail: string): {
	position?: number;
	message: string;
} {
	const match = /^criteria\[(\d+)\]: (.*)$/s.exec(detail);
	return match
		? { position: Number(match[1]), message: match[2] }
		: { message: detail };
}

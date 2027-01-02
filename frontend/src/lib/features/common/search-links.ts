/** A document, or one of its sentences, to find similar documents for. */
export type SimilarExample = { documentId: string; sentenceId?: string };

/** The `c` parameter of `/search` for an example. The `!` marks it as required. */
export function similarExampleParam(
	{ documentId, sentenceId }: SimilarExample,
	required = false,
): string {
	const mark = required ? "!" : "";
	return sentenceId === undefined
		? `document${mark}:${documentId}`
		: `sentence${mark}:${sentenceId}/${documentId}`;
}

/** The query string that opens `/search` with the example as the only criterion. */
export function similarSearchQuery(example: SimilarExample): `?${string}` {
	return `?${new URLSearchParams({ c: similarExampleParam(example) })}`;
}

/** The query string that opens a document at a sentence. */
export function documentSentenceQuery(sentenceId: string): `?${string}` {
	return `?${new URLSearchParams({ sentence: sentenceId })}`;
}

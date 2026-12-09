import { goto } from "$app/navigation";
import { page } from "$app/state";
import { untrack } from "svelte";
import { useOntology } from "./context.ts";

/**
 * Mirrors the ontology selector's current node into the `?path=` search param
 * (via shallow navigation) so the selection is linkable. Call from a component
 * rendered inside `OntologySelector.Provider`.
 *
 * @param basePath resolved pathname of the page, e.g. `resolve("/(main)/system/ontology/editor")`
 */
export function useSyncPathParam(basePath: string, param = "path") {
	const ctx = useOntology();

	$effect(() => {
		const nextPath = ctx.currentNode?.path ?? "";
		const rootNode = ctx.rootNode;

		untrack(() => {
			// Shallow navigation leaves `page.url` untouched; the latest URL lives in `page.shallow`.
			const url = page.shallow?.url ?? page.url;
			const currentParam = url.searchParams.get(param) ?? rootNode;
			const target =
				!nextPath || nextPath === rootNode ? rootNode : nextPath;
			if (currentParam === target) return;

			const href =
				target === rootNode
					? basePath
					: `${basePath}?${param}=${encodeURIComponent(target)}`;
			// eslint-disable-next-line svelte/no-navigation-without-resolve
			void goto(href, {
				shallow: true,
				replace: true,
				state: page.state,
			});
		});
	});
}

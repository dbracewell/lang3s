import type {
	IsolatedOntologyEntry,
	Lang3sNlpOntologyCoreOntologyMapping,
	OntologyFrontEnd,
	OntologyProperty,
} from "#lib/clients/core/types.gen.ts";
import { getContext, setContext } from "svelte";

export type SectionItem = {
	hasChildren: boolean;
	id: number;
	name: string;
	path: string;
	description: string;
	color: string;
	parent_id?: number;
	mappings?: Array<Lang3sNlpOntologyCoreOntologyMapping>;
	properties?: {
		[p: string]: OntologyProperty;
	};
};

export type Section = SectionItem[];

export type SetCheckedNodesFn = (
	updater: string[] | ((prev: string[]) => string[]),
) => void;

export type OntologyInfo = {
	readonly ontology?: OntologyFrontEnd;
	readonly breadcrumbs: string[];
	readonly rootNode: string;
	readonly current: string;
	readonly currentNode?: IsolatedOntologyEntry;
	readonly checkedNodes: string[];
	readonly setCheckedNodes?: SetCheckedNodesFn;
	readonly setCurrent: (value: string) => void;
	readonly sections: Section[];
};

const ONTOLOGY_CONTEXT_KEY = Symbol.for("lang3s:ontology");

export function setOntologyContext(info: OntologyInfo): OntologyInfo {
	return setContext(ONTOLOGY_CONTEXT_KEY, info);
}

export function useOntology(): OntologyInfo {
	const context = getContext<OntologyInfo | undefined>(ONTOLOGY_CONTEXT_KEY);
	if (!context) {
		throw new Error("useOntology must be used within an OntologyProvider");
	}
	return context;
}

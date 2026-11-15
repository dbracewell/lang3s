import OntologySelectorBreadCrumbs from "./ontology-selector-breadcrumbs.svelte";
import OntologySelectorContainer from "./ontology-selector-container.svelte";
import OntologySelectorProvider from "./ontology-selector-provider.svelte";
import OntologySelectorSections from "./ontology-selector-sections.svelte";
import OntologySelectorSelectedInformation from "./ontology-selector-selected-information.svelte";
import OntologySelectorSelectionSummary from "./ontology-selector-selected-summary.svelte";

export {
	setOntologyContext,
	useOntology,
	type OntologyInfo,
	type Section,
	type SectionItem,
	type SetCheckedNodesFn,
} from "./context.svelte.ts";

export const OntologySelector = {
	Provider: OntologySelectorProvider,
	Container: OntologySelectorContainer,
	BreadCrumbs: OntologySelectorBreadCrumbs,
	Sections: OntologySelectorSections,
	SelectionSummary: OntologySelectorSelectionSummary,
	SelectedInformation: OntologySelectorSelectedInformation,
};

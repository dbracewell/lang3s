import {
	CONCEPT_COLORS,
	DEFAULT_ONTOLOGY_COLOR,
} from "#lib/features/common/constants.ts";

/**
 * The CSS colour of an ontology concept colour name, for example `var(--color-green-500)`. Unknown
 * names get the default ontology colour, so an untrusted name never reaches the CSS value.
 *
 * Tailwind only emits the theme variables it sees in use. The class names in `AnnotationColors`
 * use the 500 shade of every concept colour, which keeps these variables available.
 */
export function conceptColor(name?: string | null): string {
	const known =
		CONCEPT_COLORS.find((color) => color === name) ??
		DEFAULT_ONTOLOGY_COLOR;
	const hue = known === "SKYBLUE" ? "sky" : known.toLowerCase();
	return `var(--color-${hue}-500)`;
}

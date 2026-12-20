export const PAGE_SIZE = 20;

export const DEFAULT_ENTITY_TYPES = [
	"ALL.Entity.Physical",
	"ALL.Entity.Abstract.Social_And_Collective",
];

export const ONTOLOGY_ROOT = "ALL";

export const DEFAULT_ONTOLOGY_COLOR = "YELLOW";
export const DEFAULT_MIN_SIMILARITY = 0.65;
export const ONTOLOGY_ENTITY_ROOT = "ALL.Entity";

export const AnnotationColors: Record<string, string> = {
	BLUE: "border-blue-500 bg-blue-100 after:bg-blue-500 outline-blue-500",
	RED: "border-red-500 bg-red-100 after:bg-red-500 outline-red-500",
	GREEN: "border-green-500 bg-green-100 after:bg-green-500 outline-green-500",
	YELLOW: "border-yellow-500 bg-yellow-100 after:bg-yellow-500 outline-yellow-500",
	GRAY: "border-gray-500 bg-gray-100 after:bg-gray-500 outline-gray-500",
	INDIGO: "border-indigo-500 bg-indigo-100 after:bg-indigo-500 outline-indigo-500",
	PURPLE: "border-purple-500 bg-purple-100 after:bg-purple-500 outline-purple-500",
	SLATE: "border-slate-500 bg-slate-100 after:bg-slate-500 outline-slate-500",
	PINK: "border-pink-500 bg-pink-100 after:bg-pink-500 outline-pink-500",
	LIME: "border-lime-500 bg-lime-100 after:bg-lime-500 outline-lime-500",
	SKYBLUE: "border-sky-500 bg-sky-100 after:bg-sky-500 outline-sky-500",
	AMBER: "border-amber-500 bg-amber-100 after:bg-amber-500 outline-amber-500",
	ORANGE: "border-orange-500 bg-orange-100 after:bg-orange-500 outline-orange-500",
	CYAN: "border-cyan-500 bg-cyan-100 after:bg-cyan-500 outline-cyan-500",
	EMERALD:
		"border-emerald-500 bg-emerald-100 after:bg-emerald-500 outline-emerald-500",
	FUCHSIA:
		"border-fuchsia-500 bg-fuchsia-100 after:bg-fuchsia-500 outline-fuchsia-500",
	TEAL: "border-teal-500 bg-teal-100 after:bg-teal-500 outline-teal-500",
	ROSE: "border-rose-500 bg-rose-100 after:bg-rose-500 outline-rose-500",
	STONE: "border-stone-500 bg-stone-100 after:bg-stone-500 outline-stone-500",
};

/** Concept colors the backend accepts (`lang3s.core.constants.COLOR_NAMES`). */
export const CONCEPT_COLORS: readonly string[] = [
	"BLUE",
	"RED",
	"GREEN",
	"YELLOW",
	"GRAY",
	"INDIGO",
	"PURPLE",
	"SLATE",
	"PINK",
	"LIME",
	"SKYBLUE",
	"AMBER",
	"ORANGE",
	"CYAN",
	"EMERALD",
	"FUCHSIA",
	"TEAL",
	"ROSE",
	"STONE",
];

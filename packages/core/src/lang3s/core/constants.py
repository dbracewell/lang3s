"""Predefined color palettes and system-wide constants.

Defines standardized color naming schemes used for categorical visualization,
such as Named Entity Recognition (NER) tag highlighting, category labeling,
and UI accent mapping.
"""

# Standard named color palette used for entity highlighting and UI categorization.
COLOR_NAMES: list[str] = [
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
]

# Web-safe/Tailwind-compatible color names ensuring high contrast and legibility across themes.
# Notice "SKY" is used in place of "SKYBLUE" to match standard Tailwind CSS color palettes.
SAFE_COLOR_NAMES: list[str] = [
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
    "SKY",
    "AMBER",
    "ORANGE",
    "CYAN",
    "EMERALD",
    "FUCHSIA",
    "TEAL",
    "ROSE",
    "STONE",
]

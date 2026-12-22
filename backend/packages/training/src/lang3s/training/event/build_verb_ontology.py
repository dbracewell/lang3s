#!/usr/bin/env python3
"""Clean, validated FrameNet-to-verb-ontology hierarchy builder.

Organizes verbal/eventive FrameNet 1.7 frames into a four-root ontology hierarchy:
  - Process
  - Event
  - Relation
  - State

Enforces three invariants against NLTK's FrameNet 1.7 corpus:
  1. Every mapped FrameNet frame exists in FrameNet 1.7.
  2. Every mapped FrameNet frame contains at least one verb (``.v``) lexical unit
     (filtering out concrete-noun and pure-adjective frames like ``BUILDINGS``,
     ``FASTENER``, ``SHAPES``, and ``ORGANIZATION``).
  3. Every mapped FrameNet frame belongs to exactly one ontology leaf (no duplicates).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import click

# ==============================================================================
# CLEANED ONTOLOGY HIERARCHY DEFINITION
# ==============================================================================

ONTOLOGY_HIERARCHY: dict[str, dict[str, Any]] = {
    "Process": {
        "name": "Process",
        "description": (
            "Processes are dynamic, unfolding happenings that involve change, activity, or transformation over time."
        ),
        "children": [
            {
                "name": "Change",
                "description": "Represents transformations in state, structure, form, or function.",
                "children": [
                    {
                        "name": "Change_of_state",
                        "description": "Changes that modify an entity's physical, functional, or abstract state.",
                        "children": [],
                        "mappings": [
                            "ABSORB_HEAT",
                            "APPLY_HEAT",
                            "BECOMING",
                            "BECOMING_DRY",
                            "BECOMING_SEPARATED",
                            "BECOMING_VISIBLE",
                            "CAUSE_CHANGE",
                            "CAUSE_CHANGE_OF_CONSISTENCY",
                            "CAUSE_CHANGE_OF_PHASE",
                            "CAUSE_CHANGE_OF_POSITION_ON_A_SCALE",
                            "CAUSE_CHANGE_OF_STRENGTH",
                            "CAUSE_EXPANSION",
                            "CAUSE_TEMPERATURE_CHANGE",
                            "CAUSE_TO_AMALGAMATE",
                            "CAUSE_TO_BE_DRY",
                            "CAUSE_TO_BE_INCLUDED",
                            "CAUSE_TO_BE_SHARP",
                            "CAUSE_TO_BE_WET",
                            "CAUSE_TO_FRAGMENT",
                            "CAUSE_TO_MAKE_PROGRESS",
                            "CAUSE_TO_RESUME",
                            "CAUSE_TO_ROT",
                            "CAUSE_TO_WAKE",
                            "CHANGE_ACCESSIBILITY",
                            "CHANGE_DIRECTION",
                            "CHANGE_OF_CONSISTENCY",
                            "CHANGE_OF_PHASE",
                            "CHANGE_OF_QUANTITY_OF_POSSESSION",
                            "CHANGE_OF_TEMPERATURE",
                            "CHANGE_OPERATIONAL_STATE",
                            "CHANGE_POSITION_ON_A_SCALE",
                            "CHANGE_POSTURE",
                            "CHANGE_RESISTANCE",
                            "CORRODING",
                            "CORRODING_CAUSED",
                            "DOUGH_RISING",
                            "ECLIPSE",
                            "EXPANSION",
                            "FILLING",
                            "FIRE_BURNING",
                            "FIRE_GOING_OUT",
                            "FLUIDIC_MOTION",
                            "GO_INTO_SHAPE",
                            "GRINDING",
                            "MANIPULATE_INTO_SHAPE",
                            "NUCLEAR_PROCESS",
                            "PROCESSING_MATERIALS",
                            "PUTTING_OUT_FIRE",
                            "REJUVENATION",
                            "REMOVING",
                            "RESHAPING",
                            "ROTTING",
                            "SOAKING",
                            "TRANSITION_TO_A_QUALITY",
                            "TRANSITION_TO_A_SITUATION",
                            "TRANSITION_TO_STATE",
                            "UNDERGO_CHANGE",
                            "UNDERGO_TRANSFORMATION",
                        ],
                    },
                    {
                        "name": "Creation",
                        "description": (
                            "Processes that bring new entities, structures, or configurations into existence."
                        ),
                        "children": [],
                        "mappings": [
                            "BUILDING",
                            "COMING_TO_BE",
                            "COOKING_CREATION",
                            "CREATE_PHYSICAL_ARTWORK",
                            "CREATE_REPRESENTATION",
                            "CREATING",
                            "INTENTIONALLY_CREATE",
                            "KNOT_CREATION",
                            "MANUFACTURING",
                            "PLANTING",
                            "PRODUCT_DEVELOPMENT",
                            "PUBLISHING",
                            "RECORDING",
                            "TEXT_CREATION",
                        ],
                    },
                    {
                        "name": "Destruction",
                        "description": (
                            "Processes that degrade, dismantle, or eliminate an entity or its functionality."
                        ),
                        "children": [],
                        "mappings": [
                            "ABANDONMENT",
                            "BREAKING_APART",
                            "BREAKING_OFF",
                            "DESTROYING",
                            "DETONATE_EXPLOSIVE",
                            "ENDANGERING",
                            "ERASING",
                            "RENDER_NONFUNCTIONAL",
                            "THWARTING",
                        ],
                    },
                    {
                        "name": "Collection",
                        "description": "Actions that gather items into a single location or group.",
                        "children": [],
                        "mappings": [
                            "AMALGAMATION",
                            "AMASSING",
                            "ASSEMBLE",
                            "GATHERING_UP",
                            "PROLIFERATING_IN_NUMBER",
                        ],
                    },
                    {
                        "name": "Killing",
                        "description": "A subtype of destruction involving termination of life.",
                        "children": [],
                        "mappings": [
                            "DEATH",
                            "KILLING",
                            "SACRIFICING_FOR",
                        ],
                    },
                    {
                        "name": "Placement",
                        "description": "Processes that relocate or position items.",
                        "children": [],
                        "mappings": [
                            "ARRANGING",
                            "LOCATING",
                            "PASSING",
                            "PLACING",
                            "SETTING_OUT",
                            "STORING",
                        ],
                    },
                    {
                        "name": "Replacement",
                        "description": "Processes that remove one entity and substitute another.",
                        "children": [],
                        "mappings": [
                            "REPLACING",
                            "TAKE_PLACE_OF",
                        ],
                    },
                    {
                        "name": "Initiation",
                        "description": "Processes that start, launch, or resume an activity or process.",
                        "children": [],
                        "mappings": [
                            "ACTIVITY_START",
                            "ACTIVITY_ONGOING",
                            "PROCESS_START",
                            "PROCESS_CONTINUE",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Interaction",
                "description": "Physical or mechanical actions in which an agent manipulates objects.",
                "children": [
                    {
                        "name": "Manipulation",
                        "description": "Hands-on interaction altering object configuration.",
                        "children": [],
                        "mappings": [
                            "BODY_MOVEMENT",
                            "FRICTION",
                            "MANIPULATION",
                            "ROPE_MANIPULATION",
                        ],
                    },
                    {
                        "name": "Attaching",
                        "description": "Processes that fasten or connect entities.",
                        "children": [],
                        "mappings": [
                            "ATTACHING",
                            "BECOMING_ATTACHED",
                            "BEING_ATTACHED",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Biological",
                "description": "Processes grounded in bodily function or physiological needs.",
                "children": [
                    {
                        "name": "Ingestion",
                        "description": "Taking substances into the body.",
                        "children": [],
                        "mappings": [
                            "BREATHING",
                            "INGESTION",
                            "INGEST_SUBSTANCE",
                        ],
                    },
                    {
                        "name": "Body_care",
                        "description": "Actions maintaining bodily condition.",
                        "children": [],
                        "mappings": [
                            "DRESSING",
                            "UNDRESSING",
                        ],
                    },
                    {
                        "name": "Grooming",
                        "description": "Maintenance of personal appearance.",
                        "children": [],
                        "mappings": [
                            "GROOMING",
                        ],
                    },
                    {
                        "name": "Birth",
                        "description": "Biological reproduction and giving birth.",
                        "children": [],
                        "mappings": [
                            "GIVING_BIRTH",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Motion",
                "description": "Processes involving movement or displacement.",
                "children": [
                    {
                        "name": "Self_motion",
                        "description": "Movement or travel of an entity from one place to another.",
                        "children": [],
                        "mappings": [
                            "ARRIVING",
                            "COTHEME",
                            "DEPARTING",
                            "LIGHT_MOVEMENT",
                            "MOTION",
                            "MOTION_DIRECTIONAL",
                            "MOTION_NOISE",
                            "MOVING_IN_PLACE",
                            "RIDE_VEHICLE",
                            "SELF_MOTION",
                        ],
                    },
                    {
                        "name": "Caused_motion",
                        "description": "Movement caused by an external agent.",
                        "children": [],
                        "mappings": [
                            "BRINGING",
                            "CAUSE_FLUIDIC_MOTION",
                            "CAUSE_MOTION",
                            "CAUSE_TO_LAND",
                            "IMPORTING",
                            "SENDING",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Social_judgment",
                "description": "Assigning social roles or evaluations.",
                "children": [],
                "mappings": [
                    "JUDGMENT",
                    "JUDGMENT_COMMUNICATION",
                    "JUDGMENT_DIRECT_ADDRESS",
                ],
            },
            {
                "name": "Competition",
                "description": "Adversarial struggles for advantage.",
                "children": [
                    {
                        "name": "Attack_and_Defense",
                        "description": "Combative, violent, or defensive encounters.",
                        "children": [],
                        "mappings": [
                            "ATTACK",
                            "BESIEGING",
                            "CAUSE_HARM",
                            "DEFENDING",
                            "HOSTILE_ENCOUNTER",
                            "SHOOT_PROJECTILES",
                        ],
                    },
                    {
                        "name": "Contest",
                        "description": "Structured competitive games or matches.",
                        "children": [],
                        "mappings": [
                            "BEAT_OPPONENT",
                            "COMPETITION",
                            "DOMINATE_COMPETITOR",
                            "FINISH_COMPETITION",
                            "FINISH_GAME",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Function",
                "description": "Operational use or functionality of tools.",
                "children": [
                    {
                        "name": "Using",
                        "description": "Employing a resource to achieve a goal.",
                        "children": [],
                        "mappings": [
                            "OPERATE_VEHICLE",
                            "OPERATING_A_SYSTEM",
                            "USING",
                            "USING_RESOURCE",
                        ],
                    }
                ],
                "mappings": [],
            },
            {
                "name": "Weather",
                "description": "Environmental atmospheric processes.",
                "children": [],
                "mappings": [
                    "PRECIPITATION",
                ],
            },
            {
                "name": "Persuasion",
                "description": "Influencing someone to perform an action.",
                "children": [],
                "mappings": [
                    "ATTEMPT_SUASION",
                    "MANIPULATE_INTO_DOING",
                    "SUASION",
                    "SUBJECTIVE_INFLUENCE",
                    "TALKING_INTO",
                ],
            },
            {
                "name": "Termination",
                "description": "Processes ending or pausing states, activities, or relationships.",
                "children": [],
                "mappings": [
                    "ACTIVITY_FINISH",
                    "ACTIVITY_PAUSE",
                    "ACTIVITY_STOP",
                    "CAUSE_TO_END",
                    "CEASING_TO_BE",
                    "HALT",
                    "INTERRUPT_PROCESS",
                    "PROCESS_END",
                    "PROCESS_STOP",
                    "QUITTING",
                ],
            },
            {
                "name": "Task",
                "description": "Intentional structured activity.",
                "children": [
                    {
                        "name": "Work",
                        "description": "Sustained activity aimed at objectives.",
                        "children": [],
                        "mappings": [
                            "ATTEMPT",
                            "EDUCATION_TEACHING",
                            "EXERCISING",
                            "OPERATIONAL_TESTING",
                            "RESOLVE_PROBLEM",
                            "WORK",
                            "WORKING_A_POST",
                        ],
                    }
                ],
                "mappings": [],
            },
        ],
        "mappings": [],
    },
    "Event": {
        "name": "Event",
        "description": "Temporally bounded occurrences.",
        "children": [
            {
                "name": "Communication",
                "description": "Events transmitting information.",
                "children": [
                    {
                        "name": "Communication_conversational",
                        "description": "Statements, requests, questions, and interactive communication.",
                        "children": [],
                        "mappings": [
                            "AFFIRM_OR_DENY",
                            "CHATTING",
                            "COMMITMENT",
                            "COMMUNICATION",
                            "DISCUSSION",
                            "MEET_WITH_RESPONSE",
                            "QUESTIONING",
                            "REQUEST",
                            "SPEAK_ON_TOPIC",
                            "STATEMENT",
                            "TELLING",
                        ],
                    },
                    {
                        "name": "Communication_negative",
                        "description": "Expressions of dissatisfaction or protest.",
                        "children": [],
                        "mappings": [
                            "COMPLAINING",
                            "EXPRESSING_PUBLICLY",
                            "PROTEST",
                        ],
                    },
                    {
                        "name": "Revelation",
                        "description": "Revealing or reporting information.",
                        "children": [],
                        "mappings": [
                            "EXPLAINING_THE_FACTS",
                            "REPORTING",
                            "REVEAL_SECRET",
                        ],
                    },
                    {
                        "name": "Highlighting",
                        "description": "Drawing attention to or referencing information.",
                        "children": [],
                        "mappings": [
                            "CONVEY_IMPORTANCE",
                            "EMPHASIZING",
                            "HERALDING",
                            "MENTION",
                            "REFERRING_BY_NAME",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Emotion",
                "description": "Affective states or reactions.",
                "children": [
                    {
                        "name": "Emotion_experience",
                        "description": "Experiencing or expressing an emotional reaction.",
                        "children": [],
                        "mappings": [
                            "EMOTION_ACTIVE",
                            "EMOTION_DIRECTED",
                            "EXPERIENCER_FOCUS",
                            "EXPERIENCER_OBJ",
                        ],
                    },
                    {
                        "name": "Desire",
                        "description": "Experiences of wanting or needing.",
                        "children": [],
                        "mappings": [
                            "DESIRING",
                            "NEEDING",
                            "PREFERENCE",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Social",
                "description": "Interactions, relationships, or roles.",
                "children": [
                    {
                        "name": "Social_interaction",
                        "description": "General interpersonal behavior and participation.",
                        "children": [],
                        "mappings": [
                            "ATTENDING",
                            "BECOMING_A_MEMBER",
                            "PARTICIPATION",
                            "VISITING",
                        ],
                    },
                    {
                        "name": "Assistance",
                        "description": "Helping, supporting, or protecting another entity.",
                        "children": [],
                        "mappings": [
                            "ASSISTANCE",
                            "PROTECTING",
                            "SUPPORTING",
                        ],
                    },
                    {
                        "name": "Dependence",
                        "description": "Events of reliance or trust.",
                        "children": [],
                        "mappings": [
                            "RELIANCE",
                            "TRUST",
                        ],
                    },
                    {
                        "name": "Collaboration",
                        "description": "Joint cooperative activity or compliance.",
                        "children": [],
                        "mappings": [
                            "COLLABORATION",
                            "COMPLIANCE",
                            "MAKE_AGREEMENT_ON_ACTION",
                            "SIGN_AGREEMENT",
                        ],
                    },
                    {
                        "name": "Conflict",
                        "description": "Non-military oppositional encounters or disputes.",
                        "children": [],
                        "mappings": [
                            "QUARRELING",
                            "REBELLION",
                            "TAKING_SIDES",
                        ],
                    },
                    {
                        "name": "Employment",
                        "description": "Hiring or job-related events.",
                        "children": [],
                        "mappings": [
                            "BEING_EMPLOYED",
                            "EMPLOYING",
                            "HIRING",
                            "OCCUPY_RANK",
                            "SERVING_IN_CAPACITY",
                        ],
                    },
                    {
                        "name": "Legal_and_Control",
                        "description": "Enforcement, permission, prohibition, or prevention.",
                        "children": [],
                        "mappings": [
                            "ARREST",
                            "DENY_OR_GRANT_PERMISSION",
                            "PREVENTING_OR_LETTING",
                            "PROHIBITING_OR_LICENSING",
                        ],
                    },
                    {
                        "name": "Social_creation",
                        "description": "Formation of social relationships or institutions.",
                        "children": [],
                        "mappings": [
                            "FORMING_RELATIONSHIPS",
                            "INSTITUTIONALIZATION",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Perception",
                "description": "Acquiring sensory information or giving an impression.",
                "children": [],
                "mappings": [
                    "GIVE_IMPRESSION",
                    "PERCEPTION_ACTIVE",
                    "PERCEPTION_BODY",
                    "PERCEPTION_EXPERIENCE",
                    "PUNCTUAL_PERCEPTION",
                    "TASTING",
                ],
            },
            {
                "name": "Cognition",
                "description": "Mental processes such as evaluation, belief, and inquiry.",
                "children": [
                    {
                        "name": "Suspicion",
                        "description": "Doubting or mistrusting.",
                        "children": [],
                        "mappings": [
                            "SUSPICION",
                        ],
                    },
                    {
                        "name": "Awareness",
                        "description": "Becoming conscious of or understanding something.",
                        "children": [],
                        "mappings": [
                            "AWARENESS",
                            "BECOMING_AWARE",
                            "CERTAINTY",
                            "FAMILIARITY",
                            "GRASP",
                        ],
                    },
                    {
                        "name": "Inspection",
                        "description": "Examining to gather information.",
                        "children": [],
                        "mappings": [
                            "EXAMINATION",
                            "INSPECTING",
                            "SCRUTINY",
                        ],
                    },
                    {
                        "name": "Investigation",
                        "description": "Systematic inquiry.",
                        "children": [],
                        "mappings": [
                            "CRIMINAL_INVESTIGATION",
                            "RESEARCH",
                            "VERIFICATION",
                        ],
                    },
                    {
                        "name": "Categorization",
                        "description": "Assigning items to categories.",
                        "children": [],
                        "mappings": [
                            "CATEGORIZATION",
                            "COMMUNICATE_CATEGORIZATION",
                            "LABELING",
                        ],
                    },
                    {
                        "name": "Mental_change",
                        "description": "Shifts in belief, decision, opinion, or ideation.",
                        "children": [],
                        "mappings": [
                            "COGITATION",
                            "COMING_TO_BELIEVE",
                            "COMING_UP_WITH",
                            "DECIDING",
                            "EXPECTATION",
                            "MEMORIZATION",
                            "OPINION",
                            "REMEMBERING_INFORMATION",
                        ],
                    },
                    {
                        "name": "Seeking",
                        "description": "Searching for information or goals.",
                        "children": [],
                        "mappings": [
                            "SEEKING",
                            "SEEKING_TO_ACHIEVE",
                        ],
                    },
                ],
                "mappings": [],
            },
            {
                "name": "Avoidance",
                "description": "Deliberate evasion of undesired outcomes.",
                "children": [],
                "mappings": [
                    "AVOIDING",
                    "DODGING",
                    "ESCAPING",
                    "EVADING",
                ],
            },
        ],
        "mappings": [],
    },
    "Relation": {
        "name": "Relation",
        "description": "Ownership, leadership, causal, or economic relations.",
        "children": [
            {
                "name": "Accord",
                "description": "Relations based on granting power, leadership, status, or recognition.",
                "children": [],
                "mappings": [
                    "APPOINTING",
                    "CHANGE_OF_LEADERSHIP",
                    "CONFERRING_BENEFIT",
                    "LEADERSHIP",
                    "RATIFICATION",
                ],
            },
            {
                "name": "Association",
                "description": "Relations based on inclusion, containment, or similarity.",
                "children": [],
                "mappings": [
                    "COMPATIBILITY",
                    "CONTAINING",
                    "HAVE_ASSOCIATED",
                    "INCLUSION",
                    "SIMILARITY",
                ],
            },
            {
                "name": "Dependency",
                "description": "Causal or contingent relations between events.",
                "children": [],
                "mappings": [
                    "CAUSATION",
                    "CONTINGENCY",
                ],
            },
            {
                "name": "Comparison",
                "description": "Relations based on relative qualities.",
                "children": [],
                "mappings": [
                    "DIFFERENTIATION",
                    "EVALUATIVE_COMPARISON",
                    "SURPASSING",
                ],
            },
            {
                "name": "Possession",
                "description": "Ownership, transfer, or supply of goods and assets.",
                "children": [],
                "mappings": [
                    "BORROWING",
                    "COMMERCE_BUY",
                    "COMMERCE_SELL",
                    "GETTING",
                    "GIVING",
                    "LENDING",
                    "POSSESSION",
                    "RECEIVING",
                    "SUPPLY",
                ],
            },
            {
                "name": "Commerce",
                "description": "Monetary or transactional exchange.",
                "children": [
                    {
                        "name": "Commerce_billing",
                        "description": "Issuing or processing bills.",
                        "children": [],
                        "mappings": [
                            "BILLING",
                        ],
                    },
                    {
                        "name": "Exchange",
                        "description": "Reciprocal transfer of goods.",
                        "children": [],
                        "mappings": [
                            "EXCHANGE",
                            "EXCHANGE_CURRENCY",
                        ],
                    },
                    {
                        "name": "Economic_value",
                        "description": "Estimating price, worth, or earnings.",
                        "children": [],
                        "mappings": [
                            "EARNINGS_AND_LOSSES",
                            "ESTIMATING",
                            "EXPENSIVENESS",
                        ],
                    },
                ],
                "mappings": [],
            },
        ],
        "mappings": [],
    },
    "State": {
        "name": "State",
        "description": "Static conditions and locative states.",
        "children": [
            {
                "name": "Condition",
                "description": "Operational or health state of an entity.",
                "children": [],
                "mappings": [
                    "BEING_OPERATIONAL",
                    "MEDICAL_CONDITIONS",
                ],
            },
            {
                "name": "Configuration",
                "description": "Physical posture or arrangement.",
                "children": [],
                "mappings": [
                    "POSTURE",
                ],
            },
            {
                "name": "Status",
                "description": "Category membership or social standing.",
                "children": [],
                "mappings": [
                    "BEING_IN_CATEGORY",
                    "FAME",
                ],
            },
            {
                "name": "LocativeState",
                "description": "Situating an entity in space.",
                "children": [
                    {
                        "name": "Residency",
                        "description": "Long-term or habitual location.",
                        "children": [],
                        "mappings": [
                            "BEING_LOCATED",
                            "RESIDENCE",
                            "TEMPORARY_STAY",
                        ],
                    }
                ],
                "mappings": [],
            },
        ],
        "mappings": [],
    },
}


def validate_ontology_against_framenet(hierarchy: dict[str, dict[str, Any]]) -> list[str]:
    """Validate that every leaf mapping exists in FrameNet 1.7, has verb LUs, and is unique.

    Returns a list of error strings (empty when valid).
    """
    from nltk.corpus import framenet as fn

    fn_by_upper = {f.name.upper(): f for f in fn.frames()}
    seen_leaves: set[str] = set()
    seen_frames: dict[str, str] = {}
    errors: list[str] = []

    def _walk(node: dict[str, Any]) -> None:
        children = node.get("children", [])
        name: str = node["name"]
        if children:
            for child in children:
                _walk(child)
            return

        if name in seen_leaves:
            errors.append(f"Duplicate leaf name: {name}")
        seen_leaves.add(name)

        if not node.get("mappings"):
            errors.append(f"Leaf has no mappings: {name}")

        for mapping in node.get("mappings", []):
            frame_upper = (mapping.split(":", 1)[1] if ":" in mapping else mapping).upper()
            if frame_upper in seen_frames:
                errors.append(f"Duplicate frame '{frame_upper}' in '{seen_frames[frame_upper]}' and '{name}'")
            else:
                seen_frames[frame_upper] = name

            fobj = fn_by_upper.get(frame_upper)
            if fobj is None:
                errors.append(f"Unknown FrameNet frame '{frame_upper}' in leaf '{name}'")
            elif not any(lu.endswith(".v") for lu in fobj.lexUnit.keys()):
                errors.append(f"Non-verbal FrameNet frame '{frame_upper}' in leaf '{name}'")

    for root in hierarchy.values():
        _walk(root)

    return errors


def build_verb_ontology(validate: bool = False) -> dict[str, dict[str, Any]]:
    """Copy the cleaned hierarchy, optionally validate against FrameNet, and prefix mappings.

    Every leaf also receives its own ``event:<LeafName>`` self-mapping so ontology lookups
    for ML-predicted leaf names (e.g., ``event:Possession``, ``event:Termination``) resolve
    directly without requiring intermediate FrameNet frame names.
    """
    if validate:
        errors = validate_ontology_against_framenet(ONTOLOGY_HIERARCHY)
        if errors:
            raise ValueError("Verb ontology validation failed:\n  - " + "\n  - ".join(errors))

    ontology = copy.deepcopy(ONTOLOGY_HIERARCHY)
    stack = list(ontology.values())
    while stack:
        node = stack.pop()
        prefixed = [m if m.lower().startswith("event:") else f"event:{m}" for m in node["mappings"]]
        if not node.get("children"):
            self_mapping = f"event:{node['name']}"
            if self_mapping.lower() not in {m.lower() for m in prefixed}:
                prefixed.insert(0, self_mapping)
        node["mappings"] = prefixed
        stack.extend(node["children"])
    return ontology


@click.command("build-verb-ontology")
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=Path("verb_ontology.clean.json"),
    show_default=True,
    help="Output path for the cleaned verb ontology JSON.",
)
@click.option(
    "--validate/--no-validate",
    default=True,
    show_default=True,
    help="Validate all mappings against NLTK FrameNet 1.7.",
)
def build_verb_ontology_cli(output: Path, validate: bool) -> None:
    """Build and validate the cleaned verb ontology JSON."""
    ontology = build_verb_ontology(validate=validate)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as fp:
        json.dump(ontology, fp, indent=2)
    click.echo(f"Wrote validated verb ontology to {output}")


if __name__ == "__main__":
    build_verb_ontology_cli()

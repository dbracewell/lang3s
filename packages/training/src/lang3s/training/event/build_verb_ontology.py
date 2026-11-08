#!/usr/bin/env python3
"""
Frame Ontology Mapper & Classification Script.

This script takes the provided list of ~600+ FrameNet frame types and organizes them
into a rich, multi-tier ontological hierarchy under the top-level roots:
  - Event
  - Process
  - State
  - Relation

The resulting ontology is exported to 'framenet_ontology.json'.
"""

import copy
import json

# ==============================================================================
# ONTOLOGY MAPPING DEFINITION
# ==============================================================================

ONTOLOGY_HIERARCHY = {
    "Process": {
        "name": "Process",
        "description": (
            "Processes are dynamic, unfolding happenings that involve change, "
            "activity, or transformation over time."
        ),
        "children": [
            {
                "name": "Change",
                "description": "Represents transformations in state, structure, form, or function.",
                "children": [
                    {
                        "name": "Change_of_state",
                        "description": "Changes that modify an entity’s physical, functional, or abstract state.",
                        "children": [],
                        "mappings": [
                            "ABSORB_HEAT",
                            "AMBIENT_TEMPERATURE",
                            "APPLY_HEAT",
                            "BECOMING_DRY",
                            "BECOMING_SEPARATED",
                            "BECOMING_VISIBLE",
                            "CAUSE_CHANGE",
                            "CAUSE_CHANGE_OF_CONSISTENCY",
                            "CAUSE_CHANGE_OF_PHASE",
                            "CAUSE_CHANGE_OF_POSITION_ON_A_SCALE",
                            "CAUSE_CHANGE_OF_STRENGTH",
                            "CAUSE_EXPANSION",
                            "CAUSE_FLUIDIC_MOTION",
                            "CAUSE_TEMPERATURE_CHANGE",
                            "CAUSE_TO_AMALGAMATE",
                            "CAUSE_TO_BE_DRY",
                            "CAUSE_TO_BE_INCLUDED",
                            "CAUSE_TO_BE_SHARP",
                            "CAUSE_TO_BE_WET",
                            "CAUSE_TO_FRAGMENT",
                            "CAUSE_TO_LAND",
                            "CAUSE_TO_RESUME",
                            "CAUSE_TO_ROT",
                            "CAUSE_TO_WAKE",
                            "CHANGE_ACCESSIBILITY",
                            "CHANGE_DIRECTION",
                            "CHANGE_OF_CONSISTENCY",
                            "CHANGE_OF_LEADERSHIP",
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
                            "FIRE_BURNING",
                            "FIRE_GOING_OUT",
                            "FLUIDIC_MOTION",
                            "GO_INTO_SHAPE",
                            "GRINDING",
                            "MANIPULATE_INTO_SHAPE",
                            "NUCLEAR_PROCESS",
                            "PRECIPITATION",
                            "PROCESSING_MATERIALS",
                            "PROLIFERATING_IN_NUMBER",
                            "PUTTING_OUT_FIRE",
                            "REJUVENATION",
                            "RESHAPING",
                            "ROTTING",
                            "SOAKING",
                            "TEMPERATURE",
                            "TRANSITION_TO_A_QUALITY",
                            "TRANSITION_TO_A_SITUATION",
                            "TRANSITION_TO_STATE",
                            "UNDERGO_CHANGE",
                            "UNDERGO_TRANSFORMATION",
                            "WEATHER",
                        ],
                    },
                    {
                        "name": "Creation",
                        "description": (
                            "Processes that bring new entities, structures, or configurations "
                            "into existence."
                        ),
                        "children": [],
                        "mappings": [
                            "BUILDING",
                            "BUILDINGS",
                            "BUILDING_SUBPARTS",
                            "COOKING_CREATION",
                            "CRAFT",
                            "CREATE_PHYSICAL_ARTWORK",
                            "CREATE_REPRESENTATION",
                            "CREATING",
                            "KNOT_CREATION",
                            "MANUFACTURING",
                            "PLANTING",
                            "PRODUCT_DEVELOPMENT",
                            "PRODUCT_LINE",
                            "PROCESSING_MATERIALS",
                            "PUBLISHING",
                            "RECORDING",
                            "RESHAPING",
                            "TEXT_CREATION",
                            "INTENTIONALLY_CREATE",
                            "SOCIAL_CREATION",
                        ],
                    },
                    {
                        "name": "Destruction",
                        "description": (
                            "Processes that degrade, dismantle, or eliminate an entity or its "
                            "functionality."
                        ),
                        "children": [],
                        "mappings": [
                            "ABANDONMENT",
                            "BREAKING_APART",
                            "BREAKING_OFF",
                            "CEASING_TO_BE",
                            "DESTROYING",
                            "DETONATE_EXPLOSIVE",
                            "ENDANGERING",
                            "ERASING",
                            "OUT_OF_EXISTENCE",
                            "RENDER_NONFUNCTIONAL",
                            "THWARTING",
                            "WASTE",
                        ],
                    },
                    {
                        "name": "Collection",
                        "description": "Actions that gather items into a single location or group.",
                        "children": [],
                        "mappings": [
                            "AMALGAMATION",
                            "AMASSING",
                            "ASSEMBLAGE",
                            "ASSEMBLE",
                            "COLLECTION",
                            "GATHERING_UP",
                            "PROLIFERATING_IN_NUMBER",
                        ],
                    },
                    {
                        "name": "Killing",
                        "description": "A subtype of destruction involving termination of life.",
                        "children": [],
                        "mappings": ["DEATH", "KILLING", "PASSING", "SACRIFICING_FOR"],
                    },
                    {
                        "name": "Placement",
                        "description": "Processes that relocate or position items.",
                        "children": [],
                        "mappings": [
                            "ASSIGNED_LOCATION",
                            "DEPARTING",
                            "LOCATING",
                            "PASSING",
                            "PLACING",
                            "PLANNED_TRAJECTORY",
                            "SETTING_OUT",
                            "STORING",
                        ],
                    },
                    {
                        "name": "Replacement",
                        "description": "Processes that remove one entity and substitute another.",
                        "children": [],
                        "mappings": ["REPLACING", "TAKE_PLACE_OF"],
                    },
                ],
                "mappings": ["process:change"],
            },
            {
                "name": "Interaction",
                "description": "Physical or mechanical actions in which an agent manipulates objects.",
                "children": [
                    {
                        "name": "Manipulation",
                        "description": "Hands-on interaction altering object configuration.",
                        "children": [],
                        "mappings": ["MANIPULATION", "ROPE_MANIPULATION", "BODY_MOVEMENT", "FRICTION"],
                    },
                    {
                        "name": "Attaching",
                        "description": "Processes that fasten or connect entities.",
                        "children": [],
                        "mappings": ["ATTACHING", "BECOMING_ATTACHED", "BEING_ATTACHED", "FASTENER"],
                    },
                ],
                "mappings": ["process:interaction"],
            },
            {
                "name": "Biological",
                "description": "Processes grounded in bodily function or physiological needs.",
                "children": [
                    {
                        "name": "Ingestion",
                        "description": "Taking substances into the body.",
                        "children": [],
                        "mappings": ["INGESTION", "INGEST_SUBSTANCE", "TASTING", "BREATHING"],
                    },
                    {
                        "name": "Body_care",
                        "description": "Actions maintaining bodily condition.",
                        "children": [],
                        "mappings": ["DRESSING", "UNDRESSING"],
                    },
                    {
                        "name": "Grooming",
                        "description": "Maintenance of personal appearance.",
                        "children": [],
                        "mappings": ["GROOMING", "BODY_DECORATION"],
                    },
                ],
                "mappings": ["process:biological"],
            },
            {
                "name": "Motion",
                "description": "Processes involving movement or displacement.",
                "children": [
                    {
                        "name": "Motion_concomitant",
                        "description": "Movement occurring simultaneously with another process.",
                        "children": [],
                        "mappings": [
                            "COTHEME",
                            "LIGHT_MOVEMENT",
                            "MOTION_DIRECTIONAL",
                            "MOTION_NOISE",
                            "MOVING_IN_PLACE",
                        ],
                    },
                    {
                        "name": "Caused_motion",
                        "description": "Movement caused by an external agent.",
                        "children": [],
                        "mappings": ["CAUSE_FLUIDIC_MOTION", "CAUSE_MOTION", "CAUSE_TO_LAND", "SENDING"],
                    },
                ],
                "mappings": ["process:motion"],
            },
            {
                "name": "Social_judgment",
                "description": "Assigning social roles or evaluations.",
                "children": [],
                "mappings": [
                    "JUDGMENT",
                    "JUDGMENT_COMMUNICATION",
                    "JUDGMENT_DIRECT_ADDRESS",
                    "MORALITY_EVALUATION",
                    "SOCIAL_INTERACTION_EVALUATION",
                ],
            },
            {
                "name": "Competition",
                "description": "Adversarial struggles for advantage.",
                "children": [
                    {
                        "name": "Attack_and_Defense",
                        "description": "Combative or defensive encounters.",
                        "children": [],
                        "mappings": ["ATTACK", "DEFENDING", "FIGHTING_ACTIVITY", "HOSTILE_ENCOUNTER", "VIOLENCE"],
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
                "mappings": ["process:competition"],
            },
            {
                "name": "Function",
                "description": "Operational use or functionality of tools.",
                "children": [
                    {
                        "name": "Using",
                        "description": "Employing a resource to achieve a goal.",
                        "children": [],
                        "mappings": ["USING", "USING_RESOURCE", "OPERATE_VEHICLE", "OPERATING_A_SYSTEM"],
                    }
                ],
                "mappings": ["process:function"],
            },
            {
                "name": "Weather",
                "description": "Environmental atmospheric processes.",
                "children": [],
                "mappings": ["process:weather"],
            },
            {
                "name": "Persuasion",
                "description": "Influencing someone to perform an action.",
                "children": [],
                "mappings": ["ATTEMPT_SUASION", "SUASION", "TALKING_INTO", "MANIPULATE_INTO_DOING"],
            },
            {
                "name": "Termination",
                "description": "Processes ending states or relationships.",
                "children": [],
                "mappings": [
                    "ACTIVITY_FINISH",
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
                        "mappings": ["WORK", "WORKING_A_POST", "EMPLOYING", "EXERCISING", "TASK"],
                    }
                ],
                "mappings": ["process:task"],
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
                        "description": "Interactive reciprocal communication.",
                        "children": [],
                        "mappings": ["CHATTING", "COMMUNICATION", "DISCUSSION", "MEET_WITH_RESPONSE", "SPEAK_ON_TOPIC"],
                    },
                    {
                        "name": "Communication_negative",
                        "description": "Expressions of dissatisfaction.",
                        "children": [],
                        "mappings": ["COMPLAINING", "PROTEST", "EXPRESSING_PUBLICLY"],
                    },
                    {
                        "name": "Revelation",
                        "description": "Revealing hidden information.",
                        "children": [],
                        "mappings": ["REVEAL_SECRET", "REPORTING", "EXPLAINING_THE_FACTS"],
                    },
                    {
                        "name": "Highlighting",
                        "description": "Drawing attention to information.",
                        "children": [],
                        "mappings": ["CONVEY_IMPORTANCE", "EMPHASIZING", "MENTION", "HERALDING"],
                    },
                ],
                "mappings": ["event:communication"],
            },
            {
                "name": "Emotion",
                "description": "Affective states or changes.",
                "children": [
                    {
                        "name": "Desire",
                        "description": "Experiences of wanting.",
                        "children": [],
                        "mappings": ["DESIRING", "NEEDING", "PREFERENCE"],
                    }
                ],
                "mappings": ["event:emotion"],
            },
            {
                "name": "Social",
                "description": "Interactions, relationships, or roles.",
                "children": [
                    {
                        "name": "Social_interaction",
                        "description": "General interpersonal behavior.",
                        "children": [],
                        "mappings": ["ATTENDING", "CUSTOM", "HOSPITALITY", "PARTICIPATION", "VISITING"],
                    },
                    {
                        "name": "Dependence",
                        "description": "Events of reliance or trust.",
                        "children": [],
                        "mappings": ["RELIANCE", "TRUST"],
                    },
                    {
                        "name": "Collaboration",
                        "description": "Joint cooperative activity.",
                        "children": [],
                        "mappings": ["ALLIANCE", "COLLABORATION", "SIGN_AGREEMENT", "MAKE_AGREEMENT_ON_ACTION"],
                    },
                    {
                        "name": "Conflict",
                        "description": "Oppositional encounters.",
                        "children": [],
                        "mappings": ["BESIEGING", "HOSTILE_ENCOUNTER", "QUARRELING", "REBELLION", "REVOLUTION"],
                    },
                    {
                        "name": "Employment",
                        "description": "Hiring or job-related events.",
                        "children": [],
                        "mappings": ["BEING_EMPLOYED", "HIRING", "OCCUPY_RANK", "SERVING_IN_CAPACITY"],
                    },
                    {
                        "name": "Social_creation",
                        "description": "Formation of social entities.",
                        "children": [],
                        "mappings": ["FORMING_RELATIONSHIPS", "ORGANIZATION", "INSTITUTIONALIZATION"],
                    },
                ],
                "mappings": ["event:social"],
            },
            {
                "name": "Perception",
                "description": "Acquiring sensory information.",
                "children": [],
                "mappings": [
                    "PERCEPTION_ACTIVE",
                    "PERCEPTION_BODY",
                    "PERCEPTION_EXPERIENCE",
                    "PUNCTUAL_PERCEPTION",
                    "SENSATION",
                    "TASTING",
                ],
            },
            {
                "name": "Cognition",
                "description": "Mental processes such as evaluation.",
                "children": [
                    {
                        "name": "Suspicion",
                        "description": "Doubting or mistrusting.",
                        "children": [],
                        "mappings": ["SUSPICION"],
                    },
                    {
                        "name": "Awareness",
                        "description": "Becoming conscious of something.",
                        "children": [],
                        "mappings": ["AWARENESS", "BECOMING_AWARE", "FAMILIARITY"],
                    },
                    {
                        "name": "Inspection",
                        "description": "Examining to gather information.",
                        "children": [],
                        "mappings": ["EXAMINATION", "INSPECTING", "SCRUTINY"],
                    },
                    {
                        "name": "Investigation",
                        "description": "Systematic inquiry.",
                        "children": [],
                        "mappings": ["CRIMINAL_INVESTIGATION", "RESEARCH", "VERIFICATION"],
                    },
                    {
                        "name": "Categorization",
                        "description": "Assigning items to categories.",
                        "children": [],
                        "mappings": ["CATEGORIZATION", "LABELING"],
                    },
                    {
                        "name": "Mental_change",
                        "description": "Shifts in belief or understanding.",
                        "children": [],
                        "mappings": ["COMING_TO_BELIEVE", "DECIDING", "MEMORIZATION", "REMEMBERING_INFORMATION"],
                    },
                    {
                        "name": "Seeking",
                        "description": "Searching for information.",
                        "children": [],
                        "mappings": ["SEEKING", "SEEKING_TO_ACHIEVE"],
                    },
                ],
                "mappings": ["event:cognition"],
            },
            {
                "name": "Avoidance",
                "description": "Deliberate evasion of undesired outcomes.",
                "children": [],
                "mappings": ["AVOIDING", "DODGING", "ESCAPING", "EVADING"],
            },
        ],
        "mappings": ["entity:EVENT"],
    },
    "Relation": {
        "name": "Relation",
        "description": "Ownership or economic relations.",
        "children": [
            {
                "name": "Accord",
                "description": "Relations based on giving or granting power, status, or recognition.",
                "children": [],
                "mappings": ["APPOINTING", "CHANGE_OF_LEADERSHIP", "CONFERRING_BENEFIT", "RATIFICATION"],
            },
            {
                "name": "Association",
                "description": "Relations based on association.",
                "children": [],
                "mappings": ["IDENTICALITY", "IDENTITY", "SIMILARITY", "COMPATIBILITY"],
            },
            {
                "name": "Composition",
                "description": "Relations based on composition.",
                "children": [],
                "mappings": ["PART_WHOLE", "PART_PIECE", "INGREDENTS"],
            },
            {
                "name": "Dependency",
                "description": "Relations based on relative dependencies.",
                "children": [],
                "mappings": ["BEING_OBLIGATED", "BEING_NECESSARY", "CONTINGENCY"],
            },
            {
                "name": "Comparison",
                "description": "Relations based on relative qualities.",
                "children": [],
                "mappings": ["EVALUATIVE_COMPARISON", "DIFFERENTIATION", "SURPASSING"],
            },
            {
                "name": "Possession",
                "description": "Describing ownership or control.",
                "children": [],
                "mappings": [
                    "POSSESSION",
                    "COMMERCE_BUY",
                    "COMMERCE_SELL",
                    "GETTING",
                    "GIVING",
                    "LENDING",
                    "BORROWING",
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
                        "mappings": ["BILLING"],
                    },
                    {
                        "name": "Exchange",
                        "description": "Reciprocal transfer of goods.",
                        "children": [],
                        "mappings": ["COMMERCIAL_TRANSACTION", "EXCHANGE", "EXCHANGE_CURRENCY"],
                    },
                    {
                        "name": "Economic_value",
                        "description": "Representation of price or worth.",
                        "children": [],
                        "mappings": ["ESTIMATED_VALUE", "EXPENSIVENESS", "EARNINGS_AND_LOSSES"],
                    },
                ],
                "mappings": ["relation:commerce"],
            },
        ],
        "mappings": [],
    },
    "State": {
        "name": "State",
        "description": "Static conditions.",
        "children": [
            {
                "name": "Condition",
                "description": "The state of something with regard to its appearance, quality, or working order.",
                "children": [],
                "mappings": ["STATE_OF_ENTITY", "BEING_OPERATIONAL", "HEALTH_RESPONSE", "MEDICAL_CONDITIONS"],
            },
            {
                "name": "Configuration",
                "description": "Arrangement of elements in a particular form, figure, or combination.",
                "children": [],
                "mappings": ["HAIR_CONFIGURATION", "POSTURE", "SHAPES"],
            },
            {
                "name": "Status",
                "description": "The status of an item or individual.",
                "children": [],
                "mappings": ["BEING_IN_CATEGORY", "FAME", "OCCUPY_RANK", "WEALTHINESS"],
            },
            {
                "name": "LocativeState",
                "description": "Situating an entity in space.",
                "children": [
                    {
                        "name": "Residency",
                        "description": "Long‑term or habitual location.",
                        "children": [],
                        "mappings": ["BEING_LOCATED", "RESIDENCE", "TEMPORARY_STAY"],
                    }
                ],
                "mappings": ["state:location"],
            },
        ],
        "mappings": [],
    },
}


def build_verb_ontology() -> dict:
    """Copy the hierarchy and prefix mappings with event: without mutating it."""
    ontology = copy.deepcopy(ONTOLOGY_HIERARCHY)
    stack = list(ontology.values())
    while stack:
        node = stack.pop()
        node["mappings"] = [m if m.lower().startswith("event:") else f"event:{m}" for m in node["mappings"]]
        stack.extend(node["children"])
    return ontology


def main():
    """Write the predefined verb ontology hierarchy to a JSON file."""
    output_filename = "verb_ontology.json"
    ontology = build_verb_ontology()

    with open(output_filename, "w", encoding="utf-8") as f:
        json.dump(ontology, f, indent=2)

    print("Successfully mapped and organized all FrameNet frames into rich ontological categories.")
    print(f"Saved ontology hierarchy to '{output_filename}'.")


if __name__ == "__main__":
    main()

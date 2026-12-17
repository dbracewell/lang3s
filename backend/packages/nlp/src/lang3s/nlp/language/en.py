"""English linguistic definitions, honorific titles, acronym expansions, demonyms, and pronouns.

Provides specialized lexical tables and the `English` language handler for
token normalization, coreference resolution, and entity typing in English text.
"""

from collections.abc import Mapping, Set
from types import MappingProxyType

from .core import Language

# fmt: off
PERSON_PRONOUNS = frozenset({
    # personal
    "i",  "me",  "we",  "us",  "you",  "he",
    "him",  "she",  "her",  "they",  "them",
    # possessive
    "my",  "mine",  "our",  "ours",  "your",
    "yours",  "his",  "her",  "hers",  "their",
    "theirs",
    # reflexive / intensive
    "myself",  "yourself",  "himself",  "herself",
    "itself",  "ourselves",  "yourselves",  "themselves",
    "themself",
    # indefinite (human-related)
    "anyone",  "anybody",  "everyone",  "everybody",
    "someone",  "somebody",  "noone",  "nobody",
    "each",  "either",  "neither",
    # relative / interrogative
    "who",  "whom",  "whose",
})

ACRONYM_EXPANSIONS = {
    # --- Geography / Places ---
    "us": "united states",
    "u.s.": "united states",
    "usa": "united states of america",
    "uk": "united kingdom",
    "uae": "united arab emirates",
    "eu": "european union",
    "un": "united nations",
    "ny": "new york",
    "nyc": "new york city",
    "ca": "california",
    "tx": "texas",
    "dc": "district of columbia",
    "la": "los angeles",
    "sf": "san francisco",

    # --- Address / Business ---
    "ave": "avenue",
    "blvd": "boulevard",
    "rd": "road",
    "st": "street",
    "mt": "mount",
    "ft": "fort",
    "dept": "department",
    "est": "established",
    "gov": "government",
    "inc": "incorporated",
    "ltd": "limited",
    "co": "company",
    "corp": "corporation",
    "assn": "association",
    "bros": "brothers",

    # --- General shorthand ---
    "misc": "miscellaneous",
    "appt": "appointment",
    "approx": "approximately",
    "info": "information",
    "msg": "message",
    "temp": "temperature",
    "min": "minute",
    "max": "maximum",
    "yrs": "years",
    "yr": "year",
    "sec": "second",

    # --- Internet / conversational ---
    "asap": "as soon as possible",
    "fyi": "for your information",
    "idk": "i do not know",
    "imo": "in my opinion",
    "imho": "in my humble opinion",
    "tbd": "to be determined",
    "eta": "estimated time of arrival",
    "rsvp": "please respond",
    "brb": "be right back",
    "btw": "by the way",
    "omw": "on my way",
    "ttyl": "talk to you later",
    "thx": "thanks",
    "pls": "please",

    # --- Latin / writing ---
    "vs": "versus",
    "etc": "et cetera",
    "eg": "for example",
    "ie": "that is",
    "cf": "compare",
    "nb": "note well",

    # --- Medical acronyms ---
    "bp": "blood pressure",
    "hr": "heart rate",
    "rr": "respiratory rate",
    "o2": "oxygen",
    "spo2": "oxygen saturation",
    "bpm": "beats per minute",
    "bmi": "body mass index",
    "hx": "history",
    "dx": "diagnosis",
    "rx": "prescription",
    "sx": "symptoms",
    "fx": "fracture",
    "htn": "hypertension",
    "dm": "diabetes mellitus",
    "cad": "coronary artery disease",
    "copd": "chronic obstructive pulmonary disease",
    "ckd": "chronic kidney disease",
    "gi": "gastrointestinal",
    "cns": "central nervous system",
    "icu": "intensive care unit",
    "er": "emergency room",
    "ed": "emergency department",
    "or": "operating room",
    "pcp": "primary care physician",
    "pt": "patient",
    "otc": "over the counter",
    "iv": "intravenous",
    "im": "intramuscular",
    "sc": "subcutaneous",
    "po": "by mouth",
    "prn": "as needed",
    "bid": "twice daily",
    "tid": "three times daily",
    "qid": "four times daily",
    "qd": "once daily",
    "qhs": "every night at bedtime",
    "npo": "nothing by mouth",
    "stat": "immediately",
    "doa": "dead on arrival",
    "dvt": "deep vein thrombosis",
    "pe": "pulmonary embolism",
    "uti": "urinary tract infection",
    "uri": "upper respiratory infection",
    "wbc": "white blood cell count",
    "rbc": "red blood cell count",
    "hgb": "hemoglobin",
    "hct": "hematocrit",
    "plt": "platelets",
    "na": "sodium",
    "k": "potassium",
    "cr": "creatinine",
    "bun": "blood urea nitrogen",
    "lft": "liver function test",
    "tsh": "thyroid stimulating hormone",

    # --- Tech / computing ---
    "ai": "artificial intelligence",
    "ml": "machine learning",
    "nlp": "natural language processing",
    "api": "application programming interface",
    "ui": "user interface",
    "ux": "user experience",
    "db": "database",
    "os": "operating system",
    "cpu": "central processing unit",
    "gpu": "graphics processing unit",
    "ram": "random access memory",
    "http": "hypertext transfer protocol",
    "https": "hypertext transfer protocol secure",
    "json": "javascript object notation",
    "xml": "extensible markup language",
    "sql": "structured query language",

    "fbi": "federal bureau of investigation",
    "cia": "central intelligence agency",
    "nsa": "national security agency",
    "dod": "department of defense",
    "doj": "department of justice",
    "cdc": "centers for disease control and prevention",
    "nih": "national institutes of health",
    "who": "world health organization",
    "unicef": "united nations children's fund",
    "unesco": "united nations educational scientific and cultural organization",
    "nato": "north atlantic treaty organization",
    "imf": "international monetary fund",
    "wb": "world bank",
    "wto": "world trade organization",
    "epa": "environmental protection agency",
    "faa": "federal aviation administration",
    "fcc": "federal communications commission",

    "llc": "limited liability company",
    "plc": "public limited company",
    "ag": "aktiengesellschaft",
    "gmbh": "gesellschaft mit beschrankter haftung",
    "sa": "societe anonyme",

    "mr": "mister",
    "mrs": "missus",
    "ms": "miss",
    "dr": "doctor",
    "prof": "professor",
    "rev": "reverend",
    "fr": "father",
    "sr": "senior",
    "jr": "junior",
    "gen": "general",
    "col": "colonel",
    "lt": "lieutenant",
    "sgt": "sergeant",
    "capt": "captain",
    "cmdr": "commander",

    "potus": "president of the united states",
    "vp": "vice president",
    "sen": "senator",
    "rep": "representative",
    "may": "mayor",
    "amb": "ambassador",

    "dna": "deoxyribonucleic acid",
    "rna": "ribonucleic acid",
    "hiv": "human immunodeficiency virus",
    "aids": "acquired immunodeficiency syndrome",
    "covid": "coronavirus disease",
    "sars": "severe acute respiratory syndrome",
    "mri": "magnetic resonance imaging",
    "ct": "computed tomography",
    "ecg": "electrocardiogram",
}

TITLES = frozenset({
    "president", "vice president", "prime minister", "chancellor", "premier",
    "governor", "lieutenant governor", "mayor", "senator", "representative",
    "congressman", "congresswoman", "ambassador", "secretary", "minister",
    "judge", "chief justice", "justice", "magistrate", "prosecutor",
    "district attorney", "attorney general", "solicitor", "lawyer", "attorney",
    "general", "admiral", "captain", "commander", "colonel", "major", "lieutenant",
    "sergeant", "officer", "detective", "trooper", "sheriff", "deputy",
    "director", "executive director", "chief executive officer", "ceo",
    "chief operating officer", "coo", "chief financial officer", "cfo",
    "chief technology officer", "cto", "founder", "co-founder", "chairman",
    "chairwoman", "chairperson", "president emeritus", "partner", "principal",
    "manager", "general manager", "producer", "executive producer", "showrunner",
    "editor", "editor-in-chief", "publisher", "journalist", "reporter",
    "correspondent", "columnist", "anchor", "broadcaster", "host", "presenter",
    "actor", "actress", "performer", "comedian", "singer", "songwriter",
    "rapper", "musician", "guitarist", "pianist", "drummer", "violinist",
    "composer", "conductor", "dj", "producer", "dancer", "choreographer",
    "athlete", "player", "coach", "head coach", "assistant coach", "manager",
    "quarterback", "running back", "wide receiver", "tight end", "linebacker",
    "outfielder", "pitcher", "catcher", "goalkeeper", "forward", "midfielder",
    "defender", "striker", "boxer", "wrestler", "golfer", "tennis player",
    "driver", "racer", "cyclist", "skier", "skater", "surfer",
    "doctor", "dr", "physician", "surgeon", "nurse", "dentist", "pharmacist",
    "psychologist", "psychiatrist", "therapist", "veterinarian", "paramedic",
    "professor", "associate professor", "assistant professor", "lecturer",
    "teacher", "instructor", "tutor", "researcher", "scientist", "chemist",
    "physicist", "biologist", "engineer", "architect", "designer", "developer",
    "programmer", "analyst", "consultant", "economist", "statistician",
    "historian", "philosopher", "author", "novelist", "poet", "playwright",
    "screenwriter", "critic", "blogger", "influencer",
    "reverend", "pastor", "priest", "bishop", "archbishop", "cardinal", "pope",
    "rabbi", "imam", "monk", "nun", "elder", "minister",
    "chef", "cook", "baker", "restaurateur", "bartender", "barista",
    "farmer", "rancher", "fisherman", "miner", "mechanic", "technician",
    "electrician", "plumber", "carpenter", "builder", "contractor", "painter",
    "pilot", "captain", "flight attendant", "sailor", "navigator",
    "entrepreneur", "businessman", "businesswoman", "industrialist", "investor",
    "banker", "trader", "broker", "accountant", "auditor", "treasurer",
    "model", "fashion designer", "stylist", "photographer", "filmmaker",
    "director", "cinematographer", "animator", "illustrator", "artist",
    "activist", "advocate", "spokesperson", "negotiator", "mediator",
    "spy", "agent", "operative", "bodyguard", "security officer",
    "king", "queen", "prince", "princess", "duke", "duchess", "earl", "count",
    "countess", "baron", "baroness", "lord", "lady", "emperor", "empress",
    "tsar", "sultan", "sheikh",
    "dean", "provost", "chancellor", "president-elect", "fellow",
    "postdoctoral researcher", "postdoc", "graduate student",
    "public defender", "defense attorney", "special counsel",
    "investigator", "inspector", "commissioner", "ombudsman",
    "registrar", "clerk", "aide", "advisor", "chief of staff",
    "press secretary", "spokesman", "spokeswoman",
    "patrolman", "patrol officer", "constable", "marshal",
    "fire chief", "firefighter", "paramedic", "corporal",
    "brigadier", "brigadier general", "major general",
    "lieutenant colonel", "airman", "seaman",
    "president and ceo", "managing director", "creative director",
    "art director", "design director", "technical director",
    "product manager", "project manager", "scrum master",
    "team lead", "founding partner", "venture capitalist",
    "radio host", "tv host", "news anchor", "weathercaster",
    "meteorologist", "sportscaster", "voice actor", "stuntman",
    "stunt performer", "illusionist", "magician",
    "essayist", "memoirist", "biographer", "translator",
    "editorial writer", "cartoonist", "satirist",
    "captain", "co-captain", "starter", "rookie", "veteran",
    "all-star", "mvp", "champion", "contender",
    "hacker", "technologist", "data scientist", "ai researcher",
    "roboticist", "game designer", "ux designer", "ui designer",
    "curator", "gallerist", "collector", "patron",
    "theater director", "stage director", "set designer", "costume designer",
    "philanthropist", "humanitarian", "explorer", "mountaineer",
    "astronaut", "cosmonaut", "mission specialist", "flight director",
    "trainer", "handler", "brewer", "distiller"
})

SPEECH_VERBS = frozenset({
    "say",  "tell",  "add",  "reply",  "ask",  "claim",
    "insist",  "warn",  "explain",  "write",  "tweet",
    "state",  "announce",  "declare",  "respond",  "answer",
    "argue",  "suggest",  "admit",  "acknowledge",  "note",
    "remark",  "comment",  "shout",  "whisper",
    "yell",  "scream",  "mutter",  "murmur",  "exclaim",
    "promise",  "recall",  "confirm",  "deny",  "report",
    "concede",  "complain",  "boast",
})

ATTRIBUTION_PHRASES = frozenset({"according to"})

# Lowercase demonym -> lowercase names of the country or region it refers to
DEMONYMS: Mapping[str, frozenset[str]] = MappingProxyType({
    "american": frozenset({"united states", "united states of america", "america", "usa", "us", "u.s."}),
    "british": frozenset({"united kingdom", "great britain", "britain", "uk", "u.k."}),
    "english": frozenset({"england"}),
    "scottish": frozenset({"scotland"}),
    "welsh": frozenset({"wales"}),
    "irish": frozenset({"ireland", "republic of ireland"}),
    "canadian": frozenset({"canada"}),
    "mexican": frozenset({"mexico"}),
    "brazilian": frozenset({"brazil"}),
    "argentine": frozenset({"argentina"}),
    "argentinian": frozenset({"argentina"}),
    "chilean": frozenset({"chile"}),
    "colombian": frozenset({"colombia"}),
    "peruvian": frozenset({"peru"}),
    "venezuelan": frozenset({"venezuela"}),
    "cuban": frozenset({"cuba"}),
    "french": frozenset({"france"}),
    "german": frozenset({"germany"}),
    "italian": frozenset({"italy"}),
    "spanish": frozenset({"spain"}),
    "portuguese": frozenset({"portugal"}),
    "dutch": frozenset({"netherlands", "the netherlands", "holland"}),
    "belgian": frozenset({"belgium"}),
    "swiss": frozenset({"switzerland"}),
    "austrian": frozenset({"austria"}),
    "swedish": frozenset({"sweden"}),
    "norwegian": frozenset({"norway"}),
    "danish": frozenset({"denmark"}),
    "finnish": frozenset({"finland"}),
    "polish": frozenset({"poland"}),
    "czech": frozenset({"czech republic", "czechia"}),
    "hungarian": frozenset({"hungary"}),
    "greek": frozenset({"greece"}),
    "turkish": frozenset({"turkey", "turkiye"}),
    "russian": frozenset({"russia", "russian federation"}),
    "ukrainian": frozenset({"ukraine"}),
    "european": frozenset({"europe"}),
    "israeli": frozenset({"israel"}),
    "palestinian": frozenset({"palestine"}),
    "egyptian": frozenset({"egypt"}),
    "iranian": frozenset({"iran"}),
    "iraqi": frozenset({"iraq"}),
    "saudi": frozenset({"saudi arabia"}),
    "syrian": frozenset({"syria"}),
    "afghan": frozenset({"afghanistan"}),
    "pakistani": frozenset({"pakistan"}),
    "indian": frozenset({"india"}),
    "chinese": frozenset({"china", "people's republic of china"}),
    "japanese": frozenset({"japan"}),
    "korean": frozenset({"korea"}),
    "south korean": frozenset({"south korea"}),
    "north korean": frozenset({"north korea"}),
    "taiwanese": frozenset({"taiwan"}),
    "vietnamese": frozenset({"vietnam"}),
    "thai": frozenset({"thailand"}),
    "indonesian": frozenset({"indonesia"}),
    "filipino": frozenset({"philippines", "the philippines"}),
    "australian": frozenset({"australia"}),
    "nigerian": frozenset({"nigeria"}),
    "kenyan": frozenset({"kenya"}),
    "ethiopian": frozenset({"ethiopia"}),
    "south african": frozenset({"south africa"}),
    "african": frozenset({"africa"}),
    "asian": frozenset({"asia"}),
})

class English(Language):
    """English language conventions and lexical resources."""
    @property
    def name(self) -> str:
        """Return the language name."""
        return "English"

    @property
    def code(self) -> str:
        """Return the language code."""
        return "en"

    @property
    def uses_whitespace(self) -> bool:
        """Return whether the language uses whitespace between words."""
        return True

    @property
    def common_person_titles(self) -> Set[str]:
        """Return known English titles for people."""
        return TITLES

    @property
    def acronym_expansions(self) -> dict[str, str]:
        """Return a copy of the English acronym expansions."""
        return ACRONYM_EXPANSIONS.copy()

    @property
    def demonyms(self) -> Mapping[str, frozenset[str]]:
        """Return the read-only English demonym table (lowercase demonym to lowercase place names)."""
        return DEMONYMS

    @property
    def personal_pronouns(self) -> Set[str]:
        """Return known English personal pronouns."""
        return PERSON_PRONOUNS

    @property
    def speech_verbs(self) -> Set[str]:
        """Return English verb lemmas that introduce quoted speech."""
        return SPEECH_VERBS

    @property
    def attribution_phrases(self) -> Set[str]:
        """Return English phrases whose prepositional object names a quote's speaker."""
        return ATTRIBUTION_PHRASES

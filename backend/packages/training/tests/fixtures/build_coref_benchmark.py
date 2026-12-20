"""Generate ``coref_benchmark.json`` from inline-markup source documents.

``coref_benchmark.json`` is a generated file. To change the benchmark, edit the markup in ``DOCS`` below and
regenerate; never hand-edit text or character offsets in the JSON.

Usage (run from ``backend/``)::

    pnpm uv python packages/training/tests/fixtures/build_coref_benchmark.py [--output PATH]

Without ``--output`` the script overwrites ``coref_benchmark.json`` next to this file.

Markup syntax inside each document's ``text``:

- ``[c1 Senator Dana Whitfield]`` marks a mention of gold cluster ``c1``. The label is ``c`` plus a number; the
  first space ends the label and the brackets are stripped from the output text. Every cluster needs at least
  two mentions.
- ``[c1@js John Smith]`` also gives the mention the trap tag ``js`` so ``negative_pairs`` and ``non_referential``
  can refer to it. Each tag must be unique within a document.
- ``[x1@p1 It]`` marks a trap-only span that belongs to no gold cluster (for example a pleonastic "it" or an
  unattributed quote speaker). ``x`` spans must carry a tag; they are only used through it.
- Mentions may nest, for example ``[c2 [c1 her] bill]``.

Per-document declarations alongside ``text``:

- ``name`` and ``genre`` are copied to the output.
- ``phenomena`` maps every cluster label used in the markup to its list of phenomenon names. The set of keys
  must equal the set of cluster labels in the markup.
- ``negative_pairs`` (optional) lists ``(kind, tag_a, tag_b)``: two tagged mentions that must not be linked.
- ``non_referential`` (optional) lists ``(kind, tag)``: a tagged mention that must not join any cluster.

Clusters are written in label-number order and mentions in document order, each as ``{"text", "start"}``.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, NotRequired, TypedDict

DEFAULT_OUTPUT = Path(__file__).resolve().parent / "coref_benchmark.json"

LABEL = re.compile(r"([cx]\d+)(?:@(\w+))?")


class DocSpec(TypedDict):
    name: str
    genre: str
    text: str
    phenomena: dict[str, list[str]]
    negative_pairs: NotRequired[list[tuple[str, str, str]]]
    non_referential: NotRequired[list[tuple[str, str]]]


Span = tuple[str, str | None, int, int]


def parse(marked: str) -> tuple[str, list[Span]]:
    """Strip the markup from ``marked`` and return the plain text with ``(label, tag, start, end)`` spans."""
    out: list[str] = []
    stack: list[tuple[str, str | None, int]] = []
    spans: list[Span] = []
    length = 0
    i = 0
    while i < len(marked):
        ch = marked[i]
        if ch == "[":
            j = marked.index(" ", i)
            m = LABEL.fullmatch(marked[i + 1 : j])
            if m is None:
                raise ValueError(f"bad mention label near {marked[i : j + 5]!r}")
            stack.append((m.group(1), m.group(2), length))
            i = j + 1
            continue
        if ch == "]":
            if not stack:
                raise ValueError(f"unmatched ']' at offset {i}")
            label, tag, start = stack.pop()
            spans.append((label, tag, start, length))
            i += 1
            continue
        out.append(ch)
        length += 1
        i += 1
    if stack:
        raise ValueError(f"unclosed mention(s): {[label for label, _, _ in stack]}")
    return "".join(out), spans


DOCS: list[DocSpec] = [
    # ------------------------------------------------------------------ political_news
    DocSpec(
        name="political-01",
        genre="political_news",
        text=(
            "[c1 Senator Dana Whitfield] introduced [c2 a bill] on Tuesday that would expand broadband grants for "
            "rural counties. [c1 Whitfield], [c1 the chair of the commerce committee], said [c2 the measure] had "
            "support from both parties.\n\n"
            "[c3 Governor Ray Okafor] criticized [c2 the proposal] at a press briefing. [c3 He] argued that [c2 it] "
            "would duplicate [c4 a state program] that [c3 his] office launched last spring.\n\n"
            '"[c3 I] already pay for these networks," [c3 Okafor] said. [c1 Whitfield] replied that '
            "[c2 [c1 her] bill] would reach the counties [c4 the state program] had skipped."
        ),
        phenomena={
            "c1": ["appositive_prednom", "pronominal"],
            "c2": ["nominal_alias", "pronominal"],
            "c3": ["pronominal", "quoted_speech"],
            "c4": [],
        },
    ),
    DocSpec(
        name="political-02",
        genre="political_news",
        text=(
            "[c1 The European Union] and [c2 Canada] signed [c3 a trade agreement] on Friday that removes tariffs on "
            "most farm goods. [c1 The EU] had negotiated [c3 the deal] with [c2 Canada] for six years.\n\n"
            "[c4 Prime Minister Elise Moreau] told reporters that [c3 the agreement] protects dairy quotas. "
            "[c4 She] said [c4 her] government would ask [c5 Parliament] to ratify [c3 it] before the end of the "
            "year. [c5 Parliament] returns from [c5 its] summer recess in September."
        ),
        phenomena={
            "c1": ["acronym_demonym"],
            "c2": [],
            "c3": ["nominal_alias", "pronominal"],
            "c4": ["pronominal"],
            "c5": ["pronominal"],
        },
    ),
    DocSpec(
        name="political-03",
        genre="political_news",
        text=(
            "[c1 Mayor Carla Benton] and [c2 Councilman Jorge Ruiz] clashed on Monday over [c3 the city budget]. "
            "[c1 Benton] wants to hire forty new firefighters, while [c2 Ruiz] has pushed for road repairs.\n\n"
            '"[c2 I] have heard from hundreds of drivers," [c2 Ruiz] told [c1 the mayor] during the meeting. '
            "[c1 She] replied that [c1 her] plan already sets aside money for the worst streets.\n\n"
            "The council will vote on [c3 the budget] next week. [c2 Ruiz] said [c2 he] expects a close result."
        ),
        phenomena={
            "c1": ["gender_disambiguation", "nominal_alias", "pronominal"],
            "c2": ["pronominal", "quoted_speech"],
            "c3": [],
        },
    ),
    # ------------------------------------------------------------------ business_ma
    DocSpec(
        name="business-01",
        genre="business_ma",
        text=(
            "[c1 Apple] agreed on Wednesday to buy [c2 Lumen Audio], [c2 a small maker of hearing-aid software], "
            "for about $400 million. [c1 The tech giant] plans to fold [c2 the startup]'s engineers into "
            "[c1 its] health division.\n\n"
            "[c3 [c2 Lumen Audio]'s chief executive], [c3 Priya Nair], will report to [c1 Apple]'s health team. "
            "[c3 Nair] said [c2 [c3 her] company] had received several offers but chose [c1 Apple] because of "
            "[c1 its] privacy record.\n\n"
            "Analysts said [c4 the purchase] was modest by [c1 Apple]'s standards. [c4 The deal] is expected to "
            "close in the second quarter."
        ),
        phenomena={
            "c1": ["nominal_alias", "pronominal"],
            "c2": ["appositive_prednom", "nominal_alias"],
            "c3": ["appositive_prednom", "pronominal"],
            "c4": ["nominal_alias"],
        },
    ),
    DocSpec(
        name="business-02",
        genre="business_ma",
        text=(
            "[c1 Northwind Logistics] said on Monday that [c1 it] would merge with [c2 Harbor Freight Systems] in "
            "[c3 an all-stock deal]. [c4 The combined company] will be based in Chicago and will operate about "
            "9,000 trucks.\n\n"
            "[c5 [c1 Northwind]'s chief executive], [c5 Tom Alvarez], will lead [c4 the new firm]. [c5 Alvarez] "
            "said [c3 the merger] would let [c4 it] compete with national carriers. [c6 Gail Brennan], "
            "[c6 the founder of [c2 Harbor Freight Systems]], will join [c4 its] board.\n\n"
            "[c7 Shareholders of [c2 HFS]] will receive 0.8 shares of [c1 Northwind] for each share [c7 they] hold."
        ),
        phenomena={
            "c1": ["pronominal"],
            "c2": ["acronym_demonym"],
            "c3": ["nominal_alias"],
            "c4": ["nominal_alias", "pronominal"],
            "c5": ["appositive_prednom"],
            "c6": ["appositive_prednom"],
            "c7": ["pronominal"],
        },
    ),
    DocSpec(
        name="business-03",
        genre="business_ma",
        text=(
            "[c1 Meridian Pharmaceuticals] said on Thursday that [c2 Laura Chen] will succeed [c3 Robert Hayes] as "
            "chief executive in January. [c3 Hayes] has led [c1 the drugmaker] since 2015 and will stay on as "
            "chairman.\n\n"
            "[c2 Chen] runs [c1 Meridian]'s cancer unit, which won approval for [c4 Velatrix] last year. "
            "[c3 Hayes] said [c2 she] had turned [c4 the drug] into [c1 the company]'s best seller. Shares of "
            "[c1 Meridian] rose 3 percent."
        ),
        phenomena={
            "c1": ["nominal_alias"],
            "c2": ["gender_disambiguation", "pronominal"],
            "c3": [],
            "c4": ["nominal_alias"],
        },
    ),
    # ------------------------------------------------------------------ narrative_dialogue
    DocSpec(
        name="narrative-01",
        genre="narrative_dialogue",
        text=(
            "[c1 Ellen] found [c2 [c1 her] brother] in the garden. [c2 Tom] was kneeling beside "
            "[c3 the old apple tree] and did not look up.\n\n"
            '"[c1 I] thought [c2 you] left this morning," [c1 she] said.\n\n'
            '"[c2 I] missed the bus," [c2 Tom] answered. "Besides, somebody has to save [c3 this tree]."\n\n'
            "[c1 Ellen] laughed and handed [c2 him] a shovel."
        ),
        phenomena={
            "c1": ["pronominal", "quoted_speech"],
            "c2": ["gender_disambiguation", "nominal_alias", "pronominal", "quoted_speech"],
            "c3": ["nominal_alias"],
        },
    ),
    DocSpec(
        name="narrative-02",
        genre="narrative_dialogue",
        text=(
            "[c1 Captain Reyes] stepped onto the bridge as [c2 the storm] reached [c3 the ship]. "
            "[c4 The first mate], [c4 Daniel Okoro], was already at the wheel.\n\n"
            '"How bad is [c2 it]?" [c1 Reyes] asked.\n\n'
            '"[c2 It] will get worse before morning," [c4 Okoro] said. "[c3 She] has seen worse, though."\n\n'
            "[c1 Reyes] nodded. [c1 He] ordered [c5 the crew] below deck and told [c4 Okoro] to hold "
            "[c3 the ship]'s course. [c5 They] obeyed without a word."
        ),
        phenomena={
            "c1": ["pronominal", "quoted_speech"],
            "c2": ["pronominal", "quoted_speech"],
            "c3": ["pronominal", "quoted_speech"],
            "c4": ["appositive_prednom", "quoted_speech"],
            "c5": ["pronominal"],
        },
    ),
    DocSpec(
        name="narrative-03",
        genre="narrative_dialogue",
        text=(
            "[c1 I] had not seen [c2 Grandma Ruth] in three years when [c3 [c1 my] father] drove [c1 me] to "
            "[c2 her] farm. [c2 She] was waiting on the porch with [c4 a gray dog].\n\n"
            '"[c4 That]\'s [c4 Biscuit]," [c2 she] said. "[c4 He] showed up in [c5 the barn] last winter and '
            'never left."\n\n'
            "[c3 Dad] carried [c1 my] bags inside while [c2 Ruth] walked [c1 me] out to [c5 the barn]. "
            "[c4 Biscuit] followed [c1 me] the whole way."
        ),
        phenomena={
            "c1": ["pronominal"],
            "c2": ["pronominal", "quoted_speech"],
            "c3": ["nominal_alias"],
            "c4": ["appositive_prednom", "pronominal", "quoted_speech"],
            "c5": [],
        },
    ),
    # ------------------------------------------------------------------ technical
    DocSpec(
        name="technical-01",
        genre="technical",
        text=(
            "[c1 The ingest service] reads files from [c2 an S3 bucket] and writes parsed records to "
            "[c3 PostgreSQL]. [c1 It] runs as [c4 a scheduled job] every fifteen minutes.\n\n"
            "When [c1 the service] starts, [c1 it] checks [c2 the bucket] for new objects. [c3 The database] "
            "stores a checkpoint, so [c1 the service] never processes a file twice. If [c4 the job] fails, "
            "the cluster restarts [c4 it] up to three times."
        ),
        phenomena={
            "c1": ["nominal_alias", "pronominal"],
            "c2": [],
            "c3": ["nominal_alias"],
            "c4": ["pronominal"],
        },
    ),
    DocSpec(
        name="technical-02",
        genre="technical",
        text=(
            "[c1 Transport Layer Security] ([c1 TLS]) encrypts traffic between [c2 a client] and [c3 a server]. "
            "During [c4 the handshake], [c2 the client] sends [c5 a list of supported cipher suites], and "
            "[c3 the server] picks one suite from [c5 the list].\n\n"
            "[c3 The server] then presents [c6 [c3 its] certificate]. If [c6 the certificate] has expired, "
            "[c2 the client] aborts [c4 the handshake]. Version 1.3 of [c1 the protocol] removed several older "
            "ciphers and made connections faster."
        ),
        phenomena={
            "c1": ["acronym_demonym", "nominal_alias"],
            "c2": [],
            "c3": ["pronominal"],
            "c4": [],
            "c5": [],
            "c6": [],
        },
    ),
    DocSpec(
        name="technical-03",
        genre="technical",
        text=(
            "[c1 The primary pump] moves coolant from [c2 the reactor] to [c3 the heat exchanger]. If "
            "[c1 the pump] loses power, [c4 a backup generator] starts within ten seconds. [c4 The generator] can "
            "run for two days on [c4 its] own fuel.\n\n"
            "Operators test [c4 the generator] every month. [x1@p1 It] is important that [c3 the heat exchanger] "
            "stays clean, because [c2 the reactor] depends on [c3 it] to shed heat."
        ),
        phenomena={
            "c1": [],
            "c2": [],
            "c3": ["pronominal"],
            "c4": ["pronominal"],
        },
        non_referential=[("pleonastic_it", "p1")],
    ),
    # ------------------------------------------------------------------ precision_trap
    DocSpec(
        name="trap-01",
        genre="precision_trap",
        text=(
            "[c1@js John Smith] coaches the soccer team at [c3 Lincoln High School]. [c2@ms Mary Smith] teaches "
            "chemistry at [c3 the school] and runs [c3 its] science fair. The two are not related.\n\n"
            "[c1@cs Coach Smith] said [c1 his] players would compete for the state title on Saturday. "
            "[c2 Mary Smith] said [c2 her] students had built a working weather station for the fair."
        ),
        phenomena={
            "c1": ["precision_trap", "pronominal"],
            "c2": ["precision_trap", "pronominal"],
            "c3": ["nominal_alias", "pronominal"],
        },
        negative_pairs=[("same_surname", "js", "ms"), ("same_surname", "cs", "ms")],
    ),
    DocSpec(
        name="trap-02",
        genre="precision_trap",
        text=(
            "[c1@nk North Korea] fired [c3 a ballistic missile] into the sea on Sunday, [c2@sk South Korea]'s "
            "military said. [c3 The missile] flew about 600 kilometers before [c3 it] splashed down.\n\n"
            "[c2 Seoul] condemned the launch and said [c2 it] would expand joint drills with the United States. "
            "[c1 Pyongyang] has tested more than a dozen missiles this year, and [c1 its] leaders have rejected "
            "talks."
        ),
        phenomena={
            "c1": ["nominal_alias", "precision_trap", "pronominal"],
            "c2": ["nominal_alias", "precision_trap", "pronominal"],
            "c3": ["pronominal"],
        },
        negative_pairs=[("korea", "nk", "sk")],
    ),
    DocSpec(
        name="trap-03",
        genre="precision_trap",
        text=(
            "[c1@US The US] announced new tariffs on imported steel on Monday. At [c2 a mill outside Pittsburgh], "
            "[c3 the workers] were skeptical.\n\n"
            '"[x1@p1 It] is hard to believe anything will change for [c3@us us]," said [c4 Frank Kowalski], '
            '[c4 a welder at [c2 the mill]]. "[c1 Washington] has promised [c3 us] help before."\n\n'
            "[x2@p2 It] is unclear whether [c1 the US] will grant exemptions to allies. [c4 Kowalski] said [c4 he] "
            "would wait and see."
        ),
        phenomena={
            "c1": ["nominal_alias", "precision_trap"],
            "c2": [],
            "c3": ["precision_trap", "quoted_speech"],
            "c4": ["appositive_prednom", "pronominal"],
        },
        negative_pairs=[("us_pronoun", "US", "us")],
        non_referential=[("pleonastic_it", "p1"), ("pleonastic_it", "p2")],
    ),
    DocSpec(
        name="trap-04",
        genre="precision_trap",
        text=(
            "[c1 The Riverside Library] closed on Friday after forty years. [c2 A handwritten note on [c1 its] "
            'door] read: "[x1@q I] will miss every one of you." Nobody knew who had written [c2 it].\n\n'
            "[c3@rd Head librarian Rosa Delgado] spent the afternoon packing books. [c3 She] said the city had cut "
            '[c1 the library]\'s budget for three straight years. "[c4 We] did what [c4 we] could," [c3 Delgado] '
            "said."
        ),
        phenomena={
            "c1": ["nominal_alias", "pronominal"],
            "c2": ["pronominal"],
            "c3": ["pronominal", "quoted_speech"],
            "c4": ["quoted_speech"],
        },
        negative_pairs=[("unattributed_quote", "q", "rd")],
    ),
]


def build(spec: DocSpec) -> dict[str, Any]:
    """Turn one markup document into its JSON fixture entry."""
    name = spec["name"]
    text, spans = parse(spec["text"])
    clusters: dict[str, list[tuple[int, int]]] = {}
    tags: dict[str, tuple[int, int]] = {}
    for label, tag, start, end in spans:
        if label.startswith("c"):
            clusters.setdefault(label, []).append((start, end))
        elif tag is None:
            raise ValueError(f"{name}: trap-only span {label} needs a @tag")
        if tag:
            if tag in tags:
                raise ValueError(f"{name}: duplicate tag {tag!r}")
            tags[tag] = (start, end)
    if set(clusters) != set(spec["phenomena"]):
        raise ValueError(f"{name}: clusters and phenomena disagree on {sorted(set(clusters) ^ set(spec['phenomena']))}")

    def mention(span: tuple[int, int]) -> dict[str, Any]:
        s, e = span
        return {"text": text[s:e], "start": s}

    out_clusters: list[dict[str, Any]] = []
    for label in sorted(clusters, key=lambda k: int(k[1:])):
        mentions = sorted(clusters[label])
        if len(mentions) < 2:
            raise ValueError(f"{name}: cluster {label} has fewer than two mentions")
        out_clusters.append({"phenomena": spec["phenomena"][label], "mentions": [mention(m) for m in mentions]})
    negative_pairs = [
        {"kind": kind, "a": mention(tags[a]), "b": mention(tags[b])} for kind, a, b in spec.get("negative_pairs", [])
    ]
    non_referential = [{"kind": kind, "mention": mention(tags[t])} for kind, t in spec.get("non_referential", [])]
    return {
        "name": name,
        "genre": spec["genre"],
        "text": text,
        "clusters": out_clusters,
        "negative_pairs": negative_pairs,
        "non_referential": non_referential,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate the coreference benchmark fixture from inline markup.")
    parser.add_argument("output", nargs="?", type=Path, help="output path (default: coref_benchmark.json here)")
    parser.add_argument("--output", "-o", dest="output_opt", type=Path, help="output path (same as positional)")
    args = parser.parse_args(argv)
    output: Path = args.output_opt or args.output or DEFAULT_OUTPUT
    data = {"version": 1, "documents": [build(d) for d in DOCS]}
    output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(data['documents'])} documents to {output}")


if __name__ == "__main__":
    main()

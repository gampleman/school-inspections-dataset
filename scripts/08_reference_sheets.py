"""Build the reference sheets that explain what the grades in the dataset mean.

Outputs
  data/processed/reference_scale.csv               the six-point scales, verbatim
  data/processed/reference_frameworks.csv          one row per framework document
  data/processed/reference_quality_indicators.csv  every indicator a framework defines
  data/processed/reference_methodology_timeline.csv changes to how inspectors assess
  data/processed/reference_framework_usage.csv     which framework the corpus cites, by year

The scale definitions are extracted from the framework documents in data/raw
rather than retyped, so the wording is the inspectorate's own and a change to a
document shows up as a change to the sheet. Every extractor asserts that it found
all six levels, so a document whose layout defeats it fails loudly.

The indicator lists and the timeline are transcribed from those same documents.
Each row names the document it comes from, and the timeline carries a `certainty`
column saying how firmly that document establishes the entry.
"""
import argparse
import collections
import csv
import importlib.util
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
RAW = ROOT / "data/raw"
TXT = ROOT / "data/interim/framework_txt"
OUT = ROOT / "data/processed"

parser_spec = importlib.util.spec_from_file_location(
    "report_parser", Path(__file__).parent / "04_parse_reports.py")
P = importlib.util.module_from_spec(parser_spec)
parser_spec.loader.exec_module(P)

# --- framework documents -----------------------------------------------------

# One row per document in reference_frameworks.csv. `framework` matches the code
# used in the dataset's qi_framework column; documents the dataset does not cite
# directly carry an empty code.
FRAMEWORKS = [
    {
        "framework": "HGIOS4",
        "title": "How good is our school? (4th edition)",
        "publisher": "Education Scotland",
        "published": "2015-09",
        "file": "hgios4.pdf",
        "scale": "Education Scotland six-point scale",
        "cited_in_reports_as": "How good is our school? (4th edition), "
                              "Appendix 3: The six-point scale",
        "applies_to": "primary, secondary and special school stages",
        "notes": "15 quality indicators in three groupings. A grade applies to a "
                 "whole indicator; its themes are not graded separately.",
    },
    {
        "framework": "HGIOELC",
        "title": "How good is our early learning and childcare?",
        "publisher": "Education Scotland",
        "published": "2016-02",
        "file": "framework_hgioelc_2016-02.pdf",
        "scale": "Education Scotland six-point scale",
        "cited_in_reports_as": "How good is our early learning and childcare? "
                               "Appendix 1: The six-point scale",
        "applies_to": "nursery classes and other funded early learning and childcare",
        "notes": "Mirrors HGIOS4's numbering. 3.2 is Securing children's progress "
                 "rather than Raising attainment and achievement. Replaced by the "
                 "joint framework from September 2025.",
    },
    {
        "framework": "CI-DAYCARE",
        "title": "A quality framework for daycare of children, childminding and "
                 "school-aged childcare",
        "publisher": "Care Inspectorate",
        "published": "2021-06",
        "file": "framework_ci_daycare_2021.pdf",
        "scale": "Care Inspectorate six-point scale",
        "cited_in_reports_as": "A quality framework for daycare of children, "
                               "childminding and school-aged childcare",
        "applies_to": "the registered early learning and childcare service in a school",
        "notes": "Grades both the indicators and the key questions that group them. "
                 "Indicator wording was revised after publication: reports say "
                 "\"How good is our care, play and learning?\" where the June 2021 "
                 "document says \"How good is our care and learning?\", and 2.2 is "
                 "printed as facilities in some reports and spaces in others. "
                 "Key question 5 was a temporary COVID-19 addition. Replaced by the "
                 "joint framework from September 2025.",
    },
    {
        "framework": "QIF-ELC",
        "title": "A quality improvement framework for the early learning and "
                 "childcare sectors",
        "publisher": "Education Scotland and the Care Inspectorate",
        "published": "2025-09",
        "file": "framework_qif_elc_indicators_2025-09.pdf",
        "scale": "Joint six-point scale (satisfactory/adequate)",
        "cited_in_reports_as": "A quality improvement framework for the early "
                               "learning and childcare sectors",
        "applies_to": "nursery classes and other funded early learning and childcare",
        "notes": "Replaces both How good is our early learning and childcare? and "
                 "the Care Inspectorate daycare framework. Its indicators carry no "
                 "numbers, so qi_number is empty for them. Inspections from "
                 "November 2025 to early February 2026 were a pilot and published "
                 "no grades against it; the first graded rows are from "
                 "20 January 2026.",
    },
    {
        "framework": "CI-CARE-SERVICE",
        "title": "A quality framework for mainstream boarding schools and school "
                 "hostels",
        "publisher": "Care Inspectorate",
        "published": "2021-04",
        "file": "framework_ci_boarding_schools_2021.pdf",
        "scale": "Care Inspectorate six-point scale",
        "cited_in_reports_as": "school care accommodation service",
        "applies_to": "the residential provision of a boarding school",
        "notes": "Key question 7 and indicators 7.1 and 7.2. A report evaluating "
                 "these is itself evidence that the school boards.",
    },
    {
        "framework": "CI-STANDARDS",
        "title": "National care standards themes",
        "publisher": "Care Inspectorate",
        "published": "",
        "file": "",
        "scale": "Care Inspectorate six-point scale",
        "cited_in_reports_as": "Here are the Care Inspectorate's gradings for the "
                               "nursery class",
        "applies_to": "the registered early learning and childcare service in a school",
        "notes": "The four themes the Care Inspectorate graded before its quality "
                 "frameworks: care and support, environment, staffing, management "
                 "and leadership. Not every theme is graded at every inspection. "
                 "No framework document is included here; the themes are recorded "
                 "as the reports print them.",
    },
    {
        "framework": "",
        "title": "A framework for evaluating the quality of services and "
                 "organisations (overarching framework)",
        "publisher": "Education Scotland",
        "published": "",
        "file": "framework_overarching_framework.pdf",
        "scale": "Education Scotland six-point scale",
        "cited_in_reports_as": "",
        "applies_to": "all Education Scotland scrutiny",
        "notes": "The framework the individual How good is our ...? frameworks sit "
                 "under. Not cited by school reports; included as the general "
                 "statement of the scale.",
    },
]

# --- extracting the scales from the documents --------------------------------

# Lines pdftotext leaves behind that belong to the page, not to the definition.
NOISE_RE = re.compile(
    r"^\s*(?:\d+|Page \d+ of \d+|OFFICIAL|How good is our school\?|"
    r"Page \| \d+ .*|A quality framework for daycare.*|\d+ A quality framework.*|"
    r"A Framwork for Evaluating.*)\s*$")


def framework_text(pdf_name):
    """pdftotext -layout output for a framework document, cached on disk."""
    TXT.mkdir(parents=True, exist_ok=True)
    cache = TXT / (Path(pdf_name).stem + ".txt")
    if not cache.exists():
        subprocess.run(["pdftotext", "-layout", str(RAW / pdf_name), str(cache)],
                       check=True, capture_output=True)
    return cache.read_text(encoding="utf-8", errors="replace")


def section(text, start, end):
    """The text between two headings, the first occurrence of each."""
    begin = text.index(start, text.index(start) + len(start)) \
        if text.count(start) > 1 else text.index(start)
    tail = text[begin:]
    stop = tail.find(end, len(start))
    return tail[:stop] if stop > 0 else tail


def unwrap(block):
    """One paragraph of running text from a block pdftotext broke into lines."""
    lines = [line.strip() for line in block.split("\n")
             if line.strip() and not NOISE_RE.match(line)]
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def levelled(rows, scale, source):
    """Attach the official level numbers and check every level was found.

    Consecutive rows for one label are one definition the extractor split, as
    happens where a paragraph names its own level a second time part-way
    through; they are joined back together.
    """
    out = []
    for label, printed, summary, definition in rows:
        if out and out[-1]["label"] == label.lower():
            out[-1]["definition"] += " " + definition
            continue
        out.append({"scale": scale, "level": P.SCALE_LEVEL[label.lower()],
                    "label": label.lower(), "label_as_printed": printed,
                    "summary": summary, "definition": definition,
                    "source": source})
    found = {row["level"] for row in out}
    assert found == set(range(1, 7)), f"{scale}: found levels {sorted(found)}"
    return sorted(out, key=lambda row: -row["level"])


def scale_from_columns(text, start, end, scale, source):
    """A scale printed as a two-column table: label, then its definition.

        Satisfactory     An evaluation of satisfactory means that the strengths
                         within this aspect of the school's work just outweigh ...
    """
    words = "|".join(P.GRADE_WORDS)
    rows, label, buffer = [], None, []
    for line in section(text, start, end).split("\n"):
        head = re.match(rf"^\s*(?P<label>{words})\s{{2,}}(?P<rest>\S.*)$", line, re.I)
        if head:
            if label:
                rows.append((label, label, "", unwrap("\n".join(buffer))))
            label, buffer = head.group("label"), [head.group("rest")]
        elif label and not NOISE_RE.match(line):
            buffer.append(line)
    if label:
        rows.append((label, label, "", unwrap("\n".join(buffer))))
    return levelled(rows, scale, source)


def scale_from_paragraphs(text, start, end, scale, source):
    """A scale printed as a summary table and then a paragraph per level.

        Level              excellent          outstanding or sector leading
        6
        ...
        An evaluation of excellent means that this aspect of the setting's work ...
    """
    body = section(text, start, end)
    words = "|".join(P.GRADE_WORDS)
    summaries = {}
    for match in re.finditer(rf"^\s*(?:Level\s+)?(?P<level>\d)?\s*(?P<label>{words})"
                             rf"\s{{2,}}(?P<summary>\S.*?)\s*$", body, re.M | re.I):
        summaries.setdefault(match.group("label").lower(), match.group("summary"))
    rows = []
    for match in re.finditer(rf"An evaluation of (?P<label>{words})\b(?P<rest>.*?)"
                             rf"(?=An evaluation of (?:{words})\b|\Z)",
                             body, re.S | re.I):
        label = match.group("label").lower()
        rows.append((label, match.group("label"), summaries.get(label, ""),
                     unwrap(f"An evaluation of {label}{match.group('rest')}")))
    return levelled(rows, scale, source)


def scale_from_levels(text, start, end, scale, source):
    """A scale printed as numbered headings: "Level 3: Satisfactory/adequate"."""
    body = section(text, start, end)
    # A heading that opens a page follows the form feed pdftotext writes at the
    # page break, where ^ does not match, so allow for it explicitly.
    heading = r"^\f?[ \t]*Level (?P<level>[1-6]): (?P<label>[A-Za-z/ ]+)[ \t]*$"
    rows = []
    for match in re.finditer(rf"{heading}(?P<rest>.*?)"
                             rf"(?=^\f?[ \t]*Level [1-6]:|\Z)", body, re.M | re.S):
        printed = match.group("label").strip()
        # "Satisfactory/adequate" is one level named twice, once in each
        # organisation's vocabulary. Record it under the word the reports print
        # for schools, keeping the printed form alongside.
        label = printed.split("/")[0]
        rows.append((label, printed.lower(), "", unwrap(match.group("rest"))))
    return levelled(rows, scale, source)


def build_scales():
    return (
        scale_from_columns(
            framework_text("hgios4.pdf"),
            "Appendix 3: The six-point scale", "Appendix 4",
            "Education Scotland six-point scale",
            "How good is our school? (4th edition), Appendix 3")
        + scale_from_paragraphs(
            framework_text("framework_hgioelc_2016-02.pdf"),
            "Appendix 1: The six-point scale", "Appendix 2",
            "Education Scotland six-point scale (early learning and childcare wording)",
            "How good is our early learning and childcare?, Appendix 1")
        + scale_from_paragraphs(
            framework_text("framework_ci_daycare_2021.pdf"),
            "How will we use the six-point scale?",
            "How can early learning and childcare",
            "Care Inspectorate six-point scale",
            "A quality framework for daycare of children, childminding and "
            "school-aged childcare (June 2021)")
        + scale_from_levels(
            framework_text("framework_qif_elc_introduction.pdf"),
            "The six-point scale for evaluation", "Frequently asked questions",
            "Joint six-point scale (satisfactory/adequate)",
            "A quality improvement framework for the early learning and childcare "
            "sectors: introduction")
    )


# --- the indicators each framework defines -----------------------------------

# Transcribed from the documents in FRAMEWORKS. `grouping` is the framework's own
# heading for the indicator: a grouping in HGIOS4, a key question for the Care
# Inspectorate, a heading in the joint framework.
INDICATORS = [
    ("HGIOS4", "Leadership and management", "1.1", "Self-evaluation for self-improvement"),
    ("HGIOS4", "Leadership and management", "1.2", "Leadership of learning"),
    ("HGIOS4", "Leadership and management", "1.3", "Leadership of change"),
    ("HGIOS4", "Leadership and management", "1.4", "Leadership and management of staff"),
    ("HGIOS4", "Leadership and management", "1.5",
     "Management of resources to promote equity"),
    ("HGIOS4", "Learning provision", "2.1", "Safeguarding and child protection"),
    ("HGIOS4", "Learning provision", "2.2", "Curriculum"),
    ("HGIOS4", "Learning provision", "2.3", "Learning, teaching and assessment"),
    ("HGIOS4", "Learning provision", "2.4", "Personalised support"),
    ("HGIOS4", "Learning provision", "2.5", "Family learning"),
    ("HGIOS4", "Learning provision", "2.6", "Transitions"),
    ("HGIOS4", "Learning provision", "2.7", "Partnerships"),
    ("HGIOS4", "Successes and achievements", "3.1",
     "Ensuring wellbeing, equality and inclusion"),
    ("HGIOS4", "Successes and achievements", "3.2", "Raising attainment and achievement"),
    ("HGIOS4", "Successes and achievements", "3.3",
     "Increasing creativity and employability"),

    ("HGIOELC", "Leadership and management", "1.1", "Self-evaluation for self-improvement"),
    ("HGIOELC", "Leadership and management", "1.2", "Leadership of learning"),
    ("HGIOELC", "Leadership and management", "1.3", "Leadership of change"),
    ("HGIOELC", "Leadership and management", "1.4",
     "Leadership of management and practitioners"),
    ("HGIOELC", "Leadership and management", "1.5",
     "Management of resources to promote equity"),
    ("HGIOELC", "Learning provision", "2.1", "Safeguarding and child protection"),
    ("HGIOELC", "Learning provision", "2.2", "Curriculum"),
    ("HGIOELC", "Learning provision", "2.3", "Learning, teaching and assessment"),
    ("HGIOELC", "Learning provision", "2.4", "Personalised support"),
    ("HGIOELC", "Learning provision", "2.5", "Family learning"),
    ("HGIOELC", "Learning provision", "2.6", "Transitions"),
    ("HGIOELC", "Learning provision", "2.7", "Partnerships"),
    ("HGIOELC", "Successes and achievements", "3.1",
     "Ensuring wellbeing, equality and inclusion"),
    ("HGIOELC", "Successes and achievements", "3.2", "Securing children's progress"),
    ("HGIOELC", "Successes and achievements", "3.3",
     "Developing creativity and skills for life and learning"),

    ("CI-DAYCARE", "Key question 1: How good is our care and learning?", "K1",
     "How good is our care and learning?"),
    ("CI-DAYCARE", "Key question 1: How good is our care and learning?", "1.1",
     "Nurturing care and support"),
    ("CI-DAYCARE", "Key question 1: How good is our care and learning?", "1.2",
     "Children are safe and protected"),
    ("CI-DAYCARE", "Key question 1: How good is our care and learning?", "1.3",
     "Play and learning"),
    ("CI-DAYCARE", "Key question 1: How good is our care and learning?", "1.4",
     "Family engagement"),
    ("CI-DAYCARE", "Key question 1: How good is our care and learning?", "1.5",
     "Effective transitions"),
    ("CI-DAYCARE", "Key question 2: How good is our setting?", "K2",
     "How good is our setting?"),
    ("CI-DAYCARE", "Key question 2: How good is our setting?", "2.1",
     "Quality of the setting for play and learning"),
    ("CI-DAYCARE", "Key question 2: How good is our setting?", "2.2",
     "Children experience high quality facilities"),
    ("CI-DAYCARE", "Key question 3: How good is our leadership?", "K3",
     "How good is our leadership?"),
    ("CI-DAYCARE", "Key question 3: How good is our leadership?", "3.1",
     "Quality assurance and improvement are led well"),
    ("CI-DAYCARE", "Key question 3: How good is our leadership?", "3.2",
     "Leadership of play and learning"),
    ("CI-DAYCARE", "Key question 3: How good is our leadership?", "3.3",
     "Leadership and management of staff and resources"),
    ("CI-DAYCARE", "Key question 4: How good is our staff team?", "K4",
     "How good is our staff team?"),
    ("CI-DAYCARE", "Key question 4: How good is our staff team?", "4.1",
     "Staff skills, knowledge and values"),
    ("CI-DAYCARE", "Key question 4: How good is our staff team?", "4.2",
     "Staff recruitment"),
    ("CI-DAYCARE", "Key question 4: How good is our staff team?", "4.3",
     "Staff deployment"),
    ("CI-DAYCARE", "Key question 5: How good is our care and support during the "
                   "Covid-19 pandemic?", "5.1",
     "Children's health and wellbeing are supported and safeguarded during the "
     "Covid-19 pandemic"),
    ("CI-DAYCARE", "Key question 5: How good is our care and support during the "
                   "Covid-19 pandemic?", "5.2",
     "Infection prevention and control practices support a safe environment for "
     "children and staff"),
    ("CI-DAYCARE", "Key question 5: How good is our care and support during the "
                   "Covid-19 pandemic?", "5.3",
     "Staffing arrangements are responsive to the changing needs of children "
     "during Covid-19"),

    ("QIF-ELC", "Leadership", "", "Leadership and management of staff and resources"),
    ("QIF-ELC", "Leadership", "", "Staff skills, knowledge, values and deployment"),
    ("QIF-ELC", "Leadership", "", "Leadership of continuous improvement"),
    ("QIF-ELC", "Children thrive and develop in quality spaces", "",
     "Children thrive and develop in quality spaces"),
    ("QIF-ELC", "Children thrive and develop in quality spaces", "",
     "Children experience high quality spaces"),
    ("QIF-ELC", "Children play and learn", "", "Playing, learning and developing"),
    ("QIF-ELC", "Children play and learn", "", "Curriculum"),
    ("QIF-ELC", "Children play and learn", "", "Learning, teaching and assessment"),
    ("QIF-ELC", "Children are supported to achieve", "", "Nurturing care and support"),
    ("QIF-ELC", "Children are supported to achieve", "",
     "Wellbeing, inclusion and equality"),
    ("QIF-ELC", "Children are supported to achieve", "", "Children's progress"),
    ("QIF-ELC", "Children are supported to achieve", "",
     "Safeguarding and child protection"),

    ("CI-CARE-SERVICE", "Key question 7: How well do we support children and young "
                        "people's rights and wellbeing?", "K7",
     "How well do we support children and young people's rights and wellbeing?"),
    ("CI-CARE-SERVICE", "Key question 7: How well do we support children and young "
                        "people's rights and wellbeing?", "7.1",
     "Children and young people are safe, experience warmth, compassion and get "
     "the most out of life"),
    ("CI-CARE-SERVICE", "Key question 7: How well do we support children and young "
                        "people's rights and wellbeing?", "7.2",
     "Leaders and staff have the capacity and resources to meet and champion "
     "children and young people's needs and rights"),

    ("CI-STANDARDS", "", "", "Quality of care and support"),
    ("CI-STANDARDS", "", "", "Quality of environment"),
    ("CI-STANDARDS", "", "", "Quality of staffing"),
    ("CI-STANDARDS", "", "", "Quality of management and leadership"),
]

# Where reports print an indicator's name in wording the framework document does
# not use, so that the counts land on the indicator rather than on a row of their
# own. Keyed by the document's wording; the report's wording still shows up in
# the printed_in_reports_as column.
ALSO_PRINTED_AS = {
    ("CI-DAYCARE", "how good is our care and learning?"):
        ["how good is our care, play and learning?"],
    ("QIF-ELC", "nurturing care and support"): ["nurturing, care and support"],
}

# Notes on individual indicators. The joint framework says of each of its
# indicators which organisation it comes from, which is worth carrying over:
# it says whose judgement a grade under that indicator is.
INDICATOR_NOTES = {
    ("QIF-ELC", "leadership and management of staff and resources"):
        "A Care Inspectorate quality indicator.",
    ("QIF-ELC", "staff skills, knowledge, values and deployment"):
        "A Care Inspectorate quality indicator.",
    ("QIF-ELC", "leadership of continuous improvement"):
        "An HM Inspector quality indicator.",
    ("QIF-ELC", "children thrive and develop in quality spaces"):
        "The framework's heading for the indicator below, not an indicator "
        "itself. Some reports grade it in place of the indicator.",
    ("QIF-ELC", "children experience high quality spaces"):
        "A Care Inspectorate quality indicator. Printed as high-quality in the "
        "framework's indicator list and high quality in its contents.",
    ("QIF-ELC", "playing, learning and developing"):
        "A Care Inspectorate quality indicator.",
    ("QIF-ELC", "curriculum"): "An HM Inspector quality indicator.",
    ("QIF-ELC", "learning, teaching and assessment"):
        "An HM Inspector quality indicator.",
    ("QIF-ELC", "nurturing care and support"):
        "A Care Inspectorate quality indicator.",
    ("QIF-ELC", "wellbeing, inclusion and equality"):
        "An HM Inspector quality indicator.",
    ("QIF-ELC", "children's progress"): "An HM Inspector quality indicator.",
    ("QIF-ELC", "safeguarding and child protection"):
        "A Care Inspectorate and Education Scotland quality indicator.",
    ("CI-DAYCARE", "how good is our care and learning?"):
        "Reports print this key question as \"How good is our care, play and "
        "learning?\", the wording the Care Inspectorate adopted after the June "
        "2021 document.",
    ("CI-DAYCARE", "children experience high quality facilities"):
        "Printed in some reports as \"Children experience high quality spaces\".",
    ("HGIOS4", "safeguarding and child protection"):
        "Reported on at every inspection but, unlike the other indicators, "
        "confirmed rather than graded, so most rows for it carry no grade.",
    ("HGIOELC", "safeguarding and child protection"):
        "Reported on at every inspection but confirmed rather than graded.",
    ("CI-DAYCARE",
     "children's health and wellbeing are supported and safeguarded during the "
     "covid-19 pandemic"):
        "Key question 5 was a temporary addition for the COVID-19 pandemic and "
        "is no longer used.",
}

# --- the timeline ------------------------------------------------------------

# Each row: date, precision of that date, what changed, and the document that
# establishes it. `certainty` is deliberately blunt: "document" means the source
# named states it; "observed" means it is measured from the reports themselves.
TIMELINE = [
    {
        "date": "1996", "date_precision": "year",
        "change": "How good is our school? first published",
        "detail": "HGIOS has been the national framework for school self-evaluation "
                  "and inspection since 1996. Editions before the fourth are not "
                  "covered by this dataset, whose reports all post-date 2019.",
        "affects": "all school inspections",
        "source": "educationinspectorate.gov.scot, How good is our school? page: "
                  "\"Since 1996, How good is our school? (HGIOS) has become a "
                  "nationally and internationally recognised brand\"",
        "certainty": "document; the dates of the first three editions are not "
                     "established here",
    },
    {
        "date": "2015-09", "date_precision": "month",
        "change": "How good is our school? (4th edition) published",
        "detail": "15 quality indicators in three groupings, graded on the "
                  "six-point scale set out in Appendix 3. A grade applies to a "
                  "whole quality indicator; individual themes are not graded.",
        "affects": "primary, secondary and special school stages",
        "source": "data/raw/hgios4.pdf (Education Scotland; PDF created "
                  "24 September 2015)",
        "certainty": "document",
    },
    {
        "date": "2016-02", "date_precision": "month",
        "change": "How good is our early learning and childcare? published",
        "detail": "The early learning and childcare counterpart to HGIOS4, with the "
                  "same numbering and the same six-point scale in Appendix 1.",
        "affects": "nursery classes",
        "source": "data/raw/framework_hgioelc_2016-02.pdf, title page",
        "certainty": "document",
    },
    {
        "date": "2018-04-01", "date_precision": "day",
        "change": "Health and Social Care Standards replace the National Care "
                  "Standards",
        "detail": "The Care Inspectorate began using the new standards to inform "
                  "its judgements, and from 2018 rolled out revised inspection "
                  "methods for care services on an incremental basis.",
        "affects": "the registered early learning and childcare service in a school",
        "source": "data/raw/framework_ci_daycare_2021.pdf, \"Changes to our "
                  "inspections\": \"Since 1 April 2018, the Health and Social Care "
                  "Standards have been used across Scotland ... From 2018, on an "
                  "incremental basis, we have been rolling out revised methods for "
                  "inspecting care and support services\"",
        "certainty": "document; the date each individual service type changed "
                     "framework is not established here",
    },
    {
        "date": "2021-04", "date_precision": "month",
        "change": "Care Inspectorate quality framework for mainstream boarding "
                  "schools and school hostels",
        "detail": "Key question 7 with indicators 7.1 and 7.2, replacing the "
                  "December 2019 version of the same framework.",
        "affects": "the residential provision of a boarding school",
        "source": "data/raw/framework_ci_boarding_schools_2021.pdf, title page",
        "certainty": "document",
    },
    {
        "date": "2021-06", "date_precision": "month",
        "change": "Care Inspectorate quality framework for daycare of children, "
                  "childminding and school-aged childcare published",
        "detail": "Four key questions and their indicators, both graded, replacing "
                  "the national care standards themes. Launch was planned for "
                  "spring 2020 and delayed by the pandemic; a fifth key question "
                  "covering care during COVID-19 was added.",
        "affects": "the registered early learning and childcare service in a school",
        "source": "data/raw/framework_ci_daycare_2021.pdf, title page and "
                  "\"Changes to our inspections\"",
        "certainty": "document",
    },
    {
        "date": "2020-03", "date_precision": "month",
        "change": "Inspection stops for the COVID-19 pandemic",
        "detail": "No inspection report at all was published for just over two "
                  "years. This is a gap in what any dataset built from these "
                  "reports can cover, not only in this one.",
        "affects": "all inspections",
        "source": "the reports themselves: nothing published between "
                  "19 November 2019 and 14 December 2021",
        "certainty": "observed for the gap; March 2020 is when schools in Scotland "
                     "closed, which the reports do not themselves state",
    },
    {
        "date": "2021-12-14", "date_precision": "day",
        "change": "Scrutiny resumes as ungraded recovery visits",
        "detail": "82 letters reporting a visit rather than an inspection, "
                  "published between 14 December 2021 and 15 November 2022, and "
                  "four more that carry no date. They describe how a school is "
                  "recovering "
                  "without evaluating any quality indicator, so they carry no "
                  "grades at all. Graded inspection reports resume alongside them "
                  "in 2022.",
        "affects": "all inspections",
        "source": "the reports themselves (report_genre \"visit letter\" in "
                  "data/interim/report_meta.csv)",
        "certainty": "observed; the letters do not state a national policy, only "
                     "what each visit did",
    },
    {
        "date": "2025-08-06", "date_precision": "day",
        "change": "Education (Scotland) Act 2025 receives Royal Assent",
        "detail": "Part 2 of the Act establishes His Majesty's Chief Inspector of "
                  "Education in Scotland, separating the inspectorate from "
                  "Education Scotland.",
        "affects": "all inspections",
        "source": "legislation.gov.uk/asp/2025/11 (asp 11), Royal Assent "
                  "6 August 2025",
        "certainty": "document",
    },
    {
        "date": "2025-09", "date_precision": "month",
        "change": "A quality improvement framework for the early learning and "
                  "childcare sectors comes into use",
        "detail": "A single joint Education Scotland / Care Inspectorate framework "
                  "replaces both How good is our early learning and childcare? and "
                  "the Care Inspectorate daycare framework. Its indicators are "
                  "unnumbered and its scale prints level 3 as "
                  "\"satisfactory/adequate\".",
        "affects": "nursery classes",
        "source": "data/raw/framework_qif_elc_introduction.pdf: \"Education "
                  "Scotland and the Care Inspectorate will begin to use the new "
                  "framework for inspection from September 2025 ... This framework "
                  "replaces both How good is our early learning and childcare and "
                  "A quality framework for daycare of children, childminding and "
                  "school age childcare\"",
        "certainty": "document",
    },
    {
        "date": "2025-11-25", "date_precision": "day",
        "change": "Early learning and childcare inspections under the joint "
                  "framework begin as an ungraded pilot",
        "detail": "The first inspections to use the joint framework evaluated "
                  "three of its quality indicators and published findings without "
                  "grades. 11 documents from 10 inspections say so, published "
                  "between 25 November 2025 and 3 February 2026. Their quality "
                  "indicator rows are in the dataset with no evaluation.",
        "affects": "nursery classes",
        "source": "the reports themselves, e.g. comrie-psnc-sif-251125: "
                  "\"Education Scotland ELC inspections (pilot phase) ... As this "
                  "inspection is part of Education Scotland's inspection pilot "
                  "phase using the Quality improvement framework for early "
                  "learning and childcare sectors, these quality indicators have "
                  "not been graded\"",
        "certainty": "document",
    },
    {
        "date": "2026-01-20", "date_precision": "day",
        "change": "Graded evaluations under the joint framework begin",
        "detail": "The first inspection reports to carry a grade against a joint "
                  "framework indicator. Nursery classes are graded under the "
                  "joint framework and the primary stages under HGIOS4 in the "
                  "same report from here on.",
        "affects": "nursery classes",
        "source": "the reports themselves (earliest graded QIF-ELC rows in "
                  "data/interim/evaluations.csv)",
        "certainty": "observed",
    },
    {
        "date": "2026-03-01", "date_precision": "day",
        "change": "The office of His Majesty's Chief Inspector of Education in "
                  "Scotland is established",
        "detail": "Section 33 of the Education (Scotland) Act 2025 comes into "
                  "force. The inspectorate publishes as HM Inspectorate of "
                  "Education at educationinspectorate.gov.scot.",
        "affects": "all inspections",
        "source": "legislation.gov.uk/asp/2025/11/section/33, commencement "
                  "information: in force at 1.3.2026",
        "certainty": "document",
    },
    {
        "date": "2026-07", "date_precision": "month",
        "change": "Care Inspectorate quality framework for care homes for children "
                  "and young people and special residential schools revised",
        "detail": "Covers school care accommodation, the provision inspected "
                  "alongside a residential special school.",
        "affects": "residential special schools and school care accommodation",
        "source": "careinspectorate.scot publications library, "
                  "quality-framework-for-cyp-and-schoolcare-accommodation-july-2026.pdf",
        "certainty": "document title only; the framework itself is not included "
                     "in data/raw",
    },
]


def framework_usage():
    """Which framework the corpus actually cites, by year of publication.

    Measured, not transcribed: it is the evidence for when each framework came
    into use, and it shows the years where a report carries no grades at all.
    """
    meta = {row["pdf_name"]: row for row in
            csv.DictReader((ROOT / "data/interim/report_meta.csv").open(encoding="utf-8"))}
    evaluations = list(csv.DictReader(
        (ROOT / "data/interim/evaluations.csv").open(encoding="utf-8")))

    def year_of(pdf_name):
        row = meta.get(pdf_name, {})
        date = (row.get("report_date") or P.date_from_name(pdf_name)
                or row.get("inspection_date", ""))
        return date[:4] or "(no date)"

    counts = collections.defaultdict(
        lambda: {"reports": set(), "evaluations": 0, "graded": 0})
    for row in evaluations:
        key = (year_of(row["pdf_name"]), row["qi_framework"], row["evaluated_setting"])
        counts[key]["reports"].add(row["pdf_name"])
        counts[key]["evaluations"] += 1
        counts[key]["graded"] += 1 if row["evaluation"] else 0

    ungraded = collections.Counter()
    for name, row in meta.items():
        if row["n_indicators_reported"] in ("", "0"):
            ungraded[(year_of(name), row["report_genre"])] += 1

    rows = [{"publication_year": year,
             "qi_framework": framework or "(none identified)",
             "evaluated_setting": setting, "report_genre": "",
             "reports": len(value["reports"]), "rows": value["evaluations"],
             "graded_rows": value["graded"]}
            for (year, framework, setting), value in sorted(counts.items())]
    # Reports that evaluate nothing at all are counted by genre instead: a
    # questionnaire summary or a visit letter has no grades to attribute.
    rows += [{"publication_year": year, "qi_framework": "(no evaluations)",
              "evaluated_setting": "", "report_genre": genre, "reports": count,
              "rows": 0, "graded_rows": 0}
             for (year, genre), count in sorted(ungraded.items())]
    return rows


def indicator_rows():
    """The indicator sheet, with how often the dataset actually records each."""
    evaluations = list(csv.DictReader(
        (ROOT / "data/interim/evaluations.csv").open(encoding="utf-8")))
    graded = collections.Counter()
    reported = collections.Counter()
    printed_as = collections.defaultdict(collections.Counter)
    for row in evaluations:
        key = (row["qi_framework"], row["qi_name"])
        (graded if row["evaluation"] else reported)[key] += 1
        printed_as[key][row["qi_name_in_report"]] += 1

    titles = {entry["framework"]: entry["title"] for entry in FRAMEWORKS}
    out, counted = [], set()
    for framework, grouping, number, name in INDICATORS:
        keys = [(framework, P.catalogue_key(name))]
        keys += [(framework, alias) for alias in
                 ALSO_PRINTED_AS.get(keys[0], [])]
        counted.update(keys)
        printed = collections.Counter()
        for key in keys:
            printed.update(printed_as[key])
        out.append({
            "framework": framework,
            "framework_title": titles.get(framework, ""),
            "grouping": grouping,
            "qi_number": number,
            "qi_name": name,
            "graded_in_dataset": sum(graded.get(key, 0) for key in keys),
            "reported_not_graded_in_dataset": sum(reported.get(key, 0)
                                                 for key in keys),
            "printed_in_reports_as": " | ".join(
                label for label, _count in printed.most_common(4)),
            "notes": INDICATOR_NOTES.get(keys[0], ""),
        })
    # Anything the reports evaluate that this sheet does not list is a
    # transcription gap, and saying so is more use than leaving it out.
    for framework, name in sorted(set(graded) | set(reported)):
        if (framework, name) not in counted:
            out.append({"framework": framework,
                        "framework_title": titles.get(framework, ""),
                        "grouping": "", "qi_number": "", "qi_name": name,
                        "graded_in_dataset": graded.get((framework, name), 0),
                        "reported_not_graded_in_dataset": reported.get(
                            (framework, name), 0),
                        "printed_in_reports_as": " | ".join(
                            label for label, _c in
                            printed_as[(framework, name)].most_common(4)),
                        "notes": "Evaluated in the reports but not listed in the "
                                 "framework document transcribed here.",
                        })
    return out


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows):5} rows x {len(rows[0]):2} cols -> {path.name}")


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    write(OUT / "reference_scale.csv", build_scales())
    write(OUT / "reference_frameworks.csv", FRAMEWORKS)
    write(OUT / "reference_quality_indicators.csv", indicator_rows())
    # Sorting on the ISO dates puts a year-only entry before the months of that
    # year, which is where a change of unknown date belongs.
    write(OUT / "reference_methodology_timeline.csv",
          sorted(TIMELINE, key=lambda row: row["date"]))
    write(OUT / "reference_framework_usage.csv", framework_usage())


if __name__ == "__main__":
    main()

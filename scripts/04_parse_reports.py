"""Parse downloaded inspection PDFs into structured evaluations.

Outputs
  data/interim/txt/<pdf_name>.txt   cached pdftotext -layout output
  data/interim/report_meta.csv      one row per PDF (genre, seed, dates, context)
  data/interim/evaluations.csv      one row per (PDF, evaluated setting, quality indicator)

Grades are read from the reports' own tables rather than by scanning for keywords:
a table is located by its "... Evaluation" / "... Grade" header row, the setting is
taken from that header, and the assessment framework from the citation printed
beside the table. Unrecognised row labels are still emitted, with an empty
qi_number, so that a vocabulary gap shows up as a blank column rather than a
silently dropped grade. Nothing is inferred or filled in.
"""
import argparse
import collections
import csv
import datetime
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
PDF_DIR = ROOT / "data/raw/pdf"
TXT_DIR = ROOT / "data/interim/txt"
META_CSV = ROOT / "data/interim/report_meta.csv"
EVAL_CSV = ROOT / "data/interim/evaluations.csv"

# --- scales ------------------------------------------------------------------

# HGIOS four/ELC six-point scale (HGIOS4 Appendix 3).
HGIOS_SCALE = ["excellent", "very good", "good", "satisfactory", "weak", "unsatisfactory"]
# The Care Inspectorate's six-point scale is identical except that its fourth
# point is "adequate". Joint inspections under the 2025 early learning and
# childcare framework print both words: "satisfactory/adequate".
CARE_SCALE = ["excellent", "very good", "good", "adequate", "weak", "unsatisfactory"]
# The inspectorate's own level numbers run the other way from the lists above:
# "Level 6: Excellent" down to "Level 1: Unsatisfactory", so a higher number is
# a better evaluation.
SCALE_LEVEL = {name: 6 - i for i, name in enumerate(HGIOS_SCALE)}
SCALE_LEVEL.update({name: 6 - i for i, name in enumerate(CARE_SCALE)})
GRADE_WORDS = sorted(set(HGIOS_SCALE + CARE_SCALE), key=len, reverse=True)
NOT_GRADED = ["not graded", "not applicable", "no evaluation", "n/a"]

# --- quality indicators ------------------------------------------------------

# Per framework: normalised row label -> (indicator number, canonical label).
# Numbers are only recorded where the framework itself numbers its indicators.
QI_CATALOGUE = {
    # How good is our school? (4th edition), 2015.
    "HGIOS4": {
        "self-evaluation for self-improvement": ("1.1", "self-evaluation for self-improvement"),
        "leadership of learning": ("1.2", "leadership of learning"),
        "leadership of change": ("1.3", "leadership of change"),
        "leadership and management of staff": ("1.4", "leadership and management of staff"),
        "management of resources to promote equity":
            ("1.5", "management of resources to promote equity"),
        "safeguarding and child protection": ("2.1", "safeguarding and child protection"),
        "safeguarding": ("2.1", "safeguarding and child protection"),
        "curriculum": ("2.2", "curriculum"),
        "learning, teaching and assessment": ("2.3", "learning, teaching and assessment"),
        "personalised support": ("2.4", "personalised support"),
        "family learning": ("2.5", "family learning"),
        "transitions": ("2.6", "transitions"),
        "partnerships": ("2.7", "partnerships"),
        "ensuring wellbeing, equality and inclusion":
            ("3.1", "ensuring wellbeing, equality and inclusion"),
        "raising attainment and achievement": ("3.2", "raising attainment and achievement"),
        "increasing creativity and employability":
            ("3.3", "increasing creativity and employability"),
    },
    # How good is our early learning and childcare?, 2016. Shares HGIOS4's
    # numbering; 3.2 is about progress rather than attainment.
    "HGIOELC": {
        "leadership of change": ("1.3", "leadership of change"),
        "learning, teaching and assessment": ("2.3", "learning, teaching and assessment"),
        "ensuring wellbeing, equality and inclusion":
            ("3.1", "ensuring wellbeing, equality and inclusion"),
        "securing children's progress": ("3.2", "securing children's progress"),
    },
    # Care Inspectorate quality framework for daycare of children, 2022.
    "CI-DAYCARE": {
        "nurturing care and support": ("1.1", "nurturing care and support"),
        "children are safe and protected": ("1.2", "children are safe and protected"),
        "play and learning": ("1.3", "play and learning"),
        "children experience high quality facilities":
            ("2.2", "children experience high quality facilities"),
        "children experience high quality spaces":
            ("2.2", "children experience high quality facilities"),
        "quality assurance and improvement are led well":
            ("3.1", "quality assurance and improvement are led well"),
        "staff skills, knowledge and values": ("4.1", "staff skills, knowledge and values"),
        "staff deployment": ("4.3", "staff deployment"),
        # The Care Inspectorate also grades the four key questions that group the
        # indicators above. They are evaluations in their own right, numbered here
        # as "K1".."K4" so they cannot be confused with an indicator.
        "how good is our care, play and learning?":
            ("K1", "how good is our care, play and learning?"),
        "how good is our setting?": ("K2", "how good is our setting?"),
        "how good is our leadership?": ("K3", "how good is our leadership?"),
        "how good is our staff team?": ("K4", "how good is our staff team?"),
    },
    # Quality improvement framework for the early learning and childcare
    # sectors — the joint Education Scotland / Care Inspectorate framework used
    # in reports published from 2025. Its indicators are unnumbered.
    "QIF-ELC": {
        "leadership and management of staff and resources":
            ("", "leadership and management of staff and resources"),
        "staff skills, knowledge, values and deployment":
            ("", "staff skills, knowledge, values and deployment"),
        "learning, teaching and assessment": ("", "learning, teaching and assessment"),
        "nurturing, care and support": ("", "nurturing, care and support"),
        "children's progress": ("", "children's progress"),
        "playing, learning and developing": ("", "playing, learning and developing"),
        "children thrive and develop in quality spaces":
            ("", "children thrive and develop in quality spaces"),
        "wellbeing, inclusion and equality": ("", "wellbeing, inclusion and equality"),
        # Shares its name with HGIOS4 2.2 but carries no number in this framework.
        "curriculum": ("", "curriculum"),
    },
    # Care Inspectorate quality framework for school care accommodation
    # services, which is what a boarding school's residential provision is
    # inspected against. Its key question is numbered 7, as its indicators are.
    "CI-CARE-SERVICE": {
        "how well do we support children and young people's rights and wellbeing?":
            ("K7", "how well do we support children and young people's rights "
                   "and wellbeing?"),
        "children and young people are safe, experience warmth, compassion and "
        "get the most out of life":
            ("7.1", "children and young people are safe, experience warmth, "
                    "compassion and get the most out of life"),
        "leaders and staff have the capacity and resources to meet and champion "
        "children and young people's needs and rights":
            ("7.2", "leaders and staff have the capacity and resources to meet "
                    "and champion children and young people's needs and rights"),
    },
    # Care Inspectorate national care standards themes, used before 2018.
    "CI-STANDARDS": {
        "quality of care and support": ("", "quality of care and support"),
        "quality of environment": ("", "quality of environment"),
        "quality of staffing": ("", "quality of staffing"),
        "quality of management and leadership": ("", "quality of management and leadership"),
    },
}
# Order in which to guess the framework of a row when the table itself does not
# say. Later frameworks reuse earlier labels, so the most common wins.
CATALOGUE_ORDER = ["HGIOS4", "HGIOELC", "CI-DAYCARE", "QIF-ELC", "CI-CARE-SERVICE",
                   "CI-STANDARDS"]
# When each framework was published, as a year-month. A report cannot be graded
# against a framework that did not exist when it was written; see resolve_qi.
# The national care standards precede every report here, hence the empty string.
FRAMEWORK_FROM = {"HGIOS4": "2015-09", "HGIOELC": "2016-02",
                  "CI-DAYCARE": "2021-06", "QIF-ELC": "2025-09",
                  "CI-CARE-SERVICE": "2019-12", "CI-STANDARDS": ""}
# The frameworks that only apply to early learning and childcare, and the HGIOS4
# indicators that only apply to the school stages: 3.2 is about attainment, which
# a nursery reports as HGIOELC 3.2 "securing children's progress" instead, and
# 3.3 is about employability. Which indicators a document reports on is how
# setting_of_evaluations tells the nursery's findings from the school's.
ELC_FRAMEWORKS = {"HGIOELC", "CI-DAYCARE", "QIF-ELC"}
PRIMARY_ONLY_QI = {("HGIOS4", "3.2"), ("HGIOS4", "3.3")}

# --- table geometry ----------------------------------------------------------

# Header row of a grade table: the setting on the left, "Evaluation"/"Grade" on
# the right. pdftotext -layout preserves the column gap.
TABLE_HEADER_RE = re.compile(
    r"^[ \t]*(?P<scope>[^\n]{0,80}?)[ \t]{2,}(?:Evaluations?|Grades?)[ \t]*$", re.M | re.I)
# Where a table stops. "Summary of inspection findings" is the narrative that
# follows a table in a letter about an early learning and childcare setting; the
# running page footer is not on this list because a table can carry on over a page
# break, leaving the last indicator below the footer.
TABLE_END_RE = re.compile(
    r"\n[ \t]*(?:Descriptions of the evaluations|Requirements/recommendations|"
    r"Requirements? (?:and areas for improvement )?made by|"
    r"Areas for improvement made by|"
    r"Areas for Improvement|Summary of inspection findings|What happens next|"
    r"Here are the|A more detailed|HM Inspectors|\d+[ \t]*\|)", re.I)
_GRADE_ALT = (rf"(?:{'|'.join(GRADE_WORDS + NOT_GRADED)})"
              rf"(?:/(?:{'|'.join(GRADE_WORDS)}))?")
# A table row: optional indicator number, label, wide gap, grade.
TABLE_ROW_RE = re.compile(
    rf"^[ \t]*(?:(?P<num>\d\.\d+|QI)[ \t]*[-–—]?[ \t]*)?(?P<name>\S[^\n]{{2,90}}?)"
    rf"[ \t]{{2,}}(?P<grade>{_GRADE_ALT})[ \t]*$", re.M | re.I)
# A tall table cell pushes the grade onto a line of its own. It can land either
# side of its indicator, and a long indicator name occupies two lines:
#
#                              good        Key question 1:                3.1 Quality assurance and
#     Wellbeing, inclusion              How good is our care, play        improvement are led well
#     and equality                      and learning?                                    very good
#                                                            good
GRADE_ONLY_RE = re.compile(rf"^[ \t]+(?P<grade>{_GRADE_ALT})[ \t]*$", re.M | re.I)
# The number of lines one indicator's name may occupy, "Key question 1:" and the
# two lines of the question included.
LABEL_SPAN = 3

# Framework citations. Checked against the text printed beside a table first,
# then against the whole document. A citation is a long phrase that regularly
# wraps onto the next line, so every gap in one has to allow a line break: the
# sentence "using four quality indicators from the Quality improvement\nframework
# for the early learning and childcare sectors" cites QIF-ELC just the same.
def citation(phrase, flags=re.I):
    return re.compile(r"\s+".join(phrase.split(" ")), flags)


FRAMEWORK_MENTIONS = [
    ("QIF-ELC", citation(
        r"Quality improvement framework for the early learning and childcare")),
    ("HGIOELC", citation(r"How good is our early learning and childcare")),
    ("HGIOS4", citation(r"How good is our school\??\s*,?\s*\(?4th edition\)?")),
    ("HGIOS3", citation(r"How good is our school\??\s*,?\s*\(?3rd edition\)?")),
    ("CI-DAYCARE", citation(r"quality framework for daycare of children")),
    ("CI-STANDARDS", citation(r"Care Inspectorate(?:'s)? (?:gradings|standards)")),
    ("CI-CARE-SERVICE", citation(r"school care accommodation service")),
    ("CI-CARE-SERVICE", citation(r"care service (?:evaluations|grades)")),
]

# Normalised setting labels; anything unrecognised is kept verbatim.
SETTING_ALIASES = [
    ("nursery class", re.compile(r"nursery|early learning and childcare|\bELC\b|"
                                 r"early years|early childhood|kindergarten|"
                                 r"sgoil-àraich|pre.?5|pre.?school", re.I)),
    ("primary stages", re.compile(r"primary", re.I)),
    ("secondary stages", re.compile(r"secondary", re.I)),
    ("special school", re.compile(r"special", re.I)),
    ("whole school", re.compile(r"^(?:whole )?school$", re.I)),
]
# Table headings that name no setting, so the setting must be carried over.
NOT_A_SETTING_RE = re.compile(
    r"^(?:detailed evaluations?|care inspectorate standards|quality indicators?|"
    r"ality indicators?)?$", re.I)
# Filename tokens that say which setting a Summarised Inspection Findings
# document covers, since a SIF has no table header to read it from.
NURSERY_NAME_RE = re.compile(
    r"nursery|early childhood|early learning|\bELC\b|\bEYC\b|kindergarten|"
    r"sgoil.?àraich|sgoil.?araich|pre.?5|pre.?school|playgroup|creche|crèche", re.I)
# A name on a document's title page names the nursery as its subject when the name
# ends there: "Cuiken Primary School Nursery Class" is the nursery's own findings.
# A conjunction makes two subjects of it — "St Mary's (Leith) RC Primary School and
# Nursery Class" covers both settings, as does the Gaelic "agus" — and then the
# indicators reported on decide instead.
NURSERY_SUBJECT_RE = re.compile(
    r"(?:nursery(?: class)?|early learning(?: and childcare)?(?: class)?|"
    r"early years(?: class)?|\bELC(?: class)?|kindergarten)\s*$", re.I)
TWO_SUBJECTS_RE = re.compile(r"\b(?:and|agus)\b", re.I)
# Where a document's title page ends. Summarised inspection findings open with the
# name, the council and the date; a letter to parents and carers has no title page
# at all, and names the school mid-sentence.
TITLE_BLOCK_END_RE = re.compile(r"key contextual information|^[ \t]*dear parent", re.I | re.M)

# --- other fields ------------------------------------------------------------

GENRE_BY_TOKEN = {
    "ins": "inspection report (letter to parents/carers)",
    "sif": "summarised inspection findings",
    "aie": "pre-inspection questionnaire summary",
    "vl": "visit letter",
    "fi": "follow-up inspection letter",
    "fu": "follow-up letter",
    "pv": "progress visit letter",
    "pr": "progress report",
    "fr": "final report",
    "ir": "inspection report",
}

MONTHS = ("January|February|March|April|May|June|July|August|September|October|"
          "November|December")
MONTH_NUM = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], start=1)}
# Tried in order; the first hit wins. Each ties the date to an actual visit —
# follow-up letters also say "In August 2018, HM Inspectors published a letter",
# which refers to a different, earlier inspection.
INSPECTION_DATE_PATTERNS = [
    re.compile(rf"[Ii]nspection week:?\s*(?P<d>\d{{1,2}})\s+(?P<m>{MONTHS})\s+(?P<y>\d{{4}})"),
    re.compile(rf"\bIn\s+(?P<m>{MONTHS})\s+(?P<y>\d{{4}}),?\s+"
               r"(?:a team of\s+)?[^.]{0,120}?\b(?:visited|inspected|carried out)"),
    re.compile(rf"\bvisit(?:ed)?\b[^.]{{0,40}}?\bin\s+(?P<m>{MONTHS})\s+(?P<y>\d{{4}})"),
    re.compile(rf"(?:visited|inspected)[^.]{{0,80}}?\bon\s+(?P<d>\d{{1,2}})\s+"
               rf"(?P<m>{MONTHS})\s+(?P<y>\d{{4}})"),
]
# The publication date a report's file name ends with, ddmmyy, sometimes followed
# by the marker for a Gaelic translation. The lookbehind keeps the last six digits
# of a seven-digit SEED code from being read as a date; see date_from_name.
FILENAME_DATE_RE = re.compile(
    r"(?<!\d)(?P<d>\d{2})(?P<m>\d{2})(?P<y>\d{2})(?:-(?:gaelic|gv))?$")

# The date printed on the cover of a report: its publication date.
REPORT_DATE_RE = re.compile(
    rf"^[ \t]*(?P<d>\d{{1,2}})\s+(?P<m>{MONTHS})\s+(?P<y>\d{{4}})[ \t]*$", re.M)

# Page footer, which may run over several lines:
#   1 |   Summarised inspection findings
#         Obsdale Primary School (5117224)
#         The Highland Council                            © Crown Copyright
FOOTER_RE = re.compile(r"^[ \t]*\d+[ \t]*\|(?P<body>.{0,300}?)©\s*Crown Copyright",
                       re.M | re.S)
SEED_RE = re.compile(r"\b(\d{7})\b")
SEED_LABELLED_RE = re.compile(r"SEED\s*(?:no\.?|number)?\s*:?\s*(\d{7})", re.I)
# Care Inspectorate service number, present when a nursery or boarding house is
# also a registered care service.
CARE_SERVICE_RE = re.compile(r"\b(CS\d{10,})\b")

# Best-effort numbers from the SIF "Key contextual information" prose. The prose
# is inconsistent and often qualitative ("a majority", "just over 40%", "one
# fifth"), so these columns are supplementary: the authoritative roll, free-meal
# registration and attendance figures come from the Scottish Government school
# level summary statistics, joined on SEED code in stage 5.
CONTEXT_PATTERNS = {
    "roll_in_report": re.compile(
        r"(?:(?:school |primary )?roll (?:is|was|consisted of|of)|"
        r"[Cc]urrently,?|[Tt]here are)"
        r"[^.\d]{0,30}?([\d,]{2,6})\b(?![\d,]*\s*%)", re.I),
    "attendance_pct_in_report": re.compile(
        r"(?:attendance[^.]{0,60}?|there was\s*)(\d{1,3}(?:\.\d+)?)\s*%", re.I),
    "pef_gbp_in_report": re.compile(
        r"(?:pupil equity fund(?:ing)?|\bPEF\b)[^.]{0,45}?£\s*([\d,]+)|"
        r"£\s*([\d,]+)[^.]{0,45}?(?:pupil equity fund(?:ing)?|\bPEF\b)", re.I),
    "asn_pct_in_report": re.compile(
        r"(\d{1,3}(?:\.\d+)?)\s*(?:%|per cent)[^.]{0,45}?additional support", re.I),
    "fsm_pct_in_report": re.compile(
        r"(\d{1,3}(?:\.\d+)?)\s*(?:%|per cent)[^.]{0,45}?free school meals", re.I),
    "eal_pct_in_report": re.compile(
        r"(\d{1,3}(?:\.\d+)?)\s*(?:%|per cent)[^.]{0,45}?English as an additional", re.I),
}

# The verbatim school-context paragraph of a SIF: the richest single source of
# notes of interest (staffing churn, campus history, SIMD profile, ASN mix).
CONTEXT_SECTION_RE = re.compile(
    r"Key contextual [Ii]nformation\s*(?P<body>.*?)"
    r"(?=\n[ \t]*\d\.\d[ \t]+[A-Z]|\Z)", re.S)

# The closing section of an inspection letter states what HM Inspectors will do
# next: the published verdict on whether the school needs further scrutiny.
FOLLOW_UP_RE = re.compile(r"What happens (?:next|now)\??\s*(?P<body>.*?)"
                          r"(?=\n[ \t]*\d+[ \t]*\||\Z)", re.S)
FOLLOW_UP_RULES = [
    ("further inspection", re.compile(
        r"return to (?:carry out|undertake|conduct) a further inspection", re.I)),
    ("no further visits", re.compile(
        r"(?:make no more visits|no further visits|"
        r"will not (?:be )?mak\w* any (?:more|further) visits)", re.I)),
    ("further visit", re.compile(
        r"(?:carry out|make) (?:another|a further) visit|we will (?:visit|return)\b", re.I)),
    ("progress report requested", re.compile(
        r"(?:report on progress|a report[^.]{0,60}progress|progress report)", re.I)),
]


# --- helpers -----------------------------------------------------------------

def normalise(text):
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("‘", "'")).strip()


def prepare(text):
    """Straighten apostrophes and turn page breaks into line breaks.

    pdftotext emits a form feed immediately before the first line of each page,
    so without this a table row that happens to start a page looks like
    "\\x0c 2.3 Learning, teaching and assessment   satisfactory" and no
    line-anchored pattern can match it.
    """
    return text.replace("’", "'").replace("‘", "'").replace("\f", "\n")


def to_text(pdf_path):
    """pdftotext -layout, cached. Layout mode keeps grades beside their indicator."""
    TXT_DIR.mkdir(parents=True, exist_ok=True)
    txt_path = TXT_DIR / f"{pdf_path.stem}.txt"
    if not txt_path.exists() or txt_path.stat().st_mtime < pdf_path.stat().st_mtime:
        subprocess.run(["pdftotext", "-layout", str(pdf_path), str(txt_path)],
                       check=True, capture_output=True)
    return txt_path.read_text(encoding="utf-8", errors="replace")


def genre(pdf_name):
    name = pdf_name.lower()
    tokens = re.split(r"[-_]", name)
    gaelic = "gaelic" in name or "gv" in tokens
    for token in tokens:
        # A school inspected twice in one publication run gets "ins2", "ins3".
        base = re.sub(r"\d+$", "", token)
        if base in GENRE_BY_TOKEN:
            return GENRE_BY_TOKEN[base], base, gaelic
    # Filenames before about 2020 run the tokens together: "dronganpsfi191119".
    run_on = re.search(rf"({'|'.join(GENRE_BY_TOKEN)})\d{{6}}(?:\D|$)", name)
    if run_on:
        return GENRE_BY_TOKEN[run_on.group(1)], run_on.group(1), gaelic
    return "", "", gaelic


def setting(scope_label):
    """Collapse a table heading such as "for the nursery class" to a stable label."""
    label = normalise(scope_label)
    if NOT_A_SETTING_RE.match(label):
        return ""
    label = re.sub(r"^(?:quality indicators?\s*)?(?:for\s+)?(?:the\s+)?", "",
                   label, flags=re.I).strip()
    if not label:
        return ""
    for name, pattern in SETTING_ALIASES:
        if pattern.search(label):
            return name
    return label.lower()


def framework_of(text):
    """The framework cited first in `text`.

    Used on the text following a table, where the citation belonging to the
    table comes first: a primary-school table is followed by "How good is our
    school (4th edition) Appendix 3" and then, further down, by the
    announcement of the next table's framework.
    """
    hits = [(m.start(), name) for name, pattern in FRAMEWORK_MENTIONS
            for m in pattern.finditer(text)]
    return min(hits)[1] if hits else ""


def framework_nearest(text):
    """The framework cited last in `text`.

    Used on the run-up to a table, where an earlier table's citation would
    otherwise win: a Care Inspectorate table is preceded by "Here are the Care
    Inspectorate's gradings", but further back sits the previous table's "How
    good is our early learning and childcare?".
    """
    hits = [(m.start(), name) for name, pattern in FRAMEWORK_MENTIONS
            for m in pattern.finditer(text)]
    return max(hits)[1] if hits else ""


def catalogue_key(name):
    """Normalise a row label to the form used as a catalogue key."""
    key = re.sub(r"[.:]$", "", name.lower()).strip()
    key = re.sub(r",(\s+and\b)", r"\1", key)          # "playing, learning, and developing"
    # The Care Inspectorate prints its key questions numbered, on a line of
    # their own: "Key question 1:" / "How good is our care, play and learning?"
    key = re.sub(r"^key question\s*\d*\s*:?\s*", "", key)
    return re.sub(r"[`']$", "", key)


def resolve_qi(name, framework, date=""):
    """Map a table row label to (framework, number, canonical name).

    `date` is when the report was written. A framework published after it cannot
    be the one a row is graded against, however well the label matches, so those
    catalogues are passed over: a 2019 report whose narrative heading reads
    "Wellbeing, inclusion and equality" is not being inspected under a framework
    from 2025.
    """
    key = catalogue_key(name)
    order = ([framework] if framework in QI_CATALOGUE else []) + CATALOGUE_ORDER
    if date:
        order = [name for name in order if FRAMEWORK_FROM[name] <= date[:7]]
    for candidate in order:
        entry = QI_CATALOGUE[candidate].get(key)
        if entry:
            # `order` puts the cited framework first, so a label it defines wins;
            # otherwise the catalogue that does define it names the framework.
            return candidate, entry[0], entry[1]
    return framework, "", key


def parse_grade(raw):
    """Split "satisfactory/adequate" into a scale point and keep the verbatim text."""
    words = [w.strip() for w in raw.lower().split("/")]
    point = next((SCALE_LEVEL[w] for w in words if w in SCALE_LEVEL), "")
    label = next((w for w in words if w in SCALE_LEVEL), "")
    return label, point, raw.lower()


# --- extraction --------------------------------------------------------------

def strip_footers(text):
    """Drop running page footers so section text does not swallow them."""
    return FOOTER_RE.sub(" ", text)


def table_regions(text):
    """Yield (setting, framework, body, span) for each grade table."""
    headers = list(TABLE_HEADER_RE.finditer(text))
    for i, header in enumerate(headers):
        limit = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        body = text[header.end():limit]
        end = TABLE_END_RE.search(body)
        # The framework is cited immediately after the table ("Descriptions of
        # the evaluations are available from: ...") or announced just before it.
        after = body[end.start():end.start() + 300] if end else ""
        before = text[max(0, header.start() - 700):header.start()]
        if end:
            body = body[:end.start()]
        yield (setting(header.group("scope")),
               framework_of(after) or framework_nearest(before),
               body,
               (header.start(), header.end() + len(body)))


def known_label(name, framework=None):
    """Whether any framework's catalogue recognises this row label."""
    key = catalogue_key(name)
    return any(key in QI_CATALOGUE[candidate] for candidate in QI_CATALOGUE)


def body_lines(body):
    """Every line of a table body with the offsets it occupies."""
    lines, position = [], 0
    for line in body.split("\n"):
        lines.append((position, position + len(line), line))
        position += len(line) + 1
    return lines


def split_number(text):
    """Separate a leading indicator number from the label it precedes."""
    match = re.match(r"(?P<num>\d\.\d+|QI)[ \t]*[-–—]?[ \t]*(?P<rest>.*)$", text)
    return (match.group("num"), match.group("rest").strip()) if match else ("", text)


def wrapped_name(lines, index, name, claimed):
    """Join the lines a name too long for its cell wrapped onto.

    The overflow can precede the line carrying the grade, follow it, or both:

        7.2 - Leaders and staff have the capacity and resources to
        meet and champion children and young people's needs and         good
        rights

    Returns (number, name, the extra lines used), or an empty list of lines if
    no arrangement produces a name the catalogue recognises.
    """
    for before, after in ((0, 1), (1, 0), (1, 1), (0, 2), (2, 0)):
        head, tail = list(range(index - before, index)), list(range(index + 1, index + 1 + after))
        if any(i < 0 or i >= len(lines) or i in claimed or not lines[i][2].strip()
               for i in head + tail):
            continue
        joined = normalise(" ".join([lines[i][2] for i in head] + [name]
                                    + [lines[i][2] for i in tail]))
        number, candidate = split_number(joined)
        if known_label(candidate):
            return number, candidate, head + tail
    return "", name, []


def is_grade_only(line):
    """Whether a line holds nothing but a grade, as a tall table cell prints."""
    return bool(GRADE_ONLY_RE.match(line))


def text_blocks(lines, claimed):
    """Runs of consecutive lines holding text, split at blank and claimed lines.

    A row too tall for one line prints as such a run: each indicator's name on
    one or two lines and its grade on another, in whichever order pdftotext
    happens to emit them.
    """
    out, block = [], []
    for index, (_start, _end, line) in enumerate(lines):
        if line.strip() and index not in claimed:
            block.append(index)
        elif block:
            out.append(block)
            block = []
    return out + ([block] if block else [])


def labels_in_block(lines, indices):
    """Group a block's non-grade lines into indicator names, in reading order.

    Lines are taken greedily, fewest first, so "Key question 3:" joins the line
    naming the question and "3.1 Quality assurance and" joins its tail. A line
    the catalogue does not recognise stands as a name on its own, so an
    unrecognised indicator still reports its grade.
    """
    fragments = [i for i in indices if not is_grade_only(lines[i][2])]
    labels, position = [], 0
    while position < len(fragments):
        taken = None
        for size in range(1, LABEL_SPAN + 1):
            group = fragments[position:position + size]
            if len(group) < size:
                break
            if known_label(label_text(lines, group)[1]):
                taken = group
                break
        labels.append(taken or fragments[position:position + 1])
        position += len(taken or [None])
    return labels


def label_text(lines, group):
    """The (number, name) a group of lines spells out."""
    return split_number(normalise(" ".join(lines[i][2] for i in group)))


def pair_grades_to_labels(labels, grades):
    """Match each grade line to the name printed nearest it.

    The grade of a tall cell can land above its name, below it, or between the
    two lines of it, so position within the block decides rather than a fixed
    direction. A tie goes to the name above, which is the reading order of a
    table whose cells all wrap.
    """
    pairs, free = [], list(range(len(labels)))
    for grade in grades:
        if not free:
            break
        chosen = min(free, key=lambda i: (min(abs(grade - line) for line in labels[i]), i))
        free.remove(chosen)
        pairs.append((labels[chosen], grade))
    return pairs


Row = collections.namedtuple("Row", "start end number name grade")


def table_rows(body, framework):
    """Return a Row per graded row in one table body, in order of appearance.

    Rows printed on one line are read first and claim their text; what is left
    is read block by block, pairing each grade printed on a line of its own with
    the name printed nearest it. Claiming keeps a name from being counted twice.
    """
    lines = body_lines(body)
    claimed, out = set(), []
    for match in TABLE_ROW_RE.finditer(body):
        name, number = normalise(match.group("name")), match.group("num")
        index = next(i for i, (start, end, _) in enumerate(lines)
                     if start <= match.start() <= end)
        if not known_label(name):
            wrapped_number, joined, extra = wrapped_name(lines, index, name, claimed)
            if extra:
                name, number = joined, wrapped_number or number
                claimed.update(extra)
        if NOT_A_SETTING_RE.match(name) or not name.strip("|. "):
            continue
        claimed.add(index)
        out.append(Row(match.start(), match.end(), number, name, match.group("grade")))

    for block in text_blocks(lines, claimed):
        grades = [i for i in block if is_grade_only(lines[i][2])]
        if not grades:
            continue
        for group, index in pair_grades_to_labels(labels_in_block(lines, block), grades):
            number, name = label_text(lines, group)
            if NOT_A_SETTING_RE.match(name) or not name.strip("|. "):
                continue
            start, end, line = lines[index]
            out.append(Row(start, end, number, name, GRADE_ONLY_RE.match(line).group("grade")))
    return sorted(out)


def section_headings(text):
    """SIF section headings: "1.3 Leadership of change" with the grade beside it.

    The number is optional because the early learning and childcare framework
    numbers none of its indicators — there the heading is just "Curriculum
    good". Requiring the whole line to be a known indicator name keeps that
    looser form from matching prose.

    HM Inspectors comment on some indicators without evaluating them — 2.1
    Safeguarding and child protection is always reported this way — so headings
    with no grade are recorded too.
    """
    # The Care Inspectorate's key questions are excluded: they only ever appear
    # as rows of a grade table, and "How good is our setting?" as a bare line
    # would otherwise match ordinary report headings.
    names = "|".join(re.escape(name) for framework in QI_CATALOGUE
                     for name in QI_CATALOGUE[framework]
                     if not name.startswith("how good is our"))
    pattern = re.compile(
        rf"^[ \t]*(?:(?P<num>\d\.\d+)[ \t]+)?(?P<name>{names})"
        rf"(?:[ \t]{{2,}}(?P<grade>{'|'.join(GRADE_WORDS)}))?[ \t]*$", re.M | re.I)
    for match in pattern.finditer(text):
        yield match


def extract_evaluations(text, default_setting, document_framework, date="",
                        title_setting=""):
    # Read the whole document before placing anything, because which setting an
    # evaluation belongs to is argued from the indicators the document reports on
    # as a whole; see setting_of_evaluations.
    found, outside_tables, last_scope = [], list(text), ""
    for scope, framework, body, (start, end) in table_regions(text):
        outside_tables[start:end] = " " * (end - start)
        # A Care Inspectorate table is headed "Detailed evaluations" or "Care
        # Inspectorate standards", which names no setting; it always follows the
        # table for the setting it grades.
        scope = scope or last_scope
        last_scope = scope
        for printed in table_rows(body, framework):
            found.append((scope, "grade table", printed.number, printed.name,
                          printed.grade, resolve_qi(printed.name, framework, date)))
    # Only outside the tables: a Care Inspectorate table's rows are numbered too,
    # and would otherwise be counted a second time as section headings.
    for match in section_headings("".join(outside_tables)):
        name = normalise(match.group("name"))
        found.append(("", "summarised findings heading", match.group("num"), name,
                      match.group("grade"),
                      resolve_qi(name.lower(), document_framework, date)))

    document_setting = setting_of_evaluations(
        title_setting, default_setting, [qi for *_rest, qi in found])
    rows = []
    for scope, source, printed_number, printed_name, grade, qi in found:
        resolved, number, canonical = qi
        label, point, raw = (parse_grade(grade) if grade
                             else ("", "", "reported, not evaluated"))
        rows.append({
            "evaluated_setting": setting_of_row(
                scope or document_setting or (
                    "nursery class" if resolved in ELC_FRAMEWORKS else "primary stages"),
                resolved),
            "qi_framework": resolved or document_framework,
            "qi_number": printed_number if printed_number and printed_number != "QI"
                         else number,
            "qi_name": canonical,
            "qi_name_in_report": printed_name,
            "evaluation": label,
            "evaluation_raw": raw,
            "evaluation_level": point,
            "source": source,
        })
    # A grade can be printed twice in one document (a table repeated in a
    # summary); keep the first, preferring a real grade over "not evaluated".
    best = {}
    for row in rows:
        key = (row["evaluated_setting"], row["qi_framework"], row["qi_number"],
               row["qi_name"])
        if key not in best or (not best[key]["evaluation"] and row["evaluation"]):
            best[key] = row
    return list(best.values())


def extract_inspection_date(text):
    for pattern in INSPECTION_DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        groups = match.groupdict()
        month, year = MONTH_NUM[groups["m"]], int(groups["y"])
        day = groups.get("d")
        if day:
            return f"{year:04d}-{month:02d}-{int(day):02d}", "day"
        return f"{year:04d}-{month:02d}", "month"
    return "", ""


def date_from_name(stem):
    """The publication date a report's file name ends with, ddmmyy.

    Some names end with the school's seven-digit SEED code instead, whose last
    six digits look much the same, so the digits are only read as a date when
    they are not part of a longer number and do spell out a real one:

        st-marys-ps-ins-250225      -> 2025-02-25
        st-marys-ps-ins-250225-gv   -> 2025-02-25   (the Gaelic translation)
        arisaig-ps-aie-5133327      -> ""           (a SEED code)
        kinellar-snc-aie-120534     -> ""           (nothing published in 2034)
    """
    match = FILENAME_DATE_RE.search(stem)
    if not match:
        return ""
    day, month, year = (int(match.group(part)) for part in ("d", "m", "y"))
    try:
        date = datetime.date(2000 + year, month, day)
    except ValueError:
        return ""
    # A report cannot have been published in the future, so digits that read as
    # a date still to come are something else, or a slip by the publisher.
    return date.isoformat() if date <= datetime.date.today() else ""


def extract_report_date(text):
    match = REPORT_DATE_RE.search(text[:4000])
    if not match:
        return ""
    return (f"{int(match.group('y')):04d}-{MONTH_NUM[match.group('m')]:02d}-"
            f"{int(match.group('d')):02d}")


def extract_footer(text):
    """SEED code, school name and council, from the running page footer."""
    seed, council, school = "", "", ""
    labelled = SEED_LABELLED_RE.search(text)
    if labelled:
        seed = labelled.group(1)
    for match in FOOTER_RE.finditer(text):
        lines = [line for line in (normalise(l) for l in match.group("body").split("\n"))
                 if line]
        seed_line = next((line for line in lines if SEED_RE.search(line)), "")
        if not seed_line:
            continue
        seed = seed or SEED_RE.search(seed_line).group(1)
        stripped = re.sub(r"\s*\(?\b(?:\d{7}|CS\d{10,})\b\)?", "", seed_line).strip(" ,")
        # Inspection letters put it all on one comma-separated line; summarised
        # findings use one line for the school and the next for the council.
        parts = [part.strip() for part in stripped.split(",") if part.strip()]
        after = lines[lines.index(seed_line) + 1:]
        school = parts[0] if parts else ""
        if len(parts) > 1:
            council = ", ".join(parts[1:])
        elif after:
            council = re.sub(r"\s*\(?\b(?:\d{7}|CS\d{10,})\b\)?", "", after[0]).strip(" ,")
        break
    if not seed:
        head = SEED_RE.search(text[:2000])
        if head:
            seed = head.group(1)
    return seed, school, council


def extract_context(text):
    """The school-context paragraph, verbatim, plus any numbers stated in it."""
    match = CONTEXT_SECTION_RE.search(text)
    body = normalise(strip_footers(match.group("body"))) if match else ""
    out = {"context_notes": body}
    for field, pattern in CONTEXT_PATTERNS.items():
        hit = pattern.search(body)
        value = next((g for g in hit.groups() if g), "") if hit else ""
        out[field] = value.replace(",", "")
    return out


def extract_follow_up(text):
    match = FOLLOW_UP_RE.search(text)
    if not match:
        return {"follow_up_action": "", "follow_up_notes": ""}
    body = normalise(strip_footers(match.group("body")))
    action = next((name for name, pattern in FOLLOW_UP_RULES if pattern.search(body)), "")
    return {"follow_up_action": action, "follow_up_notes": body}


def default_setting_for(pdf_stem, school_name):
    """A summarised-findings document covers one setting and has no table header.

    The nursery of a primary school gets its own document, distinguished only by
    its title and filename ("sgoil-àraich-bun-sgoil-shleite-sif", "...-nc-sif").
    """
    if NURSERY_NAME_RE.search(school_name) or NURSERY_NAME_RE.search(pdf_stem):
        return "nursery class"
    return "primary stages"


def setting_named_in_title(text):
    """"nursery class" where a document's title page says that is its subject.

    Read from the title page rather than from the running footer, which is not
    always the document's own: the Sgoil an t-Òib school findings are footed
    "Leverhulme Memorial Primary School Nursery Class (6203736)" while their title
    page reads "Sgoil an t-Òib - Leverhulme Memorial Primary School". Each line is
    tested on its own because a title can wrap.

    Only the nursery can be told this way, and only where it is the whole subject
    of a line; see NURSERY_SUBJECT_RE.
    """
    end = TITLE_BLOCK_END_RE.search(text[:2000])
    block = text[:end.start()] if end else text[:800]
    for line in block.split("\n"):
        line = normalise(line)
        if NURSERY_SUBJECT_RE.search(line) and not TWO_SUBJECTS_RE.search(line):
            return "nursery class"
    return ""


def setting_of_row(setting, framework):
    """The last word on one evaluation's setting, which its framework has.

    An early learning and childcare framework has nothing to say about the school
    stages, so a table heading that puts its indicators there is wrong however
    plainly it is printed. Both ways of going wrong occur: Glaitness Nursery's
    letter heads the nursery's own HGIOELC evaluations "Quality indicators for the
    primary stages", and where a heading wraps onto two lines
    (carlieth-psnc-ins-260526) the nursery table appears to have no heading at all
    and would otherwise inherit the primary school's.

    The reverse is not a rule: HM Inspectors do sometimes report a nursery under
    the school's own indicator, as the Cuiken nursery class findings do with 3.2
    Raising attainment and achievement.
    """
    if framework in ELC_FRAMEWORKS and setting != "nursery class":
        return "nursery class"
    return setting


def setting_of_evaluations(title_setting, default_setting, resolved):
    """Which setting a document's evaluations belong to.

    A document that names the nursery as its whole subject settles it: the Cuiken
    nursery class findings are headed "3.2 Raising attainment and achievement",
    the school's indicator rather than the nursery's, and are still the nursery's
    findings.

    Otherwise the indicators reported on say, because three of the frameworks only
    apply to early learning and childcare and two HGIOS4 indicators only apply to
    the school stages. That evidence has to be relied on because the file name and
    the title so often do not say: a school called "X Primary School and Nursery
    Class" names both settings whichever of the two the document is about,
    "hilton-of-cadboll-psnc-ins" is the nursery's own letter while
    "st-marys-episcopal-psnc-ins" is the school's, and a nursery's summarised
    findings can be named "-ey-sif".

    Returns "" where a document reports on both, leaving each evaluation to be
    placed by its own framework.
    """
    if title_setting:
        return title_setting
    frameworks = {framework for framework, _number, _name in resolved}
    numbers = {(framework, number) for framework, number, _name in resolved}
    early_years, school_stages = frameworks & ELC_FRAMEWORKS, numbers & PRIMARY_ONLY_QI
    if early_years and school_stages:
        return ""
    if early_years:
        return "nursery class"
    if school_stages:
        return "primary stages"
    return default_setting


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--glob", default="*.pdf")
    parser.add_argument("--pdf-dir", default=str(PDF_DIR))
    args = parser.parse_args()

    pdfs = sorted(Path(args.pdf_dir).glob(args.glob))
    if not pdfs:
        sys.exit(f"no PDFs matched {args.pdf_dir}/{args.glob}")

    meta_rows, eval_rows = [], []
    for i, pdf in enumerate(pdfs, 1):
        try:
            text = prepare(to_text(pdf))
        except subprocess.CalledProcessError as exc:
            print(f"  !! {pdf.name}: pdftotext failed ({exc})", file=sys.stderr)
            continue
        report_genre, token, is_gaelic = genre(pdf.stem)
        seed, school, council = extract_footer(text)
        inspection_date, precision = extract_inspection_date(text)
        report_date = extract_report_date(text)
        document_framework = framework_of(text)
        evaluations = extract_evaluations(
            text, default_setting_for(pdf.stem, school), document_framework,
            report_date or inspection_date, setting_named_in_title(text))
        care_service = CARE_SERVICE_RE.search(text)
        meta_rows.append({
            "pdf_name": pdf.stem,
            "report_genre": report_genre,
            "genre_token": token,
            "gaelic_version": is_gaelic,
            "seed_code": seed,
            "care_service_number": care_service.group(1) if care_service else "",
            "school_name_in_report": school,
            "council_in_report": council,
            "report_date": report_date,
            "inspection_date": inspection_date,
            "inspection_date_precision": precision,
            "frameworks_cited": "|".join(
                name for name, pattern in FRAMEWORK_MENTIONS if pattern.search(text)),
            "n_evaluations": sum(1 for e in evaluations if e["evaluation"]),
            "n_indicators_reported": len(evaluations),
            "chars": len(text),
            **extract_follow_up(text),
            **extract_context(text),
        })
        for row in evaluations:
            eval_rows.append({"pdf_name": pdf.stem, "seed_code": seed,
                              "inspection_date": inspection_date, **row})
        if i % 250 == 0:
            print(f"  {i}/{len(pdfs)}", file=sys.stderr)

    META_CSV.parent.mkdir(parents=True, exist_ok=True)
    for path, rows in [(META_CSV, meta_rows), (EVAL_CSV, eval_rows)]:
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"{len(rows)} rows -> {path}")


if __name__ == "__main__":
    main()

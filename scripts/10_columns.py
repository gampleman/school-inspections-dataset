"""Write docs/columns.md: what every column of every sheet is, and how full it is.

The fill counts and the examples are read from the sheets as they were last built,
so the dictionary cannot drift from the data. The prose is written here, once per
column, except for the grade columns, which are described from the indicator they
carry -- there are 29 of them and they differ only in which indicator and which
setting they are for.

    python scripts/10_columns.py

Reads data/processed/*.csv and data/interim/school_fees.csv; writes docs/columns.md.
"""

import csv
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed"
INTERIM = ROOT / "data" / "interim"
OUT = ROOT / "docs" / "columns.md"

spec = importlib.util.spec_from_file_location("build", ROOT / "scripts/05_build_dataset.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

SHEETS = [
    ("Inspections", PROCESSED / "inspections.csv",
     "One row per inspection event: a visit, or a piece of follow-up published "
     "about one. Grades are columns, so a school's inspection is one row wide."),
    ("Schools", PROCESSED / "schools.csv",
     "One row per school on any of the registers, whether it appears in this "
     "corpus of inspections or not. Joined to the other sheets on seed_code."),
    ("Grades", PROCESSED / "inspection_evaluations.csv",
     "One row per grade, the tidy form of what the Inspections sheet holds as "
     "columns. Use this sheet for the indicators too rare to earn a column, and "
     "when you need to know which framework a grade was given under."),
    ("Tuition fees", INTERIM / "school_fees.csv",
     "One row per fee-charging school and session the inspectorate published "
     "something about, priced or not. A row that could not be priced says why."),
    ("Scale", PROCESSED / "reference_scale.csv",
     "What each level of each grading scale means, in the inspectorate's own "
     "words. This is the sheet that makes a grade in the other sheets mean "
     "something."),
    ("Frameworks", PROCESSED / "reference_frameworks.csv",
     "The documents inspectors grade against, and which scale each one uses."),
    ("Quality indicators", PROCESSED / "reference_quality_indicators.csv",
     "Every indicator each framework defines, whether or not this corpus grades "
     "it."),
    ("Methodology timeline", PROCESSED / "reference_methodology_timeline.csv",
     "Changes to how inspections are carried out and reported, in date order. "
     "Two grades either side of a change here are not strictly comparable."),
    ("Framework usage", PROCESSED / "reference_framework_usage.csv",
     "Which framework the reports of each year cite, so a change of framework "
     "can be seen happening in the corpus rather than taken on trust."),
]

# Columns that mean the same thing wherever they appear.
SHARED = {
    "event_id": "Identifier for the inspection event, built as "
                "`seed_code_publicationdate_eventtype`. Joins the Grades sheet to "
                "the Inspections sheet.",
    "seed_code": "The school's Scottish Candidate Number seed code, the identifier "
                 "every Scottish register uses. Joins every sheet to Schools.",
    "school_name": "The school's name as the register gives it, or as the report "
                   "gives it where the school has since left the register.",
    "local_authority": "The council the school belongs to, or in the independent "
                       "sector the council whose area it sits in.",
    "sector": "`public` for a school funded by a council or grant-aided, "
              "`independent` for a fee-charging school. Blank where the school is "
              "no longer on any register.",
    "school_kind": "`general` or `special`. A special school, unit or department is "
                   "one the registers flag as such, or that the Registrar records "
                   "as a school for additional support needs.",
    "boarding": "`yes` if the school has residential accommodation registered with "
                "the Care Inspectorate, `no` if it does not. Blank where a "
                "registered service could not be tied to a school with confidence.",
    "event_type": "What kind of event the documents describe: `inspection`, "
                  "`follow-up`, `visit letter`, `progress report`, `questionnaire` "
                  "or `other`.",
    "inspection_date": "When inspectors were in the school, from the report itself. "
                       "Blank where the document gives no visit date.",
    "inspection_date_precision": "`day` where the report gives a date, `month` "
                                 "where it gives only a month.",
    "report_published": "The date the inspectorate published the document, always "
                        "known.",
    "care_service_number": "The Care Inspectorate's registration number for the "
                           "school's boarding service, where it has one.",
    "qi_number": "The indicator's number in its framework, e.g. `2.3`. The Care "
                 "Inspectorate's key questions are numbered `K1`-`K4`. Blank for "
                 "the early-years indicators that reports name but do not number.",
    "qi_name": "The indicator's name, lowercased and normalised so the same "
               "indicator reads the same way in every row.",
    "framework": "Short code for the framework: `HGIOS4`, `HGIOELC`, `QIF-ELC`, "
                 "`CI-DAYCARE`, `CI-STANDARDS`, `CI-CARE-SERVICE`.",
    "notes": "What a reader of this row needs to know that the other columns do not "
             "say.",
}

DESCRIPTIONS = {
    "Inspections": {
        "year_founded": "The year the school was founded. The thinnest column here: "
                        "no register records it. See year_founded_source in Schools "
                        "for where each one came from.",
        "tuition_fee_at_inspection_gbp": "Annual day tuition for the last year of "
                                         "primary, as the school published it for "
                                         "the session of this visit, in pounds. "
                                         "Blank for council schools, which charge "
                                         "none, and for sessions that could not be "
                                         "priced.",
        "tuition_fee_real_gbp_2026": "The same fee in the prices of price_base_month "
                                     "in the Tuition fees sheet, deflated with the "
                                     "ONS Consumer Prices Index (series D7BT).",
        "tuition_fee_session": "The school session the fee is for, written "
                               "`2024-2025` for the August-to-July year. A fee is "
                               "never taken from a neighbouring session.",
        "tuition_fee_basis": "How the figure was arrived at: the stage it is for, "
                             "whether the schedule stated it annually or termly, "
                             "who it is charged to, and its VAT treatment.",
        "tuition_fee_source": "The address the schedule was read from and the date "
                              "the Internet Archive captured it.",
        "frameworks_cited": "Which frameworks the documents of this event name, "
                            "`|`-separated.",
        "n_documents": "How many documents the inspectorate published for this "
                       "event. A single inspection normally produces a letter to "
                       "parents, a summarised findings page and a school "
                       "information form.",
        "documents": "The documents themselves, by their filename stem, "
                     "`|`-separated.",
        "document_genres": "What each of those documents is, in the same order.",
        "gaelic_version": "`yes` where the inspectorate also published the report in "
                          "Gàidhlig.",
        "follow_up_action": "What the inspectorate said it would do next: `no "
                            "further visits`, `progress report requested`, `further "
                            "inspection`, or a continued engagement.",
        "follow_up_notes": "The inspectorate's own sentence saying so, quoted.",
        "context_notes": "The report's description of the school and its "
                         "circumstances, quoted. This is where the special notes of "
                         "interest are -- a new headteacher, a merger, a building "
                         "programme, a roll that has doubled.",
        "pdf_urls": "Where each document can be read, in the order of `documents`.",
        "roll_in_report": "The school roll as the report states it, which is the "
                          "roll at the time of the visit rather than at the census.",
        "attendance_pct_in_report": "Attendance as a percentage, where the report "
                                    "states it.",
        "pef_gbp_in_report": "Pupil Equity Funding for the year in pounds, where the "
                             "report states it.",
        "asn_pct_in_report": "Percentage of pupils recorded as having additional "
                             "support needs, where the report states it.",
        "fsm_pct_in_report": "Percentage registered for free school meals, where the "
                             "report states it.",
        "eal_pct_in_report": "Percentage with English as an additional language, "
                             "where the report states it.",
        "n_grades": "How many indicators this event carries a grade for. `0` for "
                    "visit letters, progress reports and questionnaires, which the "
                    "inspectorate publishes without grades.",
        "grade_conflicts": "Where two documents of one event grade the same "
                           "indicator differently, both grades are recorded here "
                           "and the first is kept in the column. Empty throughout "
                           "the corpus as built.",
    },
    "Schools": {
        "postcode": "The school's postcode, from the government's school contact "
                    "details.",
        "latitude": "Latitude in WGS 84, from the same source.",
        "longitude": "Longitude in WGS 84, from the same source.",
        "website": "The school's website as a register gives it. Some are stale: 34 "
                   "independent schools' addresses could not be read when founding "
                   "years were gathered.",
        "funding_type_hmie": "How the inspectorate's own register classifies the "
                             "school's funding.",
        "centre_type_gov": "How the government's contact details classify it: "
                           "`Local Authority` or `Grant Aided`.",
        "school_type_gov": "`Primary`, `Secondary` or `Special` in the government's "
                           "contact details.",
        "has_preschool_dept": "`yes` where the school has a nursery or preschool "
                              "department, which is what brings a second framework "
                              "into its inspection.",
        "has_primary_dept": "`yes` where the school has primary stages.",
        "has_secondary_dept": "`yes` where the school has secondary stages.",
        "has_special_dept": "`yes` where the school has a special department.",
        "integrated_special_unit": "`yes` where the government's register records an "
                                   "integrated special unit within a mainstream "
                                   "school.",
        "boarding_source": "Which register answered the boarding question, and how.",
        "care_service_name": "The name the boarding service is registered under, "
                             "which is not always the name of the school.",
        "independent_asn_school": "`yes` where the Registrar of Independent Schools "
                                  "records the school as one for additional support "
                                  "needs.",
        "independent_stages": "The ages or stages the Registrar registers the school "
                              "for.",
        "independent_maximum_roll": "The maximum roll the Registrar permits.",
        "independent_proprietor": "The proprietor as the Registrar's public register "
                                  "records it, usually a company or trust.",
        "independent_conditions": "Conditions the Registrar has attached to the "
                                  "registration. Empty in the register as published.",
        "year_founded": "The year the school was founded, where it could be "
                        "established at all.",
        "year_founded_source": "Which source gave the year, with the sentence it was "
                               "read from. The precedence is: the government "
                               "register's record of schools opened since 1972, then "
                               "inspection reports, then the school's own history "
                               "page, then Wikidata.",
        "main_building_year": "The year of the school's current building, where a "
                              "report mentions it. Not the founding of the school, "
                              "and kept apart from it deliberately.",
        "main_building_source": "The report and sentence that gave that year.",
        "pupil_roll": "The roll at the most recent pupil census, from the school "
                      "level summary statistics.",
        "teachers_fte": "Teachers in full-time equivalents. Empty: the published "
                        "summary does not carry it at school level.",
        "pupil_teacher_ratio": "Pupils per teacher, from the summary statistics.",
        "average_class_size": "Average class size, from the summary statistics. `0` "
                              "where the school has no classes to average, as in a "
                              "secondary school.",
        "pupils_with_asn": "Pupils with additional support needs. Empty: the "
                           "published summary does not carry it at school level.",
        "denomination": "The school's denomination, e.g. `Non-denominational`, "
                        "`Roman Catholic`.",
        "medium_of_education": "Whether the school teaches through English, through "
                               "Gàidhlig, or has a Gaelic Medium stream.",
        "urban_rural": "The Scottish Government's six-fold urban-rural "
                       "classification of where the school is.",
        "is_primary_hmie": "`True` where the inspectorate's register lists the "
                           "school as a primary. A school can be more than one of "
                           "these at once.",
        "is_secondary_hmie": "`True` where its register lists the school as a "
                             "secondary.",
        "is_special_hmie": "`True` where its register lists the school as special.",
        "is_nursery_hmie": "`True` where its register lists a nursery.",
        "in_contact_details": "`yes` where the school appears in the government's "
                              "school contact details.",
        "in_level_summary": "`yes` where it appears in the school level summary "
                            "statistics.",
        "in_independent_register": "`yes` where it appears in the Registrar's "
                                   "register of independent schools.",
        "node_id": "The inspectorate's own internal identifier for the school on "
                   "its website.",
        "hmie_detail_url": "The school's page on the inspectorate's site, which "
                           "lists every report it has published about the school.",
    },
    "Grades": {
        "pdf_name": "The document this grade was read from, by filename stem. "
                    "Joins to documents and pdf_urls in the Inspections sheet.",
        "evaluated_setting": "What the grade is about: `primary stages`, `nursery "
                             "class`, or `whole school` where the report grades the "
                             "school as one. Grades for different settings are "
                             "never averaged together in this dataset and should "
                             "not be.",
        "qi_framework": "Which framework the report cited for this grade. The "
                        "column it lands in in the Inspections sheet does not "
                        "depend on this: HGIOELC and HGIOS4 word the nursery "
                        "class's 1.3, 2.3 and 3.1 identically and are one series.",
        "qi_name_in_report": "The indicator's name exactly as printed in that "
                             "report, before normalising.",
        "evaluation": "The grade as a word: `excellent`, `very good`, `good`, "
                      "`satisfactory`, `weak`, `unsatisfactory`. Blank where the "
                      "report reports on an indicator without grading it.",
        "evaluation_level": "The same grade as a number, 6 for excellent down to 1 "
                            "for unsatisfactory, for arithmetic.",
        "evaluation_raw": "What was printed in the report, including the "
                          "not-a-grade entries such as `n/a` that make "
                          "`evaluation` blank.",
        "source": "Where in the document the grade was found: a `grade table` or a "
                  "`summarised findings heading`.",
    },
    "Tuition fees": {
        "session": "The school session, written `2024-2025` for the August-to-July "
                   "year.",
        "inspection_dates": "Every date this school has attached to the session -- "
                            "visit dates and publication dates, `|`-separated. The "
                            "earliest is what the schedule is chosen to be nearest "
                            "to.",
        "tuition_fee_annual_gbp": "Annual day tuition for the last year of primary "
                                  "the schedule prices, in pounds as published.",
        "tuition_fee_real_gbp": "The same figure in the prices of "
                                "price_base_month, deflated with the ONS Consumer "
                                "Prices Index (series D7BT).",
        "price_base_month": "The month the real figures are expressed in prices of, "
                            "the latest month the index covers.",
        "fee_stage": "The band the figure was taken from, in the schedule's own "
                     "words -- schools name their stages very differently.",
        "fee_primary_min_gbp": "The cheapest primary band on the schedule, for a "
                               "sense of the range within the school.",
        "fee_primary_max_gbp": "The dearest primary band, which is the headline "
                               "figure.",
        "fee_basis": "How the annual figure was arrived at, and who it is charged "
                     "to. A termly figure is multiplied by three; boarding fees are "
                     "never used.",
        "vat_treatment": "Whether the published figure includes VAT or has it "
                         "charged on top. VAT became payable on school fees on 1 "
                         "January 2025, which is a break in this series, not "
                         "inflation.",
        "document_session": "The session the schedule itself names, which must match "
                            "`session` for the figure to be used.",
        "source_url": "The address the schedule was published at.",
        "snapshot_date": "When the Internet Archive captured that address. The "
                         "capture nearest the inspection is the one used, because "
                         "schedules were reissued mid-session when VAT arrived.",
        "quote": "The line the figure was read from, so any number here can be "
                 "checked against the source.",
        "note": "For a priced row, what the schedule stated and how many bands were "
                "read. For an unpriced row, why: no fee page in the archive, pages "
                "that state no figure, schedules for other sessions, or a schedule "
                "published as an image.",
    },
    "Scale": {
        "scale": "Which scale this row belongs to. There are four in the corpus, "
                 "and their top level is `excellent` in each, but the middle levels "
                 "are worded differently.",
        "level": "The level as a number, 6 highest.",
        "label": "The level's name, normalised.",
        "label_as_printed": "The level's name as the framework prints it.",
        "summary": "The framework's own short gloss, where it gives one, e.g. "
                   "`outstanding or sector leading`.",
        "definition": "The framework's full definition of the level, quoted. This "
                      "is the authoritative answer to what a grade means.",
        "source": "The framework document and appendix the wording is from.",
    },
    "Frameworks": {
        "title": "The document's full title.",
        "publisher": "Who publishes it: Education Scotland or the Care "
                     "Inspectorate.",
        "published": "When that edition was published.",
        "file": "The copy of the document under data/raw the transcriptions were "
                "made from.",
        "scale": "Which scale in the Scale sheet its grades are on.",
        "cited_in_reports_as": "How reports refer to it, which is how each grade was "
                               "attributed to a framework.",
        "applies_to": "Which stages or settings it covers.",
    },
    "Quality indicators": {
        "framework_title": "The framework's full title.",
        "grouping": "The framework's own grouping of its indicators, e.g. "
                    "`Leadership and management`.",
        "graded_in_dataset": "How many grades in this corpus are for this "
                             "indicator.",
        "reported_not_graded_in_dataset": "How many times reports discuss it "
                                          "without giving it a grade.",
        "printed_in_reports_as": "The wording reports use for it, where that differs "
                                 "from the framework's.",
    },
    "Methodology timeline": {
        "date": "When the change took effect, or when the document was published.",
        "date_precision": "`day`, `month` or `year`, according to what the source "
                          "establishes.",
        "change": "The change, in a line.",
        "detail": "What it changed, and what it means for comparing grades across "
                  "it.",
        "affects": "Which inspections or settings it bears on.",
        "source": "The document or page this entry rests on.",
        "certainty": "How firmly the date is established: a `document` that states "
                     "it, or an inference from the corpus, said as such.",
    },
    "Framework usage": {
        "publication_year": "The year the reports were published.",
        "qi_framework": "The framework their grades cite, or `(none identified)`.",
        "evaluated_setting": "Which setting those grades are for.",
        "report_genre": "What kind of document they are.",
        "reports": "How many documents that combination covers.",
        "rows": "How many rows of the Grades sheet come from them.",
        "graded_rows": "How many of those rows carry an actual grade.",
    },
}

GRADE_PREFIXES = ("nursery_class__", "primary_stages__", "whole_school__")


def indicator_columns():
    """Every grade column, with the indicator and settings it carries.

    Recomputed from the Grades sheet the same way 05_build_dataset.py names the
    columns, so a column and its description cannot come apart.
    """
    known = {}
    for row in B.read_csv(PROCESSED / "inspection_evaluations.csv"):
        name = "__".join(x for x in (B.slug(row["evaluated_setting"]),
                                     row["qi_number"].replace(".", "_"),
                                     B.slug(row["qi_name"])) if x)
        entry = known.setdefault(name, {"setting": row["evaluated_setting"],
                                        "number": row["qi_number"],
                                        "qi_name": row["qi_name_in_report"],
                                        "frameworks": set()})
        entry["frameworks"].add(row["qi_framework"])
    return known


def describe_grade(column, indicators):
    """What a grade column holds, from the indicator it is for."""
    entry = indicators.get(column)
    if not entry:
        return "Inspectors' grade on the six-point scale; see the Scale sheet."
    number = f"{entry['number']} " if entry["number"] else ""
    frameworks = ", ".join(sorted(f for f in entry["frameworks"] if f))
    under = frameworks or "the framework the report cites"
    return (f"Inspectors' grade for {number}{entry['qi_name']} as it applies to the "
            f"{entry['setting']}, under {under}. A word from the six-point scale; "
            f"see the Scale sheet.")


NUMERIC = re.compile(r"^-?\d+(\.\d+)?$")

# Columns whose contents are digits without being quantities. A range is the wrong
# thing to say about an identifier, and a year is not written 2,025.
IDENTIFIERS = {"seed_code", "node_id", "level"}
YEARS = {"year_founded", "main_building_year", "publication_year"}


def profile(rows, column):
    """How full a column is and what is in it, said in a few words."""
    values = [row[column].strip() for row in rows if row.get(column, "").strip()]
    if not values:
        return "0", ""
    share = f"{len(values):,} of {len(rows):,}"
    numbers = [float(v) for v in values if NUMERIC.match(v)]
    if (len(numbers) == len(values) and len(set(numbers)) > 3
            and column not in IDENTIFIERS):
        low, high = min(numbers), max(numbers)
        if column in YEARS:
            return share, f"{low:.0f} to {high:.0f}"
        shape = (f"{low:,.0f} to {high:,.0f}" if low == int(low) and high == int(high)
                 else f"{low:,.1f} to {high:,.1f}")
        return share, shape
    seen = list(dict.fromkeys(values))
    if len(seen) <= 6:
        return share, ", ".join(f"`{v}`" for v in seen)
    return share, f"{len(seen):,} distinct, e.g. `{values[0][:44]}`"


def cell(text):
    """A string safe to put in a markdown table cell."""
    return text.replace("|", "\\|").replace("\n", " ")


def main():
    indicators = indicator_columns()
    lines = [
        "# Column dictionary",
        "",
        "Every column of every sheet, what it holds, and how much of it is filled.",
        "Generated by `scripts/10_columns.py` from the sheets themselves, so the fill",
        "counts are the real ones rather than a promise. The sheets are the same in",
        "`data/out/scottish-primary-school-inspections.xlsx` and as CSV under",
        "`data/processed/` (fees under `data/interim/`).",
        "",
        "Blank means not established, never zero and never no. Where a column could",
        "not be filled the reason is in the README's *What is thin, and why*.",
        "",
    ]
    for title, path, blurb in SHEETS:
        rows = B.read_csv(path)
        header = list(rows[0]) if rows else []
        lines += [f"## {title}", "",
                  f"`{path.relative_to(ROOT)}` — {len(rows):,} rows, "
                  f"{len(header)} columns.", "", blurb, "",
                  "| Column | What it is | Filled | Values |",
                  "| --- | --- | --- | --- |"]
        for column in header:
            if column.startswith(GRADE_PREFIXES):
                text = describe_grade(column, indicators)
            else:
                text = (DESCRIPTIONS.get(title, {}).get(column)
                        or SHARED.get(column)
                        or "")
                if not text:
                    raise SystemExit(f"no description for {title}.{column}")
            filled, shape = profile(rows, column)
            lines.append(f"| `{column}` | {cell(text)} | {filled} | {cell(shape)} |")
        lines.append("")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8")
    described = sum(1 for line in lines if line.startswith("| `"))
    print(f"{described} columns across {len(SHEETS)} sheets -> {OUT}")


if __name__ == "__main__":
    main()

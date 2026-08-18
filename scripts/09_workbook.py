"""Put the dataset and the sheets that explain it into one workbook.

The three data sheets, the fee schedules and the five reference sheets are all
CSV files built by the scripts before this one; this script only assembles them,
so nothing here decides anything about the data. What it adds is the sheet a
reader meets first: what the dataset is, where every column came from, how much of
each column is filled, and what is missing. Those counts are computed from the
sheets as they are being written rather than typed in, so the workbook cannot
claim a coverage it does not have.

Inputs
  data/processed/*.csv           the data and reference sheets
  data/interim/school_fees.csv   the fee schedules, from 07_fees.py

Output
  data/out/scottish-primary-school-inspections.xlsx
"""
import argparse
import csv
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).parents[1]
OUT = ROOT / "data/out"
PROCESSED = ROOT / "data/processed"
INTERIM = ROOT / "data/interim"

# The sheets, in the order a reader wants them: what was found, then who it was
# found about, then every grade one row at a time, then the fees, then the
# reference sheets that say what a grade means and how the meaning has changed.
SHEETS = [
    (PROCESSED / "inspections.csv", "Inspections",
     "One row per inspection visit, with the grades as columns."),
    (PROCESSED / "schools.csv", "Schools",
     "One row per school on the register, inspected in this corpus or not."),
    (PROCESSED / "inspection_evaluations.csv", "Grades",
     "One row per grade, including the indicators too rare to earn a column."),
    (INTERIM / "school_fees.csv", "Tuition fees",
     "One row per fee-charging school and session, as the school published it."),
    (PROCESSED / "reference_scale.csv", "Scale",
     "What each level of each scale means, in the inspectorate's words."),
    (PROCESSED / "reference_frameworks.csv", "Frameworks",
     "The documents the inspectors grade against."),
    (PROCESSED / "reference_quality_indicators.csv", "Quality indicators",
     "Every indicator each framework defines, and whether it is graded here."),
    (PROCESSED / "reference_methodology_timeline.csv", "Methodology timeline",
     "Changes to how inspections are carried out and reported."),
    (PROCESSED / "reference_framework_usage.csv", "Framework usage",
     "Which framework the corpus cites, by year, so a change can be seen."),
]

# Columns that are digits but are not numbers: an identifier, a postcode or a
# school year. Excel would strip the leading zero from 0855634 and right-align a
# SEED code as though it could be averaged.
TEXT_COLUMNS = re.compile(r"seed_code|postcode|node_id|care_service_number|"
                          r"^session$|^price_base_month$|_precision$")
NUMERIC = re.compile(r"^-?\d+(?:\.\d+)?$")


def read(path):
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    return rows[0], rows[1:]


def value_of(column, text):
    """A cell as a number where it is one, and as text where a number would lie."""
    if not text or TEXT_COLUMNS.search(column) or not NUMERIC.match(text):
        return text
    number = float(text)
    return int(number) if number.is_integer() else number


def write_sheet(book, title, header, rows):
    sheet = book.create_sheet(title)
    sheet.append(header)
    for row in rows:
        sheet.append([value_of(column, cell) for column, cell in zip(header, row)])

    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.freeze_panes = "A2"
    if rows:
        sheet.auto_filter.ref = (f"A1:{get_column_letter(len(header))}"
                                 f"{len(rows) + 1}")

    # Wide enough to read the heading and the first few values, and no wider: some
    # of these columns hold a paragraph of an inspector's prose.
    for number, column in enumerate(header, start=1):
        widest = max([len(column)] + [len(str(row[number - 1]))
                                      for row in rows[:200]
                                      if number <= len(row)])
        sheet.column_dimensions[get_column_letter(number)].width = min(
            max(widest + 2, 10), 42)
    return sheet


def filled(header, rows, column):
    """How many rows have something in a column, and how many rows there are."""
    if column not in header:
        return 0, len(rows)
    at = header.index(column)
    return sum(1 for row in rows if at < len(row) and row[at].strip()), len(rows)


def about(book, written):
    """The sheet that says what this is, with its counts taken from the sheets."""
    inspections = written.get("Inspections", ([], []))
    schools = written.get("Schools", ([], []))
    grades = written.get("Grades", ([], []))
    fees = written.get("Tuition fees", ([], []))
    header, rows = inspections

    def count(column, among=None):
        return filled(header, among if among is not None else rows, column)[0]

    dates = sorted(row[header.index("inspection_date")] for row in rows
                   if header.index("inspection_date") < len(row)
                   and row[header.index("inspection_date")])
    published = sorted(row[header.index("report_published")] for row in rows
                       if row[header.index("report_published")])
    independent = [row for row in rows
                   if row[header.index("sector")] == "independent"]
    public = [row for row in rows if row[header.index("sector")] == "public"]

    lines = [
        ("Primary school inspection results in Scotland", ""),
        ("", ""),
        ("What this is",
         "Every inspection of a Scottish primary school published by His Majesty's "
         "Inspectors of Education (HM Inspectors, part of Education Scotland) and "
         "still on their website, read out of the reports themselves. Nobody "
         "publishes these results as data: the two records on data.gov.uk are "
         "metadata stubs with no data behind them, and the inspectorate publishes "
         "one PDF per school. This workbook is built by reading those PDFs."),
        ("Inspection visits", len(rows)),
        ("Schools inspected", len({row[header.index("seed_code")] for row in rows})),
        ("Visits with at least one grade", sum(
            1 for row in rows if row[header.index("n_grades")] not in ("", "0"))),
        ("Individual grades", len(grades[1])),
        ("Schools on the register", len(schools[1])),
        ("Earliest inspection", dates[0] if dates else ""),
        ("Latest inspection", dates[-1] if dates else ""),
        ("Earliest report published", published[0] if published else ""),
        ("Latest report published", published[-1] if published else ""),
        ("", ""),
        ("The grades",
         "Inspectors grade a school against numbered quality indicators on a "
         "six-point scale, 6 excellent down to 1 unsatisfactory. The Scale sheet "
         "gives the inspectorate's own wording for every level of every scale in "
         "use, the Quality indicators sheet says what each indicator covers, and "
         "the Methodology timeline sheet records the changes to how inspections "
         "are carried out and reported, which is what makes two grades from "
         "different years comparable or not. The Inspections sheet has a column "
         "for each indicator common enough to fill one; the Grades sheet has every "
         "grade, including the rare indicators, one row at a time."),
        ("", ""),
        ("Sector and kind",
         f"{count('sector')} of {len(rows)} visits have a sector: "
         f"{len(public)} to schools funded by a council and "
         f"{len(independent)} to independent schools. The rest are visits to "
         "schools that have since closed and are no longer on the register. "
         "School kind (a general "
         "school or a special school) comes from the government's school contact "
         "details and the Registrar's register of independent schools."),
        ("Boarding",
         f"{count('boarding')} of {len(rows)} visits say whether the school "
         "boards. Residential accommodation for pupils has to be registered with "
         "the Care Inspectorate as a school care accommodation service, so that "
         "register answers the question for nearly every school rather than only "
         "for the ones that advertise it."),
        ("Year founded",
         f"{count('year_founded')} of {len(rows)} visits carry a founding year. "
         "No register records one. What is here comes from the government "
         "register's own record of schools that opened since 1972, from "
         "inspection reports that mention a founding, from independent schools' "
         "history pages and from Wikidata, in that order of precedence. It is the "
         "thinnest column in the workbook and it is thin because the fact is not "
         "published, not because it was not looked for."),
        ("Tuition",
         f"{count('tuition_fee_at_inspection_gbp', independent)} of "
         f"{len(independent)} visits to fee-charging schools have the fee that was "
         "in force at the time. Fees are read from each school's own schedule for "
         "the session of the inspection, recovered from the Internet Archive, "
         "never carried across sessions, and given both as published and adjusted "
         "for inflation with the ONS Consumer Prices Index. The Tuition fees sheet "
         "shows every figure with the line, the address and the archive date it "
         "was read from, and every session it could not price says in its note "
         "why: no fee page in the archive, a page that states no figure, a "
         "schedule for the wrong session, or a schedule published as an image. "
         "Council schools charge no tuition and are left blank."),
        ("", ""),
        ("Sources",
         "Inspection reports and the register of inspected schools: Education "
         "Scotland. School contact details, the school level summary statistics "
         "and the register of independent schools: Scottish Government. Registered "
         "care services, including school care accommodation: Care Inspectorate. "
         "Founding years also from Wikidata and from schools' own sites. Fees from "
         "schools' own published schedules by way of the Internet Archive. "
         "Inflation from the Office for National Statistics."),
        ("Licence",
         "The public-sector sources are Open Government Licence v3.0, which "
         "requires attribution and permits reuse. Wikidata is CC0. The fee "
         "figures are facts taken from schools' own publications rather than "
         "copied text. Inspection prose quoted in the notes columns remains "
         "Education Scotland's under the same licence."),
        ("How to rebuild it",
         "scripts/01_harvest_index.py through 09_workbook.py, in that order, with "
         "06 and 07 before the final run of 05. Every page and PDF fetched is "
         "cached under data/raw and data/interim, so a rebuild reads the copies "
         "and does not depend on a site still being up. See README.md."),
    ]

    sheet = book.create_sheet("About", 0)
    for label, text in lines:
        sheet.append([label, text])
    sheet.column_dimensions["A"].width = 34
    sheet.column_dimensions["B"].width = 110
    for row in sheet.iter_rows():
        row[0].font = Font(bold=True)
        row[0].alignment = Alignment(vertical="top")
        row[1].alignment = Alignment(vertical="top", wrap_text=True)
    sheet["A1"].font = Font(bold=True, size=14)

    contents = sheet.max_row + 2
    sheet.cell(row=contents, column=1, value="Sheets").font = Font(bold=True)
    for number, (path, title, description) in enumerate(SHEETS, start=contents + 1):
        if title not in written:
            continue
        rows_written = len(written[title][1])
        sheet.cell(row=number, column=1, value=title).font = Font(bold=True)
        sheet.cell(row=number, column=2,
                   value=f"{rows_written} rows. {description}").alignment = \
            Alignment(vertical="top", wrap_text=True)
    return sheet


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="scottish-primary-school-inspections.xlsx")
    args = parser.parse_args()

    book = Workbook()
    book.remove(book.active)
    written = {}
    for path, title, _ in SHEETS:
        if not path.exists():
            print(f"  no {path.relative_to(ROOT)} yet, so the {title} sheet is "
                  f"left out")
            continue
        header, rows = read(path)
        write_sheet(book, title, header, rows)
        written[title] = (header, rows)
        print(f"  {title}: {len(rows)} rows x {len(header)} columns")

    about(book, written)
    OUT.mkdir(parents=True, exist_ok=True)
    destination = OUT / args.out
    book.save(destination)
    print(f"{len(written) + 1} sheets -> {destination}")


if __name__ == "__main__":
    main()

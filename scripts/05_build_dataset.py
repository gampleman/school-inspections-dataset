"""Join parsed inspection evaluations to the official school registers.

Inputs
  data/interim/report_meta.csv        one row per PDF (from 04_parse_reports.py)
  data/interim/evaluations.csv        one row per (PDF, setting, quality indicator)
  data/raw/schools.csv                HMIE school register (sector flags, coordinates)
  data/raw/school_reports.csv         PDF -> school, used when a report footer has no SEED
  data/raw/school_contact_details_*.xlsx      gov.scot: departments, denomination
  data/raw/school_level_summary_*.xlsx        gov.scot: roll, staffing, FSM, SIMD
  data/raw/independent_schools_register_*.xlsx  Registrar: boarding, ASN, maximum roll
  data/interim/school_founding.csv     founding years, if 06_enrich_schools.py has run
  data/interim/school_boarding.csv     boarding, from the same script
  data/interim/school_fees.csv         tuition by session, if 07_fees.py has run

Outputs
  data/processed/schools.csv               one row per school
  data/processed/inspections.csv           one row per inspection event, grades in columns
  data/processed/inspection_evaluations.csv one row per grade (tidy)

An inspection event is one visit, and one visit produces up to four documents on
the same publication date: the letter to parents and carers, the summarised
inspection findings, the pre-inspection questionnaire summary, and sometimes a
Gaelic translation. They are grouped by (school, publication date, genre family)
so their grades land on one row. Follow-up and progress visits are separate
events because they are separate visits.

Nothing is imputed. A field the sources do not cover for a school is left empty;
`year_founded` is the thinnest of those, and it and `boarding` are filled from what
06_enrich_schools.py gathers outside the registers.
"""
import argparse
import collections
import csv
import difflib
import glob
import importlib.util
import re
from pathlib import Path

import openpyxl

ROOT = Path(__file__).parents[1]
INTERIM = ROOT / "data/interim"
RAW = ROOT / "data/raw"
OUT = ROOT / "data/processed"

# A follow-up visit and a progress visit are inspections in their own right; the
# letter, findings and questionnaire from one visit are not.
EVENT_FAMILY = {"ins": "inspection", "sif": "inspection", "aie": "inspection",
                "ir": "inspection", "fr": "inspection",
                "fi": "follow-up inspection", "fu": "follow-up",
                "pv": "progress visit", "pr": "progress report",
                "vl": "visit letter"}

# The parser owns what a report's file name means, so its reading of the date a
# name ends with is reused here rather than repeated.
parser_spec = importlib.util.spec_from_file_location(
    "report_parser", Path(__file__).parent / "04_parse_reports.py")
P = importlib.util.module_from_spec(parser_spec)
parser_spec.loader.exec_module(P)


def read_csv(path):
    with Path(path).open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def read_sheet(pattern, sheet, header_row):
    """Read one worksheet into dicts, newest file first if several are present."""
    paths = sorted(glob.glob(str(RAW / pattern)), reverse=True)
    if not paths:
        return [], ""
    workbook = openpyxl.load_workbook(paths[0], read_only=True, data_only=True)
    rows = list(workbook[sheet].iter_rows(min_row=header_row, values_only=True))
    workbook.close()
    header = [str(cell).strip() if cell is not None else "" for cell in rows[0]]
    records = [dict(zip(header, row)) for row in rows[1:] if any(c is not None for c in row)]
    return records, Path(paths[0]).name


def cell(value):
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("none", "nan") else text


def seed(value):
    """SEED codes arrive as 7-digit numbers, sometimes floats from Excel."""
    text = cell(value)
    match = re.search(r"\d{7}", text)
    return match.group(0) if match else ""


def yes_no(value):
    text = cell(value).lower()
    if text in ("yes", "true", "y"):
        return "yes"
    if text in ("no", "false", "n"):
        return "no"
    return ""


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def build_schools():
    """One row per school, from the four registers, keyed on SEED code."""
    hmie = read_csv(RAW / "schools.csv")
    contacts, contacts_file = read_sheet("school_contact_details_*.xlsx", "Open Schools", 6)
    summary, summary_file = read_sheet("school_level_summary_*.xlsx",
                                       "2025 School Level Statistics", 2)
    register, register_file = read_sheet("independent_schools_register_*.xlsx",
                                         "Registered independent Schools ", 1)
    print(f"  registers: {contacts_file}, {summary_file}, {register_file}")

    by_contact = {seed(r["Seed Code"]): r for r in contacts if seed(r["Seed Code"])}
    by_summary = {seed(r["SeedCode"]): r for r in summary if seed(r["SeedCode"])}
    by_register = {seed(r["SEED Code"]): r for r in register if seed(r["SEED Code"])}

    schools = {}
    for row in hmie:
        code = seed(row["seed_code"])
        if not code:
            continue
        contact = by_contact.get(code, {})
        stats = by_summary.get(code, {})
        private = by_register.get(code, {})

        # An independent school for additional support needs is a special school
        # too, and the gov.scot sheets do not always cover one: Bachlaw Learning
        # Centre appears only on the Registrar's list.
        special = (yes_no(contact.get("Special Department")) == "yes"
                   or cell(stats.get("School Type")).lower() == "special"
                   or row.get("is_special") == "True"
                   or yes_no(private.get("ASN")) == "yes")
        independent = bool(private) or "independent" in (
            row.get("funding_type", "") + cell(contact.get("Centre Type"))).lower()

        schools[code] = {
            "seed_code": code,
            "school_name": row["name"] or cell(contact.get("School Name")),
            "local_authority": row["local_authority"] or cell(contact.get("LA Name")),
            "postcode": row["postcode"] or cell(contact.get("Post Code")),
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "website": row["website"] or cell(contact.get("Website Address")),
            # public/private
            "sector": "independent" if independent else "public",
            "funding_type_hmie": row["funding_type"],
            "centre_type_gov": cell(contact.get("Centre Type")),
            # general or special
            "school_kind": "special" if special else "general",
            "school_type_gov": cell(stats.get("School Type")),
            "has_preschool_dept": yes_no(contact.get("Pre-school Department")),
            "has_primary_dept": yes_no(contact.get("Primary Department")),
            "has_secondary_dept": yes_no(contact.get("Secondary Department")),
            "has_special_dept": yes_no(contact.get("Special Department")),
            "integrated_special_unit": yes_no(contact.get("Integrated Special Unit")),
            # boarding: stated by the Registrar for independent schools only, and
            # answered for the rest from the Care Inspectorate register of school
            # care accommodation services by 06_enrich_schools.py
            "boarding": yes_no(private.get("Boarding Provision")),
            "boarding_source": register_file if private else "",
            "care_service_number": "",
            "care_service_name": "",
            "independent_asn_school": yes_no(private.get("ASN")),
            "independent_stages": cell(private.get("Primary / Seconday education")),
            "independent_maximum_roll": cell(private.get("Maximum Roll")),
            "independent_proprietor": cell(private.get("Proprietor")),
            "independent_conditions": cell(
                private.get("Conditions imposed by Scottish Ministers")),
            # founding year has no official source; 06_enrich_schools.py gathers
            # what the published ones do say, and add_enrichment fills these in
            "year_founded": "",
            "year_founded_source": "",
            "main_building_year": "",
            "main_building_source": "",
            # context, for interpreting grades
            "pupil_roll": cell(stats.get("Pupil roll")),
            "teachers_fte": cell(stats.get("Teachers (Full Time Equivalent)")),
            "pupil_teacher_ratio": cell(stats.get("Pupil Teacher Ratio")),
            "average_class_size": cell(stats.get("Average class size")),
            "pupils_with_asn": cell(stats.get("Pupils with an Additional Support Need")),
            "denomination": cell(contact.get("Denomination")) or cell(
                stats.get("Denomination of school")),
            "medium_of_education": cell(contact.get("Medium of Education")),
            "urban_rural": cell(stats.get("School's 6-fold urban/rural classification")),
            # provenance
            "is_primary_hmie": row["is_primary"],
            "is_secondary_hmie": row["is_secondary"],
            "is_special_hmie": row["is_special"],
            "is_nursery_hmie": row["is_nursery"],
            "in_contact_details": "yes" if contact else "no",
            "in_level_summary": "yes" if stats else "no",
            "in_independent_register": "yes" if private else "no",
            "node_id": row["node_id"],
            "hmie_detail_url": row["detail_url"],
        }
    return schools, register_file


LISTED_DATE_RE = re.compile(rf"(?P<d>\d{{1,2}})\s+(?P<m>{P.MONTHS})\s+(?P<y>\d{{4}})")
_LISTED_DATES = {}


def listed_publication_dates():
    """The publication date each school's page states beside the download link."""
    if not _LISTED_DATES:
        for row in read_csv(RAW / "school_reports.csv"):
            match = LISTED_DATE_RE.search(row["published"])
            if match:
                _LISTED_DATES.setdefault(row["pdf_name"], "{}-{:02d}-{:02d}".format(
                    match.group("y"), P.MONTH_NUM[match.group("m")],
                    int(match.group("d"))))
    return _LISTED_DATES


def event_date(pdf_name, report_date):
    """The publication date used to group documents from one visit.

    The date printed on the report's cover, then the one its file name ends with,
    then the one the school's page states. The file name comes second because the
    inspectorate's own convention agrees with the page for all but 56 of 4,402
    reports and is right where they differ, but 25 documents have neither a cover
    date nor a date in their name -- their name ends in the school's node id
    instead -- and for those the page is all there is. Without it they group into
    one dateless event per school and the visit loses the only date it has.
    """
    return (report_date or P.date_from_name(pdf_name)
            or listed_publication_dates().get(pdf_name, ""))


def session_of(date):
    """The school session a date falls in, as schools write it: 2022-2023.

    August to July, because that is when a Scottish school year begins and with it
    the fee schedule for the year: an inspection on 16 January 2023 was paying the
    fees set for session 2022-2023. 07_fees.py prices sessions, so this is what
    joins a fee to a visit.
    """
    year, month = int(date[:4]), int(date[5:7] or 8)
    start = year if month >= 8 else year - 1
    return f"{start}-{start + 1}"


def name_key(name):
    """A school name reduced to what two sources can be expected to agree on.

    The registers and the reports differ over punctuation, over "R.C." against
    "RC", and over whether the nursery class is named alongside the school, none
    of which makes them different schools.
    """
    text = re.sub(r"^summarised inspection findings\s*", "", name.lower())
    text = re.sub(r"[’`]", "'", text)
    text = re.sub(r"\b(?:r\.?\s?c\.?|roman catholic)\b", "rc", text)
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(r"\b(?:and\s+)?(?:nursery class|nursery|"
                  r"early learning and childcare|elc)\b", "", text)
    text = re.sub(r"\bthe\b", "", text)
    text = re.sub(r"\bps\b", "primary school", text)
    return " ".join(text.split())


def alike(one, other):
    return difflib.SequenceMatcher(None, name_key(one), name_key(other)).ratio()


def correct_seed_codes(meta, schools):
    """Fix reports whose footer prints another school's SEED code.

    The footer is normally the authority on which school a report is about, but
    royal-mile-ps-sif-190825 prints 5530229, which the register says is Star of
    the Sea R.C. Primary School, three miles away. The correction is only made
    where the register proves it: the name printed in the report matches exactly
    one register school once both are reduced to a comparable form, that school
    sits in the same local authority as the one the footer names, and the printed
    name is nothing like the footer school's name. Those conditions leave alone
    the two Millbank Primary Schools in different councils, and the nursery class
    whose footer names the primary school it belongs to.

    The visit's other documents are moved with it: they carry the same wrong code
    and the name one prints may be misspelt ("Roayl Mile Priamry School Nursery
    Class"), so they are matched against the name of the document that proved the
    correction rather than against the register.
    """
    by_name = collections.defaultdict(list)
    for code, school in schools.items():
        by_name[name_key(school["school_name"])].append(code)

    proved = {}
    for name, row in meta.items():
        printed, code = row["school_name_in_report"], row["seed_code"]
        if not printed or code not in schools:
            continue
        if alike(printed, schools[code]["school_name"]) >= 0.72:
            continue
        candidates = [c for c in by_name.get(name_key(printed), []) if c != code]
        if (len(candidates) == 1
                and schools[candidates[0]]["local_authority"]
                == schools[code]["local_authority"]):
            proved[name] = (candidates[0], printed)

    corrections = 0
    for name, (correct_code, proof) in sorted(proved.items()):
        group = [(other, row) for other, row in meta.items()
                 if row["seed_code"] == meta[name]["seed_code"]
                 and event_date(other, row["report_date"])
                 == event_date(name, meta[name]["report_date"])]
        for other, row in group:
            if other == name or alike(row["school_name_in_report"], proof) >= 0.8:
                row["seed_code"] = correct_code
                row["seed_code_source"] = "register (footer names another school)"
                corrections += 1
    if corrections:
        print(f"  {corrections} reports moved to the SEED code the register gives "
              f"the school they name")


def add_enrichment(schools):
    """Copy in what 06_enrich_schools.py gathered, if it has run.

    That script does the arguing over which source to believe and leaves one row
    per school for each question, so this only carries the answers across. A school
    it could not cover keeps an empty founding year rather than a guess, which is
    most of them; boarding it answers for nearly all of them.
    """
    for name, fields, count in [
        ("school_founding.csv", ("year_founded", "year_founded_source",
                                 "main_building_year", "main_building_source"),
         "year_founded"),
        ("school_boarding.csv", ("boarding", "boarding_source",
                                 "care_service_number", "care_service_name"),
         "boarding"),
    ]:
        path = INTERIM / name
        if not path.exists():
            print(f"  no data/interim/{name} yet, so {count} is left as the "
                  f"registers have it (run 06_enrich_schools.py)")
            continue
        filled = 0
        for row in read_csv(path):
            school = schools.get(row["seed_code"])
            if not school:
                continue
            for field in fields:
                school[field] = row[field]
            filled += bool(row[count])
        print(f"  {filled} schools have {count}")


def add_fees(inspections):
    """Give each visit to a fee-charging school the fee in force at the time.

    07_fees.py prices a school by session rather than by visit, because that is how
    a school publishes its fees, so the join is on the session the visit fell in.
    A fee is never taken from a neighbouring session: a visit whose session was not
    priced is left blank.
    """
    path = INTERIM / "school_fees.csv"
    if not path.exists():
        print("  no data/interim/school_fees.csv yet, so tuition is left empty "
              "(run 07_fees.py)")
        return
    fees = {(row["seed_code"], row["session"]): row for row in read_csv(path)
            if row["tuition_fee_annual_gbp"]}

    filled, chargeable = 0, 0
    for row in inspections:
        if row["sector"] != "independent":
            continue
        chargeable += 1
        date = row["inspection_date"] or row["report_published"]
        if not date:
            continue
        fee = fees.get((row["seed_code"], session_of(date)))
        if not fee:
            continue
        row["tuition_fee_at_inspection_gbp"] = fee["tuition_fee_annual_gbp"]
        row["tuition_fee_real_gbp_2026"] = fee["tuition_fee_real_gbp"]
        row["tuition_fee_session"] = fee["session"]
        row["tuition_fee_basis"] = "; ".join(x for x in (
            fee["fee_stage"], fee["fee_basis"], fee["vat_treatment"]) if x)
        row["tuition_fee_source"] = (f"{fee['source_url']} "
                                     f"(archived {fee['snapshot_date']})")
        filled += 1
    print(f"  {filled}/{chargeable} visits to fee-charging schools have the fee "
          f"in force")


def resolve_report_schools(meta, schools):
    """Give every report the SEED code of the school it is about.

    A report footer states its own SEED code; where it does not, fall back to the
    school whose page published it, and where it states another school's code, the
    register corrects it. 06_enrich_schools.py reads the reports too and needs the
    same answer, so this is done here once for both.
    """
    by_node = {row["node_id"]: seed(row["seed_code"]) for row in read_csv(RAW / "schools.csv")}
    published_by = {}
    for row in read_csv(RAW / "school_reports.csv"):
        published_by.setdefault(row["pdf_name"], by_node.get(row["node_id"], ""))

    unresolved = []
    for name, row in meta.items():
        footer = seed(row["seed_code"])
        row["seed_code"] = footer or published_by.get(name, "")
        row["seed_code_source"] = "report footer" if footer else "publishing school"
        if not row["seed_code"]:
            unresolved.append(name)
    if unresolved:
        print(f"  !! {len(unresolved)} reports could not be tied to a SEED code, "
              f"e.g. {unresolved[:3]}")
    correct_seed_codes(meta, schools)


def best_inspection_date(reports):
    """Prefer a day-precise visit date; fall back to month, then to nothing."""
    for precision in ("day", "month"):
        for report in reports:
            if (report["inspection_date"]
                    and report["inspection_date_precision"] == precision):
                return report["inspection_date"], precision
    return "", ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-column-count", type=int, default=10,
                        help="quality indicators rarer than this stay out of the "
                             "wide sheet (they remain in the tidy sheet)")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    schools, register_file = build_schools()
    print(f"  {len(schools)} schools with a SEED code")

    meta = {row["pdf_name"]: row for row in read_csv(INTERIM / "report_meta.csv")}
    evaluations = read_csv(INTERIM / "evaluations.csv")
    manifest = {row["pdf_name"]: row for row in read_csv(RAW / "pdf_manifest.csv")}
    resolve_report_schools(meta, schools)
    add_enrichment(schools)

    # Group documents into inspection events.
    events = collections.defaultdict(list)
    for name, row in meta.items():
        if not row["seed_code"]:
            continue
        family = EVENT_FAMILY.get(row["genre_token"], row["genre_token"] or "other")
        events[(row["seed_code"], event_date(name, row["report_date"]),
                family)].append(row)

    grades_by_pdf = collections.defaultdict(list)
    for row in evaluations:
        grades_by_pdf[row["pdf_name"]].append(row)

    # Which (setting, indicator) pairs are common enough to earn a wide column.
    #
    # An indicator is identified by its number and its name, not by the framework
    # the report cited. HGIOELC and HGIOS4 word the nursery class's 1.3, 2.3 and 3.1
    # identically, and a school's grade for "2.3 learning, teaching and assessment"
    # belongs in one column whichever document the inspectors named; splitting it in
    # two would have halved the series and given the sheet two columns of the same
    # name. Where the frameworks differ they say so -- the Care Inspectorate's 1.3 is
    # "play and learning" -- and that earns a column of its own. Which framework was
    # cited is in the Grades sheet, in frameworks_cited, and in Framework usage.
    pair_counts = collections.Counter(
        (row["evaluated_setting"], row["qi_number"], row["qi_name"])
        for row in evaluations if row["evaluation"])
    columns = [pair for pair, count in sorted(
        pair_counts.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2]))
        if count >= args.min_column_count]
    dropped = sum(count for pair, count in pair_counts.items() if pair not in set(columns))
    print(f"  {len(pair_counts)} distinct (setting, indicator) pairs; "
          f"{len(columns)} become columns, {dropped} grades appear only in the tidy sheet")

    def column_name(pair):
        setting, number, name = pair
        return "__".join(x for x in (slug(setting), number.replace(".", "_"), slug(name)) if x)

    inspections, tidy = [], []
    for (code, date, family), reports in sorted(events.items()):
        school = schools.get(code, {})
        reports.sort(key=lambda r: r["genre_token"])
        visit_date, precision = best_inspection_date(reports)
        event_id = f"{code}_{date}_{slug(family)}"

        row = {
            "event_id": event_id,
            "seed_code": code,
            "school_name": school.get("school_name") or reports[0]["school_name_in_report"],
            "local_authority": school.get("local_authority")
                               or reports[0]["council_in_report"],
            "event_type": family,
            "inspection_date": visit_date,
            "inspection_date_precision": precision,
            "report_published": date,
            "sector": school.get("sector", ""),
            "school_kind": school.get("school_kind", ""),
            "boarding": school.get("boarding", ""),
            "year_founded": school.get("year_founded", ""),
            "tuition_fee_at_inspection_gbp": "",       # filled by add_fees
            "tuition_fee_real_gbp_2026": "",
            "tuition_fee_session": "",
            "tuition_fee_basis": "",
            "tuition_fee_source": "",
            "frameworks_cited": "|".join(sorted({
                f for report in reports for f in report["frameworks_cited"].split("|") if f})),
            "n_documents": len(reports),
            "documents": "|".join(report["pdf_name"] for report in reports),
            "document_genres": "|".join(sorted({report["report_genre"]
                                               for report in reports if report["report_genre"]})),
            "gaelic_version": "yes" if any(r["gaelic_version"] == "True"
                                          for r in reports) else "no",
            "care_service_number": next((r["care_service_number"] for r in reports
                                         if r["care_service_number"]), ""),
            "follow_up_action": next((r["follow_up_action"] for r in reports
                                      if r["follow_up_action"]), ""),
            "follow_up_notes": next((r["follow_up_notes"] for r in reports
                                     if r["follow_up_notes"]), ""),
            "context_notes": next((r["context_notes"] for r in reports
                                   if r["context_notes"]), ""),
            "pdf_urls": "|".join(manifest.get(r["pdf_name"], {}).get("pdf_url", "")
                                 for r in reports),
        }
        for field in ("roll_in_report", "attendance_pct_in_report", "pef_gbp_in_report",
                      "asn_pct_in_report", "fsm_pct_in_report", "eal_pct_in_report"):
            row[field] = next((r[field] for r in reports if r[field]), "")

        # Grades. Where two documents from one visit grade the same indicator
        # (the letter's table and the findings' heading), they agree; keep the
        # first and count any disagreement so it can be inspected.
        seen, clashes = {}, []
        for report in reports:
            for grade in grades_by_pdf.get(report["pdf_name"], []):
                pair = (grade["evaluated_setting"], grade["qi_number"],
                        grade["qi_name"])
                if grade["evaluation"] and pair in seen and seen[pair] != grade["evaluation"]:
                    clashes.append(f"{column_name(pair)}:{seen[pair]}/{grade['evaluation']}")
                if grade["evaluation"] and pair not in seen:
                    seen[pair] = grade["evaluation"]
                tidy.append({
                    "event_id": event_id,
                    "seed_code": code,
                    "school_name": row["school_name"],
                    "local_authority": row["local_authority"],
                    "sector": row["sector"],
                    "school_kind": row["school_kind"],
                    "boarding": row["boarding"],
                    "event_type": family,
                    "inspection_date": visit_date,
                    "inspection_date_precision": precision,
                    "report_published": date,
                    "pdf_name": report["pdf_name"],
                    "evaluated_setting": grade["evaluated_setting"],
                    "qi_framework": grade["qi_framework"],
                    "qi_number": grade["qi_number"],
                    "qi_name": grade["qi_name"],
                    "qi_name_in_report": grade["qi_name_in_report"],
                    "evaluation": grade["evaluation"],
                    "evaluation_level": grade["evaluation_level"],
                    "evaluation_raw": grade["evaluation_raw"],
                    "source": grade["source"],
                })
        for pair in columns:
            row[column_name(pair)] = seen.get(pair, "")
        row["n_grades"] = len(seen)
        row["grade_conflicts"] = "|".join(sorted(set(clashes)))
        inspections.append(row)

    add_fees(inspections)

    fixed = [k for k in inspections[0] if k not in {column_name(p) for p in columns}]
    order = fixed[:-2] + [column_name(p) for p in columns] + fixed[-2:]
    for path, rows, fieldnames in [
        (OUT / "schools.csv", list(schools.values()), list(next(iter(schools.values())))),
        (OUT / "inspections.csv", inspections, order),
        (OUT / "inspection_evaluations.csv", tidy, list(tidy[0])),
    ]:
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        print(f"wrote {len(rows)} rows x {len(fieldnames)} cols -> {path}")

    graded = sum(1 for row in inspections if row["n_grades"])
    print(f"  {graded}/{len(inspections)} events carry at least one grade; "
          f"{sum(1 for r in inspections if r['grade_conflicts'])} have a conflict")


if __name__ == "__main__":
    main()

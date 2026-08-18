"""Bring the dataset up to date with whatever the inspectorate has published since.

    python scripts/11_update.py --dry-run   # what has changed, in eight requests
    python scripts/11_update.py             # do it, and write a CHANGELOG entry

The census in data/raw/report_files.csv is every report file the inspectorate
currently publishes for the sector, and 01_harvest_index.py fetches it in eight
requests. Comparing it against data/raw/pdf_manifest.csv answers both questions an
update has to ask -- what is new, and what has been taken down -- before anything
is crawled. If the answer to both is nothing, the school register is left alone.

When there is something new the register is re-harvested in full. A report is only
in this dataset once a school's own detail page lists it, because that page is what
ties a report to a school: the search index carries no link back to the school, and
its guess at the filename is wrong for about 180 of them. Re-harvesting all ~3,900
detail pages takes about six minutes, which is cheap enough not to be worth
guessing to avoid.

Everything after that is skipped when it has nothing to do: the parser runs when a
PDF has arrived, the fee reader when a fee-charging school has been inspected, the
enricher offline unless a school has appeared that it has never seen.

Two things are recorded rather than acted on, because acting would mean discarding
published information:

  data/raw/withdrawn_reports.csv  reports in the corpus the inspectorate no longer
                                  publishes. They stay in the dataset, so the
                                  corpus means "published at some point since the
                                  first harvest", and this file says which are no
                                  longer up.
  data/raw/unlisted_reports.csv   reports the inspectorate publishes that no
                                  school's page lists, mostly because the school
                                  has left the register. They cannot be tied to a
                                  school, so they are outside the dataset, and this
                                  file is the record of what is being left out.

The registers placed by hand -- school contact details, the school level summary,
the register of independent schools -- are fetched by nothing, so their age is
checked and reported rather than left to rot quietly.
"""

import argparse
import csv
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
RAW = ROOT / "data" / "raw"
INTERIM = ROOT / "data" / "interim"
PROCESSED = ROOT / "data" / "processed"
CHANGELOG = ROOT / "CHANGELOG.md"
WITHDRAWN = RAW / "withdrawn_reports.csv"
UNLISTED = RAW / "unlisted_reports.csv"

# How old each source may be before it is worth saying something, in months, with
# what to do about it. The two the scripts fetch themselves are refreshed by
# deleting the file; the rest are published documents that have to be replaced by
# hand, and the scripts read the newest file matching the pattern.
SOURCES = [
    ("school_contact_details_*.xlsx", 18,
     "Scottish Government, published annually; drop a newer file in data/raw/"),
    ("school_level_summary_*.xlsx", 18,
     "Scottish Government school level summary statistics, published annually"),
    ("pupil_census_supp_*.xlsx", 18,
     "Scottish Government pupil census supplementary tables, published annually"),
    ("independent_schools_register_*.xlsx", 12,
     "the Registrar of Independent Schools republishes this through the year"),
    ("care_inspectorate_datastore_*.csv", 6,
     "delete the file and 06_enrich_schools.py fetches a fresh datastore"),
    ("ons_cpi_d7bt.json", 3,
     "delete the file and 07_fees.py fetches the current index"),
]


def read(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write(path, rows, fieldnames):
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def run(script, *args):
    """Run one of the numbered scripts, letting its own output through."""
    print(f"\n=== {script} {' '.join(args)}".rstrip(), flush=True)
    subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                   check=True, cwd=ROOT)


def counts():
    """The numbers a changelog entry is made of, read from the sheets."""
    events = read(PROCESSED / "inspections.csv")
    published = sorted(row["report_published"] for row in events
                       if row["report_published"])
    fees = read(INTERIM / "school_fees.csv")
    return {
        "events": len(events),
        "graded_events": sum(1 for row in events
                             if row["n_grades"] not in ("", "0")),
        "grades": len(read(PROCESSED / "inspection_evaluations.csv")),
        "schools": len(read(PROCESSED / "schools.csv")),
        "schools_inspected": len({row["seed_code"] for row in events}),
        "priced_sessions": sum(1 for row in fees if row["tuition_fee_annual_gbp"]),
        "latest_published": published[-1] if published else "",
    }


def months_since(path):
    """How many months ago the file is from, by the date in its name or its mtime."""
    match = re.search(r"(20\d\d)-(\d\d)", path.name) or re.search(r"(20\d\d)", path.name)
    today = date.today()
    if match:
        year = int(match.group(1))
        month = int(match.group(2)) if match.lastindex and match.lastindex > 1 else 12
    else:
        stamp = date.fromtimestamp(path.stat().st_mtime)
        year, month = stamp.year, stamp.month
    return (today.year - year) * 12 + today.month - month


def stale_sources():
    """Sources old enough to be worth mentioning, with what to do about them."""
    ageing = []
    for pattern, limit, advice in SOURCES:
        newest = max(RAW.glob(pattern), key=lambda path: path.name, default=None)
        if newest is None:
            ageing.append((pattern, None, advice))
        elif months_since(newest) > limit:
            ageing.append((newest.name, months_since(newest), advice))
    return ageing


def independent_schools_among(names):
    """Do any of these reports belong to a fee-charging school?

    Read from the school's own record rather than the report's, because the
    report's funding label is only joined for the reports whose document name
    matches their filename.
    """
    node_of = {row["pdf_name"].lower(): row["node_id"]
               for row in read(RAW / "school_reports.csv")}
    funding = {row["node_id"]: row["funding_type"]
               for row in read(RAW / "schools.csv")}
    nodes = {node_of.get(name.lower()) for name in names}
    return sorted(node for node in nodes
                  if node and "independent" in funding.get(node, "").lower())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="say what has changed and stop. Refreshes the two "
                             "index files in data/raw/ and touches nothing else")
    parser.add_argument("--skip-index", action="store_true",
                        help="trust the census already in data/raw/report_files.csv")
    parser.add_argument("--force-harvest", action="store_true",
                        help="re-harvest the school register even if no report has "
                             "changed, to pick up moves, closures and renames")
    parser.add_argument("--force-parse", action="store_true",
                        help="re-parse the PDFs even if none arrived")
    parser.add_argument("--offline-fees", action="store_true",
                        help="price new sessions from the fee cache only, without "
                             "asking the Internet Archive for schedules")
    args = parser.parse_args()

    before = counts()
    manifest = {row["pdf_name"].lower(): row for row in read(RAW / "pdf_manifest.csv")}
    schools_before = len(read(RAW / "schools.csv"))

    if not args.skip_index:
        run("01_harvest_index.py")
    census = {row["pdf_name"].lower(): row for row in read(RAW / "report_files.csv")}
    if not census:
        sys.exit("no census in data/raw/report_files.csv; "
                 "run scripts/01_harvest_index.py first")

    # Reports already known to belong to no school stay known: without this every
    # run would rediscover them, re-harvest the register and report them as new.
    unlisted = {row["pdf_name"].lower(): row for row in read(UNLISTED)}
    fresh = [census[name] for name in sorted(census)
             if name not in manifest and name not in unlisted]
    gone = [manifest[name] for name in sorted(manifest) if name not in census]

    print(f"\nthe inspectorate publishes {len(census)} primary reports; "
          f"{len(manifest)} are in the corpus"
          + (f", {len(unlisted)} belong to no school on the register"
             if unlisted else ""))
    if fresh:
        fresh.sort(key=lambda row: (row["published_on"], row["pdf_name"]))
        print(f"  {len(fresh)} new, published {fresh[0]['published']} to "
              f"{fresh[-1]['published']}:")
        for row in fresh[:12]:
            print(f"     {row['published']}  {row['title']}")
        if len(fresh) > 12:
            print(f"     ... and {len(fresh) - 12} more")
    else:
        print("  nothing new")
    if gone:
        print(f"  {len(gone)} in the corpus are no longer published:")
        for row in gone[:12]:
            print(f"     {row['published']}  {row['title']}")

    for name, age, advice in stale_sources():
        print(f"  ! {name} is "
              + (f"{age} months old" if age is not None else "missing")
              + f": {advice}")

    if args.dry_run:
        print("\n--dry-run: stopping here. Nothing crawled, nothing rebuilt")
        return

    if gone:
        write(WITHDRAWN, [dict(row, noticed=date.today().isoformat()) for row in gone],
              ["pdf_name", "published", "title", "pdf_url", "noticed"])
        print(f"\nwrote {len(gone)} rows -> {WITHDRAWN.relative_to(ROOT)}")

    if fresh or gone or args.force_harvest:
        run("02_harvest_schools.py")
        run("03_download_reports.py")
    else:
        print("\nno report has changed, so the school register is left alone; "
              "the sheets are rebuilt from what is already here")

    after_manifest = {row["pdf_name"].lower() for row in read(RAW / "pdf_manifest.csv")}
    arrived = sorted(after_manifest - set(manifest))
    print(f"\n{len(arrived)} PDFs arrived")

    # Anything the inspectorate publishes that no school's page lists cannot be
    # tied to a school, so it stays outside the dataset. Recorded, not dropped.
    orphans = [row for row in fresh if row["pdf_name"].lower() not in after_manifest]
    if orphans:
        keep = list(unlisted.values()) + [dict(row, noticed=date.today().isoformat())
                                          for row in orphans]
        write(UNLISTED, sorted(keep, key=lambda row: row["pdf_name"].lower()),
              ["pdf_name", "published", "title", "pdf_url", "noticed"])
        print(f"  {len(orphans)} of them are listed by no school and stay out of the "
              f"dataset -> {UNLISTED.relative_to(ROOT)}")
        for row in orphans[:6]:
            print(f"     {row['title']}")

    if arrived or args.force_parse:
        run("04_parse_reports.py")
    else:
        print("nothing to parse")

    # 06 reads founding years out of the new reports either way; it only needs the
    # network for a school it has never seen before.
    grew = len(read(RAW / "schools.csv")) > schools_before
    run("06_enrich_schools.py", *([] if grew else ["--offline"]))

    fee_charging = independent_schools_among(arrived)
    if fee_charging:
        print(f"\n{len(fee_charging)} fee-charging schools were inspected")
        run("07_fees.py", *(["--offline"] if args.offline_fees else []))
    else:
        print("\nno fee-charging school was inspected, so the fees are unchanged")

    for script in ("05_build_dataset.py", "08_reference_sheets.py",
                   "09_workbook.py", "10_columns.py"):
        run(script)

    write_changelog(before, counts(), fresh, gone, orphans)


def moved(before, after, key, noun):
    """`1,208 inspection events (up 37)`, or nothing at all if it did not move."""
    change = after[key] - before[key]
    if not change:
        return ""
    return f"{after[key]:,} {noun} ({'up' if change > 0 else 'down'} {abs(change):,})"


def write_changelog(before, after, fresh, gone, orphans):
    """Add an entry saying what this run changed, in counts from the sheets."""
    # Sorted on the ISO date, not on the label, or "18 August 2026" would come
    # before "24 January 2023".
    dated = sorted((row["published_on"], row["published"]) for row in fresh
                   if row["published"])
    labels = [label for _, label in dated]
    lines = [f"## {date.today().isoformat()}", ""]
    if fresh:
        span = (f", published {labels[0]}" if len(set(labels)) == 1 else
                f", published {labels[0]} to {labels[-1]}" if labels else "")
        lines.append(f"{len(fresh)} report{'' if len(fresh) == 1 else 's'} newly "
                     f"published{span}.")
    else:
        lines.append("No reports published since the last update; rebuilt against "
                     "the registers as they stand.")
    changed = [text for text in (
        moved(before, after, "events", "inspection events"),
        moved(before, after, "grades", "grades"),
        moved(before, after, "schools", "schools on the register"),
        moved(before, after, "schools_inspected", "schools inspected"),
        moved(before, after, "priced_sessions", "fee-charging sessions priced"),
    ) if text]
    lines.append("The dataset now holds " + ("; ".join(changed) if changed else
                 f"{after['events']:,} inspection events and {after['grades']:,} "
                 f"grades, unchanged") + ".")
    if after["latest_published"] != before["latest_published"]:
        lines.append(f"The most recent report is now from "
                     f"{after['latest_published']} "
                     f"(was {before['latest_published'] or 'none'}).")
    if gone:
        lines.append(f"{len(gone)} report{'' if len(gone) == 1 else 's'} the "
                     f"inspectorate no longer publishes remain in the corpus; "
                     f"`data/raw/withdrawn_reports.csv` says which.")
    if orphans:
        lines.append(f"{len(orphans)} published report"
                     f"{' is' if len(orphans) == 1 else 's are'} listed by no school "
                     f"on the register and stay outside the dataset; "
                     f"`data/raw/unlisted_reports.csv` says which.")
    entry = "\n".join(lines) + "\n"

    heading = ("# Changelog\n\nWhat each update run changed, written by "
               "`scripts/11_update.py` from the sheets it rebuilt. Newest first.\n")
    old = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else ""
    body = old[len(heading):].lstrip("\n") if old.startswith(heading) else old.lstrip()
    CHANGELOG.write_text(f"{heading}\n{entry}" + (f"\n{body}" if body else ""),
                         encoding="utf-8")
    print(f"\n--- {CHANGELOG.relative_to(ROOT)}\n{entry}")


if __name__ == "__main__":
    main()

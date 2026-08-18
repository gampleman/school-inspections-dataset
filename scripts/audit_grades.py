"""Audit how many printed grades the parser fails to claim.

Two independent checks, both run against the cached text in data/interim/txt:

  in-table   every grade word inside a grade table's body belongs to exactly one
             row, so a body with more grade words than extracted rows has lost
             some. Prints the offending lines.

  vocabulary any row or heading whose label the quality-indicator catalogue does
             not recognise, i.e. a real grade captured but not classified. These
             appear in evaluations.csv with an empty qi_number, so they are not
             lost — but a recurring one is a catalogue gap worth closing.

Usage: python scripts/audit_grades.py [--show N]
"""
import argparse
import collections
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
TXT_DIR = ROOT / "data/interim/txt"

spec = importlib.util.spec_from_file_location("parser", Path(__file__).parent / "04_parse_reports.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

# A grade in a table's grade column: it ends its line, and is either the whole
# line or set off by the column gap. Anchoring this way keeps prose containing
# "good" — including the Care Inspectorate's "How good is our setting?" heading —
# out of the count.
GRADE_IN_BODY_RE = re.compile(
    rf"^[ \t]*(?:.*[ \t]{{2,}})?(?:{'|'.join(P.GRADE_WORDS)})"
    rf"(?:/(?:{'|'.join(P.GRADE_WORDS)}))?[ \t]*$", re.M | re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=25, help="example lines to print")
    args = ap.parse_args()

    files = sorted(TXT_DIR.glob("*.txt"))
    lost_lines, unknown = [], collections.Counter()
    reports_with_loss = 0
    grades_in_tables = rows_from_tables = 0

    for path in files:
        text = P.prepare(path.read_text(encoding="utf-8", errors="replace"))
        for scope, framework, body, _span in P.table_regions(text):
            printed = GRADE_IN_BODY_RE.findall(body)
            rows = P.table_rows(body, framework)
            grades_in_tables += len(printed)
            rows_from_tables += len(rows)
            if len(printed) > len(rows):
                reports_with_loss += 1
                # A row's match covers its grade, wherever the grade sits, so a
                # printed grade is unclaimed if no row's span reaches it.
                claimed = [(row.start, row.end) for row in rows]
                for m in GRADE_IN_BODY_RE.finditer(body):
                    if not any(start <= m.start() <= end for start, end in claimed):
                        lost_lines.append((path.stem, framework, m.group(0).strip()[:100]))
            for row in rows:
                if not P.known_label(row.name):
                    unknown[(framework, row.name.lower())] += 1

    print(f"{len(files)} reports; {grades_in_tables} grade words inside tables, "
          f"{rows_from_tables} rows extracted")
    print(f"tables where a grade word is not on any extracted row: {reports_with_loss}")
    for stem, framework, line in lost_lines[:args.show]:
        print(f"  {stem:44} {framework:12} {line}")
    if len(lost_lines) > args.show:
        print(f"  ... {len(lost_lines) - args.show} more")

    print(f"\nunrecognised row labels: {len(unknown)} distinct, "
          f"{sum(unknown.values())} occurrences")
    for (framework, name), count in unknown.most_common(args.show):
        print(f"  {count:5}  {framework:12} {name[:80]}")


if __name__ == "__main__":
    main()

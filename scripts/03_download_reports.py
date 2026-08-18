"""Download report PDFs listed in data/raw/school_reports.csv.

Files land in data/raw/pdf/<pdf_name>.pdf and are recorded in a manifest with a
sha256 so re-runs are incremental and the corpus is reproducible.
"""
import argparse
import csv
import hashlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).parents[1]
REPORTS_CSV = ROOT / "data/raw/school_reports.csv"
SCHOOLS_CSV = ROOT / "data/raw/schools.csv"
PDF_DIR = ROOT / "data/raw/pdf"
MANIFEST = ROOT / "data/raw/pdf_manifest.csv"


def load_manifest():
    if not MANIFEST.exists():
        return {}
    with MANIFEST.open(encoding="utf-8") as fh:
        return {row["pdf_name"]: row for row in csv.DictReader(fh)}


def download(url, dest):
    # Gaelic-medium reports have accented characters in the path, which urllib
    # will not encode for us.
    parts = urlsplit(url)
    url = urlunsplit(parts._replace(path=quote(parts.path)))
    request = Request(url, headers={"User-Agent": "school-statistics-research/0.1"})
    with urlopen(request, timeout=120) as response:
        data = response.read()
    dest.write_bytes(data)
    return hashlib.sha256(data).hexdigest(), len(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sector", default="primary",
                        choices=["primary", "special", "all"],
                        help="restrict to schools flagged with this sector")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    with SCHOOLS_CSV.open(encoding="utf-8") as fh:
        schools = {row["node_id"]: row for row in csv.DictReader(fh)}
    flag = {"primary": "is_primary", "special": "is_special"}.get(args.sector)
    wanted = {node for node, row in schools.items()
              if flag is None or row.get(flag) == "True"}

    with REPORTS_CSV.open(encoding="utf-8") as fh:
        reports = [row for row in csv.DictReader(fh)
                   if row["node_id"] in wanted and row["file_type"].upper() == "PDF"]
    # The same PDF can be listed under several schools (shared campuses).
    unique = {}
    for row in reports:
        unique.setdefault(row["pdf_name"], row)
    todo = list(unique.values())
    if args.limit:
        todo = todo[:args.limit]

    manifest = load_manifest()
    PDF_DIR.mkdir(parents=True, exist_ok=True)

    def job(row):
        name = row["pdf_name"]
        dest = PDF_DIR / f"{name}.pdf"
        if name in manifest and dest.exists():
            return None
        try:
            sha, size = download(row["pdf_url"], dest)
        except Exception as exc:
            print(f"  !! {name}: {exc}", file=sys.stderr)
            return None
        time.sleep(0.1)
        return {"pdf_name": name, "pdf_url": row["pdf_url"], "sha256": sha,
                "bytes": size, "published": row["published"], "title": row["title"]}

    fetched = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, result in enumerate(pool.map(job, todo), 1):
            if result:
                manifest[result["pdf_name"]] = result
                fetched += 1
            if i % 200 == 0:
                print(f"  {i}/{len(todo)} ({fetched} new)", file=sys.stderr)

    with MANIFEST.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["pdf_name", "pdf_url", "sha256", "bytes", "published", "title"])
        writer.writeheader()
        writer.writerows(manifest[k] for k in sorted(manifest))
    print(f"{fetched} newly downloaded; manifest holds {len(manifest)} PDFs")


if __name__ == "__main__":
    main()

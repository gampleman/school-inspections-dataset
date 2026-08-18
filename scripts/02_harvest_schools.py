"""Harvest the HMIE school register and each school's report list.

The 'schoolsOrganisations' view of the search index returns one document per
establishment, whose `url` slug carries the SEED code. The detail page
(/find-an-inspection-report/details/?id=<nodeId>) carries address, SEED number,
website, coordinates and every published report for that school.

Outputs:
  data/raw/schools.csv         one row per school
  data/raw/school_reports.csv  one row per (school, report PDF)
"""
import argparse
import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parent))
from hmie_api import BASE, HmieSearch

ROOT = Path(__file__).parents[1]
SCHOOLS_CSV = ROOT / "data/raw/schools.csv"
REPORTS_CSV = ROOT / "data/raw/school_reports.csv"
DETAIL_URL = BASE + "/find-an-inspection-report/details/?id={}"

CONTACT_RE = re.compile(r"<dt>(?P<key>[^<]+)</dt>\s*<dd[^>]*>(?P<val>.*?)</dd>", re.S)
LATLNG_RE = re.compile(r"var location = \{ lat: (-?[\d.]+), lng: (-?[\d.]+) \}")
WEBSITE_RE = re.compile(r'<dd[^>]*><a href="([^"]+)">School website</a></dd>')
DOWNLOAD_RE = re.compile(
    r'<div class="ds_file-download">.*?href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>'
    r'.*?ds_metadata__value">(?P<date>[^<]*?)<.*?ds_metadata__value">(?P<ftype>[^<]*?)<'
    r'.*?ds_metadata__value">(?P<size>[^<]*?)</dd>', re.S)
HEADING_RE = re.compile(r"<h2>([^<]+)</h2>")


def text(raw):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def fetch(url, attempts=4):
    for attempt in range(attempts):
        try:
            request = Request(url, headers={"User-Agent": "school-statistics-research/0.1"})
            with urlopen(request, timeout=60) as response:
                return response.read().decode("utf-8", errors="replace")
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(2 * (attempt + 1))


def harvest_index():
    """One document per school entity, from the search index."""
    client = HmieSearch()
    docs, page = {}, 1
    while True:
        payload = json.loads(client.search(page=page, page_size=1000,
                                          view="schoolsOrganisations"))
        for hit in payload["results"]:
            docs[hit["document"]["id"]] = hit["document"]
        print(f"  index page {page}: {len(docs)}/{payload['totalCount']}", file=sys.stderr)
        if len(docs) >= payload["totalCount"] or not payload["results"]:
            break
        page += 1
    return list(docs.values())


def parse_detail(node_id, html):
    """Pull contact/reference fields and the report list off a school detail page."""
    fields = {text(m.group("key")).rstrip(":"): text(m.group("val"))
              for m in CONTACT_RE.finditer(html)}
    latlng = LATLNG_RE.search(html)
    website = WEBSITE_RE.search(html)
    school = {
        "node_id": node_id,
        "detail_url": DETAIL_URL.format(node_id),
        "address": fields.get("Address", ""),
        "postcode": "",
        "telephone": fields.get("Telephone", ""),
        "email": fields.get("Email", ""),
        "type": fields.get("Type", ""),
        "local_authority": fields.get("Local authority", ""),
        "seed_code": fields.get("SEED Number", ""),
        "website": website.group(1) if website else "",
        "latitude": latlng.group(1) if latlng else "",
        "longitude": latlng.group(2) if latlng else "",
    }
    postcode = re.search(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", school["address"])
    if postcode:
        school["postcode"] = postcode.group(1)

    # Downloads are grouped under <h2> headings ("Inspection reports", etc.).
    sections = [(m.start(), text(m.group(1))) for m in HEADING_RE.finditer(html)]
    reports = []
    for match in DOWNLOAD_RE.finditer(html):
        heading = ""
        for start, name in sections:
            if start < match.start():
                heading = name
        # Gaelic filenames arrive HTML-escaped (shl&#xE8;ite); the server wants
        # the decoded characters.
        href = unescape(match.group("url"))
        reports.append({
            "node_id": node_id,
            "section": heading,
            "pdf_url": BASE + href,
            "pdf_name": Path(href).stem,
            "title": text(match.group("title")),
            "published": text(match.group("date")).rstrip(","),
            "file_type": text(match.group("ftype")).rstrip(","),
            "file_size": text(match.group("size")),
        })
    return school, reports


def load_rows(path):
    """What a previous harvest wrote, or nothing if there was none."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0, help="stop after N schools (testing)")
    parser.add_argument("--only-nodes", metavar="LIST",
                        help="visit only these node ids -- comma-separated, or "
                             "@path to a file with one per line -- and keep what "
                             "the last harvest recorded for every other school. "
                             "The index itself is always read in full, because it "
                             "is a handful of requests and it is what says which "
                             "schools still exist")
    args = parser.parse_args()

    print("harvesting school index...", file=sys.stderr)
    docs = harvest_index()
    listed = {int(doc["id"]) for doc in docs}
    if args.limit:
        docs = docs[:args.limit]

    only = set()
    if args.only_nodes:
        raw = (Path(args.only_nodes[1:]).read_text(encoding="utf-8")
               if args.only_nodes.startswith("@") else args.only_nodes)
        only = {int(piece) for piece in re.split(r"[,\s]+", raw.strip()) if piece}
        docs = [doc for doc in docs if int(doc["id"]) in only]
    print(f"{len(docs)} school entities" + (f" of {len(listed)} listed"
                                            if only else ""), file=sys.stderr)

    by_node = {int(d["id"]): d for d in docs}

    def job(doc):
        node_id = int(doc["id"])
        try:
            school, reports = parse_detail(node_id, fetch(DETAIL_URL.format(node_id)))
        except Exception as exc:
            print(f"  !! {node_id}: {exc}", file=sys.stderr)
            return None
        time.sleep(0.15)
        return school, reports

    schools, report_rows = [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, result in enumerate(pool.map(job, docs), 1):
            if result is None:
                continue
            school, reports = result
            doc = by_node[school["node_id"]]
            slug = (doc.get("url") or "").strip("/").split("/")[-1]
            slug_seed = re.search(r"-(\d{6,})$", slug)
            school.update({
                "name": re.sub(r"\s*\(\d+\)$", "", doc.get("name") or "").strip(),
                "index_name": doc.get("name") or "",
                "slug": slug,
                "seed_code": school["seed_code"] or (slug_seed.group(1) if slug_seed else ""),
                "funding_type": "|".join(doc.get("fundingType") or []),
                "organisation_type": "|".join(doc.get("organisationType") or []),
                "is_primary": doc.get("isPrimary"),
                "is_secondary": doc.get("isSecondary"),
                "is_special": doc.get("isSpecial"),
                "is_nursery": doc.get("isNursery"),
                "is_gaelic": doc.get("isGaelic"),
                "has_gaelic": doc.get("hasGaelic"),
                "report_count": len(reports),
            })
            schools.append(school)
            report_rows.extend(reports)
            if i % 100 == 0:
                print(f"  {i}/{len(docs)} schools, {len(report_rows)} reports", file=sys.stderr)

    # What this run did not see, a previous run may have. Rows for listed schools
    # that were not visited are carried over -- whether they were not asked for or
    # their page would not load -- because a school does not leave the register
    # when its detail page returns a 500, and eight of them were doing that on the
    # day this was written. Schools the index no longer lists are dropped: those
    # have really left, and schools.csv is supposed to say who is on it now.
    visited = {school["node_id"] for school in schools}
    missing = listed - visited
    if missing:
        kept = gone = 0
        for row in load_rows(SCHOOLS_CSV):
            node = int(row["node_id"])
            if node in visited:
                continue
            if node not in listed:
                gone += 1
                continue
            schools.append(row)
            kept += 1
        for row in load_rows(REPORTS_CSV):
            node = int(row["node_id"])
            if node not in visited and node in listed:
                report_rows.append(row)
        print(f"  {len(visited)} schools visited, {kept} of {len(missing)} not "
              f"visited carried over from the last harvest"
              + (f", {gone} dropped as no longer listed" if gone else "")
              + (f", {len(missing) - kept} never recorded at all"
                 if len(missing) > kept else ""), file=sys.stderr)

    order = ["seed_code", "name", "type", "funding_type", "local_authority", "address",
             "postcode", "telephone", "email", "website", "latitude", "longitude",
             "is_primary", "is_secondary", "is_special", "is_nursery", "is_gaelic",
             "has_gaelic", "organisation_type", "report_count", "node_id", "slug",
             "index_name", "detail_url"]
    for path, rows, fieldnames in [
        (SCHOOLS_CSV, schools, order),
        (REPORTS_CSV, report_rows,
         ["node_id", "pdf_name", "title", "published", "section", "file_type",
          "file_size", "pdf_url"]),
    ]:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written in a fixed order rather than the order the pages came back in, so
        # that a partial harvest and a full one produce the same file and a diff
        # shows what actually changed.
        rows = sorted(rows, key=lambda row: (int(row["node_id"]),
                                             row.get("pdf_name", "")))
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        print(f"wrote {len(rows)} rows -> {path}")


if __name__ == "__main__":
    main()

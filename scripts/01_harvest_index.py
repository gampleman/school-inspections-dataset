"""Harvest the full HMIE inspection-report index for a sector.

Two files come out of the same requests:

  data/raw/report_files.csv   every report file the inspectorate currently
                              publishes for the sector -- name, address, title,
                              date, size. This is the census: it is complete, and
                              a name in it is the name the file is served under.
  data/raw/report_index.csv   the indexed document behind each report -- funding,
                              local authority, sector flags, publication date.

They are separate because the two halves of the search endpoint do not join
cleanly. The JSON gives the document's node name and the rendered list gives the
file it links to, and for about 180 reports the two differ: the Umbraco node was
named before the PDF was uploaded under another name. Joining on the name matches
what it can and leaves the rest of report_index.csv without an address, which is
why anything that needs to know what is published reads report_files.csv instead.
"""
import csv
import json
import re
import sys
from html import unescape
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).parent))
from hmie_api import HmieSearch, BASE

OUT = Path(__file__).parents[1] / "data/raw/report_index.csv"
FILES_OUT = Path(__file__).parents[1] / "data/raw/report_files.csv"
PAGE_SIZE = 1000
ORDER = "aZ"

RESULT_RE = re.compile(
    r'<li class="ds_search-result">.*?href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>'
    r'(?P<meta>.*?)</li>', re.S)
META_RE = re.compile(r'ds_metadata__value">\s*(.*?)\s*</dd>', re.S)


def strip(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", text))).strip()


def key_of(name):
    """A name in the form both halves of the endpoint agree on, where they agree.

    The JSON calls a report `Ardeer-PS-SIF-070323` and the link points at
    `ardeer-ps-sif-0703232.pdf`; the punctuation, the case and the `.pdf` are
    noise, so they are taken out before comparing. What remains is a real
    disagreement or a real match.
    """
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\.pdf$", "", name.lower()))


def harvest(**filters):
    """Every indexed report and every published file, over as many pages as it takes.

    Asked in relevance order the endpoint reshuffles ties between requests, so a
    handful of reports fall down the gap between one page and the next and are
    never returned at all. A-Z is a total order and pages through cleanly, which
    is the only reason this asks for it.
    """
    client = HmieSearch()
    docs, rendered = {}, {}
    page = 1
    while True:
        payload = json.loads(client.search(page=page, page_size=PAGE_SIZE,
                                          order=ORDER, **filters))
        total = payload["totalCount"]
        for hit in payload["results"]:
            doc = hit["document"]
            docs[doc["name"]] = doc
        html = client.search(page=page, page_size=PAGE_SIZE, order=ORDER,
                             as_json=False, **filters)
        for match in RESULT_RE.finditer(html):
            # Gaelic titles and filenames come back HTML-escaped, and the path is
            # percent-encoded; the name wanted here is the one the file is stored
            # under, so both are undone.
            url = unescape(match.group("url"))
            name = unquote(Path(url).stem)
            meta = [strip(m) for m in META_RE.findall(match.group("meta"))]
            # Keyed by the name itself, not by key_of it: two files can differ only
            # in their punctuation (all-saintspsvl14122021 and allsaintspsvl141221
            # are two reports of two different visits) and the census has to hold
            # both.
            rendered[name] = {
                "pdf_name": name,
                "pdf_url": BASE + url,
                "title": strip(match.group("title")),
                "org_type_label": meta[0] if meta else "",
                "published_label": meta[1] if len(meta) > 1 else "",
                "file_size": meta[3] if len(meta) > 3 else "",
            }
        print(f"page {page}: {len(docs)} docs / {len(rendered)} rendered of {total}",
              file=sys.stderr)
        if len(docs) >= total or not payload["results"]:
            break
        page += 1
    return docs, rendered


def main():
    docs, rendered = harvest(primary=True)
    by_key = {key_of(name): render for name, render in rendered.items()}
    doc_by_key = {key_of(name): doc for name, doc in docs.items()}
    rows = []
    for name, doc in sorted(docs.items(), key=lambda pair: pair[0].lower()):
        school = doc.get("reportSchool") or {}
        render = by_key.get(key_of(name), {})
        rows.append({
            "report_key": key_of(name),
            # The report document's own node, not the school's: the indexed
            # document carries no link back to the school beyond the flags below.
            # Which school a report belongs to is settled by the school's own
            # detail page, in data/raw/school_reports.csv.
            "report_node_id": doc.get("id"),
            "document_name": doc.get("name", ""),
            "title": render.get("title", ""),
            "pdf_name": render.get("pdf_name", ""),
            "pdf_url": render.get("pdf_url", ""),
            "published_on": (doc.get("publishedOnDate") or "")[:10],
            "funding_type": "|".join(school.get("funding") or []),
            "local_authority": "|".join(a["name"] for a in school.get("localAuthority") or []),
            "organisation_type": "|".join(school.get("organisationType") or []),
            "is_primary": school.get("isPrimary"),
            "is_secondary": school.get("isSecondary"),
            "is_special": school.get("isSpecial"),
            "is_nursery": school.get("isNursery"),
            "is_gaelic": school.get("isGaelic"),
            "has_gaelic": school.get("hasGaelic"),
            "file_size": render.get("file_size", ""),
        })
    # The census, from the rendered list alone, so that it is complete even for
    # the reports whose document name does not match their filename.
    files = sorted(
        ({"pdf_name": render["pdf_name"], "pdf_url": render["pdf_url"],
          "title": render["title"], "published": render["published_label"],
          "org_type_label": render["org_type_label"],
          "file_size": render["file_size"],
          "published_on": (doc_by_key.get(key_of(name), {}).get("publishedOnDate")
                           or "")[:10]}
         for name, render in rendered.items()),
        key=lambda row: row["pdf_name"].lower())

    OUT.parent.mkdir(parents=True, exist_ok=True)
    for path, out in [(OUT, rows), (FILES_OUT, files)]:
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(out[0]))
            writer.writeheader()
            writer.writerows(out)
        print(f"wrote {len(out)} rows -> {path}")
    unmatched = sum(1 for row in rows if not row["pdf_name"])
    print(f"  {len(rows) - unmatched} of {len(rows)} documents matched a published "
          f"file by name; {unmatched} did not, and are in report_files.csv only",
          file=sys.stderr)


if __name__ == "__main__":
    main()

"""Harvest the full HMIE inspection-report index for a sector into data/raw/report_index.csv.

Combines the JSON document (school flags, funding, local authority, published date)
with the rendered result list (PDF URL, human-readable title, file size).
"""
import csv
import json
import re
import sys
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from hmie_api import HmieSearch, BASE

OUT = Path(__file__).parents[1] / "data/raw/report_index.csv"
PAGE_SIZE = 1000

RESULT_RE = re.compile(
    r'<li class="ds_search-result">.*?href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>'
    r'(?P<meta>.*?)</li>', re.S)
META_RE = re.compile(r'ds_metadata__value">\s*(.*?)\s*</dd>', re.S)


def strip(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", text))).strip()


def harvest(**filters):
    client = HmieSearch()
    docs, rendered = {}, {}
    page = 1
    while True:
        payload = json.loads(client.search(page=page, page_size=PAGE_SIZE, **filters))
        total = payload["totalCount"]
        for hit in payload["results"]:
            doc = hit["document"]
            docs[doc["name"].lower()] = doc
        html = client.search(page=page, page_size=PAGE_SIZE, as_json=False, **filters)
        for match in RESULT_RE.finditer(html):
            url = match.group("url")
            meta = [strip(m) for m in META_RE.findall(match.group("meta"))]
            rendered[Path(url).stem.lower()] = {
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
    rows = []
    for key, doc in sorted(docs.items()):
        school = doc.get("reportSchool") or {}
        render = rendered.get(key, {})
        rows.append({
            "report_key": key,
            "node_id": doc.get("id"),
            "title": render.get("title", ""),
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
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} rows -> {OUT}")


if __name__ == "__main__":
    main()

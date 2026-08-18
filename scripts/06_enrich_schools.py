"""Gather the two facts about a school no education register carries: when it was
founded, and whether it boards.

Neither the HMIE register, the gov.scot school contact details, the school level
summary nor the Registrar's list of independent schools carries the year a school
was founded, so there is nothing to join to. This gathers what the published
sources do say, school by school, and records for each year the words it was read
from. Nothing is inferred from a school's name, its building or its neighbours: a
school no source covers is left empty, which is most of them.

Boarding is a separate question with a better answer, in from_care_register below:
residential accommodation for pupils has to be registered with the Care
Inspectorate as a school care accommodation service, so its register settles the
question for every school rather than only for the independent ones.

Four sources for the founding year, in the order a disagreement between them is
settled:

  1. gov.scot "Schools Opened or closed", for schools opened since 1972. The
     register's own record of an opening, so it is believed over everything else.
     Its earlier dates are artefacts of when the register began (1970-08-31 and
     1970-09-08 recur; Corseford School is dated 1957-08-31 on a closure row) and
     are not founding dates, so only "Opened" rows from 1972 on are read.
  2. The inspection reports, which sometimes say in their contextual information
     that "The school was established in 1874". The subject of the sentence has to
     be read to use it: the same phrasing describes a building, a nursery class, a
     Gaelic Medium provision or a campus, none of which founds the school.
  3. The independent schools' own websites, whose history pages state a founding
     year the reports usually do not. Only the 126 independent schools are
     visited: 30 council schools with a website were sampled the same way and not
     one of them stated a founding year anywhere a link called history, heritage
     or about led, so the remaining 2,800 are not worth asking. The fees for these
     same independent schools are wanted anyway, and 07_fees.py reuses this cache.
  4. Wikidata's inception date (P571). Weakest, because the item is matched to the
     register by name rather than by SEED code and the value is often unsourced.

English Wikipedia was tried and dropped: of 40 inspected schools sampled, five had
an article, four of those were about the village rather than the school, and one
gave a founding year.

A statement about a building is kept separately, in main_building_year, because
"The school was built in 1978" dates the building rather than the school, and
because the two often differ by a century.

Inputs
  data/interim/report_meta.csv              one row per PDF (from 04_parse_reports.py)
  data/interim/txt/*.txt                    report text (from 04_parse_reports.py)
  data/raw/school_contact_details_*.xlsx    gov.scot: "Schools Opened or closed"
  data/raw/independent_schools_register_*.xlsx  Registrar: boarding provision
  data/raw/care_inspectorate_datastore_*.csv    Care Inspectorate: every registered
                                                care service, fetched here
  data/raw/wikidata_school_inception.csv    fetched here, then cached
  data/interim/websites/                    pages fetched here, then cached

Outputs
  data/interim/school_founding.csv     one row per school any source covers, with
                                       the year, its source, the words behind it,
                                       and what the other sources said
  data/interim/school_boarding.csv     one row per school, with whether it boards
                                       and the service registration that says so

Run order: 04_parse_reports.py, then this, then 05_build_dataset.py, which copies
both into data/processed/schools.csv. Re-running is cheap and offline once the
website, Wikidata and datastore caches are warm; --offline forbids fetching.
"""
import argparse
import collections
import csv
import glob
import importlib.util
import re
import time
from html import unescape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

import openpyxl

ROOT = Path(__file__).parents[1]
INTERIM = ROOT / "data/interim"
RAW = ROOT / "data/raw"
WEBSITES = INTERIM / "websites"

USER_AGENT = "school-statistics-research/0.1"
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"

# The dataset builder owns what the registers say and which school each report is
# about, so its readers are reused here rather than repeated.
spec = importlib.util.spec_from_file_location(
    "dataset_builder", Path(__file__).parent / "05_build_dataset.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

# How far back to look for the subject of a sentence about a year. Long enough to
# reach over a sentence boundary, because the subject is regularly left in the
# sentence before: "The school's modern building has a mixture of open-plan and
# traditional classrooms, and a variety of other spaces. It was opened in 2012."
SUBJECT_WINDOW = 200

# What a year can be about. Only "school" makes the year the school's own founding.
# "other" holds the things that are set up at a school without founding it, a few
# of which are named in the same breath as the school ("The school partnership was
# established in August 2016"), so it is listed first and wins where two words
# start in the same place.
SUBJECTS = [
    ("other", r"\b(?:school partnership|partnership|leadership team|team|"
              r"parent council|pupil council|committee|association|cluster|"
              r"nursery|sgoil-àraich|early learning|early years|elcc?|setting|"
              # a centre at a school, not the centre of a town: The Edinburgh
              # Academy is "situated in the centre of the City of Edinburgh"
              r"provision|(?:learning|resource|support|community|childcare)"
              r"[ -]cent(?:re|er)|the cent(?:re|er)(?!\s+of\b)|unit|department|"
              r"prep school|preparatory|medium education|nurture)\b"),
    ("building", r"\b(?:building|campus|premises|annexe|annex|extension|block|"
                 r"classrooms?|playroom|hall)\b"),
    ("school", r"\b(?:school|college|academy|bun-?sgoil|sgoil|institution|"
               r"seminary)\b"),
]
SUBJECTS = [(kind, re.compile(pattern, re.I)) for kind, pattern in SUBJECTS]
OTHER_RE = dict(SUBJECTS)["other"]
# What a subject cannot hide behind. "was opened in 1991" says nothing new about
# the subject, but "established a nurture classroom in January 2022" names one.
OBJECT_RE = re.compile(r"^\s*(?:a|an|the|its|their|his|her|two|three|new|"
                       r"current|first|second|purpose-built)\b", re.I)
# A school described as new when it opened is a building opening, whatever the
# sentence calls it: Seamab School's "new £6 million purpose-built school opened
# in early 2026" is the school of 1971 in its third home.
NEW_SUBJECT_RE = re.compile(r"\b(?:new|newly|purpose[ -]built|replacement|"
                            r"rebuilt|refurbished)\b", re.I)

YEAR = r"(1[4-9]\d\d|20[0-3]\d)"
# Ways a report or a school's own page dates the school or its building. Each is
# rated, because "founded" is a statement about the institution while "opened" is
# as often about the building it moved into. The verb, whatever comes between it
# and the year, and the year are captured separately; see statements.
PHRASINGS = [
    ("founded", 3, re.compile(r"\b(founded|established|dates? from|"
                              r"has stood (?:here )?since|opened its doors)\b"
                              r"([^.]{0,40}?\b)" + YEAR, re.I)),
    ("opened", 2, re.compile(r"\b(open(?:ed|ing))\b"
                             r"([^.]{0,60}?\b(?:in|during)\s+(?:\w+\s+){0,2})" + YEAR,
                             re.I)),
    ("built", 1, re.compile(r"\b(built|constructed|erected|dates? back)\b"
                            r"([^.]{0,40}?)" + YEAR, re.I)),
]
# A school that re-opened was founded earlier, and a rebuilt building is not the
# original: North Ronaldsay Community School "was closed in 2017 and then
# re-opened in 2021".
REOPENED_RE = re.compile(r"\bre-?open|\brebuil[dt]|\bre-?established", re.I)

# The registers and Wikidata name the councils differently.
COUNCIL_ALIASES = {
    "city of edinburgh": "edinburgh city",
    "outer hebrides": "eilean siar (western isles)",
    "na h-eileanan an iar": "eilean siar (western isles)",
}

SOURCE_RANK = {"gov.scot register": 4, "inspection report": 3,
               "school website": 2, "Wikidata": 1}

FIELDS = ["seed_code", "school_name", "local_authority", "sector",
          "year_founded", "year_founded_source", "main_building_year",
          "main_building_source", "sources_disagree", "other_years"]


def subject(window):
    """What the last thing named in a piece of text is: a school, a building, other.

    The last, because these sentences are almost all passive and the subject sits
    immediately before the verb: "The building was opened in 2009" is about a
    building and "The school was opened in 1965" about a school, while "It opened
    in 1987", said of a school "with an established Gaelic Medium provision", is
    about the provision. Ties go to the first of SUBJECTS, so that a "school
    partnership" is not read as a school.
    """
    mentions = [(hit.start(), -order, kind)
                for order, (kind, pattern) in enumerate(SUBJECTS)
                for hit in pattern.finditer(window)]
    return max(mentions, default=(0, 0, ""))[2]


# Where a sentence begins. A full stop is the usual mark, but these documents put
# a bulleted list, a page footer and a section heading where a sentence break
# belongs and print no stop at all, which would otherwise leave the framework's
# own wording ("developing a shared vision, values and aims relevant to the school
# and its community") inside the sentence being read.
SENTENCE_START_RE = re.compile(r"\.\s|■|\|\s|Key contextual information|\bContext\b")


def sentence_around(text, position):
    """The sentence a position falls in, as far back as the last sentence break."""
    window = text[max(0, position - 300):position]
    breaks = list(SENTENCE_START_RE.finditer(window))
    return window[breaks[-1].end():] if breaks else window


def statements(text):
    """Every dated statement in a piece of prose, with what it is about.

    Yields (kind, phrasing, strength, year, quote), where the kind is the reading
    of what the year dates. Three things decide it. A verb of construction always
    dates a building, whatever it is said of. Otherwise, where the verb takes an
    object the object is what is dated, so "The school established a nurture
    classroom in January 2022" dates a classroom; where it does not, the subject
    before the verb is, reaching back over a sentence boundary because the subject
    is often left in the sentence before.

    Last, a founding is not credited to the school when something else at the
    school is the topic of the sentence: "The nursery is situated within a
    purpose-built extension to the school that opened in 2021" dates the extension,
    however the relative clause is read. The cost of that caution is a school
    actually named "Learning Centre" cannot be dated from a sentence of its own.
    """
    text = " ".join(text.split())
    for phrasing, strength, pattern in PHRASINGS:
        for match in pattern.finditer(text):
            if REOPENED_RE.search(text[max(0, match.start() - 12):match.end()]):
                continue
            before = text[max(0, match.start() - SUBJECT_WINDOW):match.start()]
            between = match.group(2)
            # Where the verb takes an object, the object is dated and the subject
            # before the verb is not, so an object naming nothing on the list is a
            # thing of its own: "The school community established their vision,
            # values and aims in 2021" dates the vision.
            kind = (subject(between) or "other") if OBJECT_RE.match(between) \
                else subject(before)
            if phrasing == "built":
                kind = "building"
            elif kind == "school" and NEW_SUBJECT_RE.search(before[-50:]):
                kind = "building"
            elif kind == "school" and OTHER_RE.search(
                    sentence_around(text, match.start())):
                kind = "other"
            quote = text[max(0, match.start() - 90):match.end() + 30].strip()
            yield kind, phrasing, strength, match.group(3), quote


def from_gov_register(schools):
    """Opening dates the gov.scot register records, for schools opened since 1972."""
    path = sorted(glob.glob(str(RAW / "school_contact_details_*.xlsx")))[-1]
    sheet = openpyxl.load_workbook(path, read_only=True,
                                   data_only=True)["Schools Opened or closed"]
    found = []
    for row in sheet.iter_rows(min_row=8, values_only=True):
        council, status, code, name = row[0], str(row[2] or "").strip(), row[3], row[4]
        opened = str(row[6] or "")[:10]
        code = B.seed(str(code or ""))
        if status != "Opened" or code not in schools or not opened[:4].isdigit():
            continue
        if int(opened[:4]) < 1972:
            continue
        found.append({
            "seed_code": code, "kind": "school", "source": "gov.scot register",
            "strength": 3, "year": opened[:4],
            "detail": f'{Path(path).name} "Schools Opened or closed" '
                      f'(opened {opened})',
        })
    print(f"  gov.scot register: {len(found)} schools opened since 1972")
    return found


def from_reports(schools):
    """What the inspectors say, in the contextual information, about a school's age."""
    meta = {row["pdf_name"]: row for row in B.read_csv(INTERIM / "report_meta.csv")}
    B.resolve_report_schools(meta, schools)

    found, seen_quotes = [], set()
    for path in sorted((INTERIM / "txt").glob("*.txt")):
        row = meta.get(path.stem) or meta.get(path.stem + ".pdf")
        code = row["seed_code"] if row else ""
        if code not in schools:
            continue
        for kind, phrasing, strength, year, quote in statements(
                path.read_text(encoding="utf-8", errors="replace")):
            if kind not in ("school", "building"):
                continue
            # One visit publishes up to four documents and a translation, all
            # repeating the contextual information; count the statement once.
            if (code, kind, year, phrasing) in seen_quotes:
                continue
            seen_quotes.add((code, kind, year, phrasing))
            found.append({
                "seed_code": code, "kind": kind, "source": "inspection report",
                "strength": strength, "year": year,
                "detail": f'{path.stem} ("{quote}")',
            })
    schools_found = {f["seed_code"] for f in found if f["kind"] == "school"}
    print(f"  inspection reports: {len(found)} dated statements, "
          f"{len(schools_found)} schools dated")
    return found


def fetch(url, dest, offline, pause=1.0):
    """Fetch a page once and keep it, or read the copy already kept.

    Every page a source is read from is cached so that a re-run neither depends on
    a site still being up nor asks it again, and so that what a claim was read
    from can be checked afterwards.
    """
    if dest.exists():
        return dest.read_text(encoding="utf-8", errors="replace")
    if offline:
        return ""
    request = Request(url, headers={"User-Agent": USER_AGENT,
                                    "Accept": "text/html,application/xhtml+xml"})
    try:
        with urlopen(request, timeout=30) as response:
            body = response.read(3_000_000).decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError, ConnectionError, OSError) as error:
        dest.with_suffix(".error").write_text(f"{url}\n{error}\n", encoding="utf-8")
        return ""
    finally:
        time.sleep(pause)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(body, encoding="utf-8")
    return body


def visible_text(html):
    """The words a reader sees, with the script, style and mark-up taken out."""
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return " ".join(unescape(html).split())


# Where a school keeps its own history. Tried in this order, and the first two
# pages found are read, because a homepage often carries the founding year in a
# strapline ("Founded in 1832") while the history page states it in full.
HISTORY_LINK_RE = re.compile(
    r"history|heritage|our[- _]story|about[- _](?:us|the[- _]school)|ethos|"
    r"welcome|tradition|founded", re.I)


def from_websites(schools, offline, limit=0):
    """Founding years the independent schools state on their own pages."""
    independent = [(code, school) for code, school in sorted(schools.items())
                   if school["sector"] == "independent" and school["website"].strip()]
    if limit:
        independent = independent[:limit]

    found, visited = [], 0
    for code, school in independent:
        home = school["website"].strip()
        if not urlsplit(home).scheme:
            home = "https://" + home
        pages = {"home": home}
        html = fetch(home, WEBSITES / f"{code}-home.html", offline)
        if html:
            visited += 1
            links = []
            for match in re.finditer(r'(?is)<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>',
                                     html):
                href, label = match.group(1), visible_text(match.group(2))
                if HISTORY_LINK_RE.search(href) or HISTORY_LINK_RE.search(label):
                    target = urljoin(home, href)
                    if urlsplit(target).netloc == urlsplit(home).netloc:
                        links.append(target)
            for number, target in enumerate(dict.fromkeys(links)):
                if number >= 2:
                    break
                pages[f"page{number + 1}"] = target

        for label, url in pages.items():
            if label != "home":
                fetch(url, WEBSITES / f"{code}-{label}.html", offline)
            page = WEBSITES / f"{code}-{label}.html"
            if not page.exists():
                continue
            for kind, phrasing, strength, year, quote in statements(
                    visible_text(page.read_text(encoding="utf-8", errors="replace"))):
                if kind not in ("school", "building"):
                    continue
                found.append({
                    "seed_code": code, "kind": kind, "source": "school website",
                    "strength": strength, "year": year,
                    "detail": f'{url} ("{quote}")',
                })
    dated = {f["seed_code"] for f in found if f["kind"] == "school"}
    print(f"  school websites: {len(independent)} independent schools with an "
          f"address, {visited} pages fetched or cached, {len(dated)} schools dated")
    return found


# Schools in a Scottish council area with an inception date. The council area is
# required, not optional: asking for every school in the United Kingdom times the
# endpoint out, and a Scottish school is administratively inside one of the 32
# council areas (Q15060255) whatever else Wikidata places it in.
WIKIDATA_QUERY = """
SELECT ?item ?itemLabel ?inception ?laLabel WHERE {
  ?item wdt:P31/wdt:P279* wd:Q3914 ;
        wdt:P571 ?inception ;
        wdt:P131* ?la .
  ?la wdt:P31 wd:Q15060255 .
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,gd" }
}
"""


def wikidata_rows(offline):
    """Wikidata's school inception dates, fetched once into data/raw."""
    path = RAW / "wikidata_school_inception.csv"
    if not path.exists():
        if offline:
            print("  Wikidata: no cache and --offline, skipped")
            return []
        url = WIKIDATA_SPARQL + "?" + urlencode({"query": WIKIDATA_QUERY.strip()})
        # The endpoint answers in XML unless the wanted format is asked for in the
        # header; its format= parameter is not enough on its own.
        request = Request(url, headers={"User-Agent": USER_AGENT,
                                        "Accept": "text/csv"})
        # The endpoint rate-limits hard when it is under strain, once to one query
        # a minute, so a refusal is waited out rather than given up on.
        for attempt in range(4):
            try:
                with urlopen(request, timeout=180) as response:
                    path.write_bytes(response.read())
                break
            except (HTTPError, URLError, TimeoutError, OSError) as error:
                print(f"  Wikidata: {error}; waiting")
                if attempt == 3:
                    return []
                time.sleep(70)
    return B.read_csv(path)


def from_wikidata(schools, offline):
    """Inception dates for schools Wikidata names unambiguously.

    Matched by name rather than by SEED code, which Wikidata rarely carries, so
    the match has to be unique: one register school of that name and one Wikidata
    item of that name. Where both name a council they must agree, which separates
    schools that share a name (there are two Millbank Primary Schools).
    """
    rows = wikidata_rows(offline)
    if not rows:
        return []

    by_register_name = collections.defaultdict(list)
    for code, school in schools.items():
        by_register_name[B.name_key(school["school_name"])].append(code)
    by_item_name = collections.defaultdict(list)
    for row in rows:
        year = row["inception"][:4]
        if year.isdigit() and 1400 <= int(year) <= 2030:
            by_item_name[B.name_key(row["itemLabel"])].append(row)

    def council(name):
        name = name.strip().lower()
        return COUNCIL_ALIASES.get(name, name)

    found = []
    for name, items in by_item_name.items():
        codes = by_register_name.get(name, [])
        if len(items) != 1 or len(codes) != 1:
            continue
        item, code = items[0], codes[0]
        stated, registered = council(item["laLabel"]), council(schools[code]["local_authority"])
        if stated and registered and stated != registered:
            continue
        found.append({
            "seed_code": code, "kind": "school", "source": "Wikidata",
            "strength": 3, "year": item["inception"][:4],
            "detail": f'{item["item"]} (inception {item["inception"][:10]}, '
                      f'"{item["itemLabel"]}")',
        })
    print(f"  Wikidata: {len(rows)} school items with an inception date, "
          f"{len(found)} matched to the register")
    return found


CARE_DATASTORE_URL = ("https://ci-web-media-production-bucket.s3.eu-west-2."
                      "amazonaws.com/assets/resources/datastore/"
                      "260630datastoreexternal.csv")
CARE_DATASTORE_FILE = "care_inspectorate_datastore_2026-06-30.csv"
BOARDING_FIELDS = ["seed_code", "school_name", "local_authority", "sector",
                   "boarding", "boarding_source", "care_service_number",
                   "care_service_name", "care_service_registered"]
# A word in a service's name distinctive enough to raise the question of which
# school it belongs to. Everything a service and a school can share without being
# related is left out.
GENERIC_WORDS = {"school", "schools", "the", "of", "and", "residence", "halls",
                 "hall", "hostel", "house", "campus", "centre", "care",
                 "accommodation", "services", "service", "residential",
                 "council", "education", "primary", "secondary", "high",
                 "academy", "college", "cottage", "farm", "close", "support",
                 "intensive", "north", "south", "east", "west"}


def care_services(offline):
    """Every care service the Care Inspectorate has registered, from its datastore.

    The datastore is republished monthly; the snapshot is kept in data/raw so that
    a re-run reads the same list, and so that a "no boarding" reading can be dated.
    """
    path = RAW / CARE_DATASTORE_FILE
    if not path.exists():
        if offline:
            print("  Care Inspectorate: no datastore snapshot and --offline, skipped")
            return []
        request = Request(CARE_DATASTORE_URL, headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=300) as response:
            path.write_bytes(response.read())
    with path.open(encoding="utf-8-sig", errors="replace") as fh:
        return list(csv.DictReader(fh))


def distinctive(name):
    """The words in a service name that could identify the school it belongs to."""
    words = re.findall(r"[a-z']{4,}", B.name_key(name))
    return {word for word in words if word not in GENERIC_WORDS}


def from_care_register(schools, offline):
    """Whether each school boards, from the register of residential services.

    Accommodating pupils requires registration as a school care accommodation
    service, so a school with no such registration does not board. That is what
    makes it possible to answer for all 3,879 schools rather than only for the
    independent ones the Registrar covers, and the two sources agree wherever both
    speak: all 23 services matched to a school are at a school the Registrar
    already marks as boarding.

    A service is matched to a school by postcode and name together, or by a name
    only one school in the country has. Roughly half the 47 services cannot be
    matched at all, and those are the reason a school is sometimes left unanswered
    rather than answered "no": some are council hostels named after neither the
    school nor its address ("Papdale Halls of Residence", "Glencruitten Hostel"),
    and some are units run by a care provider under its own name. Any school whose
    name shares a distinctive word with an unmatched service, or which shares its
    postcode, is left blank instead, because it might be the school that service
    belongs to.
    """
    services = [row for row in care_services(offline)
                if "school care accommodation" in row["CareService"].lower()
                and row["ServiceStatus"] == "Active"]
    if not services:
        return {}

    by_postcode = collections.defaultdict(list)
    by_name = collections.defaultdict(list)
    for code, school in schools.items():
        by_postcode[school["postcode"].replace(" ", "").upper()].append(code)
        by_name[B.name_key(school["school_name"])].append(code)

    boards, unmatched = {}, []
    for service in services:
        name, postcode = service["ServiceName"], service["Service_Postcode"]
        here = by_postcode.get(postcode.replace(" ", "").upper(), [])
        code = max(here, key=lambda c: B.alike(name, schools[c]["school_name"]),
                   default="")
        if not (code and B.alike(name, schools[code]["school_name"]) >= 0.6):
            named = by_name.get(B.name_key(name), [])
            code = named[0] if len(named) == 1 else ""
        if code:
            boards[code] = service
        else:
            unmatched.append(service)

    doubtful = set()
    for service in unmatched:
        words = distinctive(service["ServiceName"])
        postcode = service["Service_Postcode"].replace(" ", "").upper()
        for code, school in schools.items():
            if words & distinctive(school["school_name"]) or (
                    postcode and school["postcode"].replace(" ", "").upper() == postcode):
                doubtful.add(code)

    snapshot = CARE_DATASTORE_FILE
    rows = {}
    for code, school in sorted(schools.items()):
        service = boards.get(code)
        if service:
            answer, source = "yes", f"{snapshot}: registered as a school care " \
                                    f"accommodation service"
        elif code in doubtful:
            answer, source = "", f"{snapshot}: a school care accommodation " \
                                 f"service nearby could not be tied to a school"
        elif school["boarding"] == "yes":
            # The Registrar is not overruled by a service this reader could not
            # find; a school it marks as boarding boards.
            answer, source = "yes", school["boarding_source"]
        else:
            answer, source = "no", f"{snapshot}: no school care accommodation " \
                                   f"service registered at the school"
        rows[code] = {
            "seed_code": code,
            "school_name": school["school_name"],
            "local_authority": school["local_authority"],
            "sector": school["sector"],
            "boarding": answer,
            "boarding_source": source,
            "care_service_number": service["CSNumber"] if service else "",
            "care_service_name": service["ServiceName"] if service else "",
            "care_service_registered": service["DateReg"][:10] if service else "",
        }

    counts = collections.Counter(row["boarding"] for row in rows.values())
    print(f"  Care Inspectorate: {len(services)} school care accommodation "
          f"services, {len(boards)} tied to a school, {len(unmatched)} not; "
          f"boarding yes {counts['yes']}, no {counts['no']}, "
          f"left open {counts['']}")
    disagree = [code for code, row in rows.items()
                if row["boarding"] and schools[code]["boarding"]
                and row["boarding"] != schools[code]["boarding"]]
    if disagree:
        print(f"  !! {len(disagree)} schools where the Registrar and the Care "
              f"Inspectorate disagree, e.g. "
              f"{[schools[c]['school_name'] for c in disagree[:3]]}")
    return rows


def choose(findings):
    """The year to publish, out of everything said about one school.

    The most authoritative source wins; within a source the plainest statement
    about the institution wins ("founded" over "opened"); and between two equally
    good statements the earlier year wins, because a school that opened twice was
    founded the first time. Papa Westray Community School is the case that needs
    all three: its findings say the island school "was established in 1877 and the
    community school opened in 2002".
    """
    return min(findings, key=lambda f: (-SOURCE_RANK[f["source"]], -f["strength"],
                                        int(f["year"])))


def combine(all_findings, schools):
    """One row per school, with the year chosen and what the rest said."""
    by_school = collections.defaultdict(list)
    for finding in all_findings:
        by_school[finding["seed_code"]].append(finding)

    rows = []
    for code, findings in sorted(by_school.items()):
        school = schools[code]
        founding = [f for f in findings if f["kind"] == "school"]
        building = [f for f in findings if f["kind"] == "building"]
        chosen = choose(founding) if founding else None
        others = sorted({(f["year"], f["source"]) for f in founding
                         if chosen and f["year"] != chosen["year"]})
        rows.append({
            "seed_code": code,
            "school_name": school["school_name"],
            "local_authority": school["local_authority"],
            "sector": school["sector"],
            "year_founded": chosen["year"] if chosen else "",
            "year_founded_source": (f'{chosen["source"]}: {chosen["detail"]}'
                                    if chosen else ""),
            "main_building_year": choose(building)["year"] if building else "",
            "main_building_source": (f'{choose(building)["source"]}: '
                                     f'{choose(building)["detail"]}' if building else ""),
            "sources_disagree": "yes" if others else "no",
            "other_years": "; ".join(f"{year} ({source})" for year, source in others),
        })
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true",
                        help="read only what is already cached; fetch nothing")
    parser.add_argument("--websites", type=int, default=0, metavar="N",
                        help="visit only the first N independent schools' sites")
    parser.add_argument("--skip-websites", action="store_true")
    args = parser.parse_args()

    schools, _register_file = B.build_schools()
    print(f"  {len(schools)} schools in the registers")

    findings = from_gov_register(schools)
    findings += from_reports(schools)
    if not args.skip_websites:
        findings += from_websites(schools, args.offline, args.websites)
    findings += from_wikidata(schools, args.offline)

    boarding = from_care_register(schools, args.offline)

    rows = combine(findings, schools)
    for path, fields, written in [
        (INTERIM / "school_founding.csv", FIELDS, rows),
        (INTERIM / "school_boarding.csv", BOARDING_FIELDS,
         list(boarding.values())),
    ]:
        if not written:
            continue
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(written)
        print(f"wrote {len(written)} rows -> {path}")

    dated = [row for row in rows if row["year_founded"]]
    print(f"  {len(dated)} of {len(schools)} schools have a founding year "
          f"({100 * len(dated) / len(schools):.1f}%), "
          f"{sum(1 for r in rows if r['main_building_year'])} have a building year, "
          f"{sum(1 for r in dated if r['sources_disagree'] == 'yes')} have sources "
          f"that disagree")
    by_source = collections.Counter(row["year_founded_source"].split(":")[0]
                                    for row in dated)
    for source, count in by_source.most_common():
        print(f"    {count:5d} {source}")


if __name__ == "__main__":
    main()

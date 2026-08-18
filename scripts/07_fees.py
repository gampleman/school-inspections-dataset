"""What the fee-charging schools in the dataset charged when they were inspected.

Twenty-five of the schools inspected in this corpus are independent, and nobody
publishes their fees as data. The Registrar's register of independent schools
records whether a school charges fees but not how much; the Scottish Council of
Independent Schools publishes averages, not schools. Each school publishes its
own schedule for the session ahead, and replaces it a year later, so the schedule
that was in force at an inspection is normally gone from the live site by the
time the inspection report is read. It survives in the Internet Archive, which is
where this script reads it.

For every independent school with an inspection, the sessions it was inspected in
are worked out (a session runs from August to July, so an inspection in January
2023 falls in session 2022-2023), the archive's index is asked for everything it
has holding "fee", "tuition" or "admission" in its address for that school's
site, and the snapshot nearest each session is read. A schedule is used for a
session only if it says which session it is for -- "Schedule of fees for session
2022-2023" -- or, failing that, if it was archived inside that session. Fees are
never carried across sessions: a school whose schedule for the session of its
inspection cannot be found is left blank rather than given the fee from the year
before or the year after.

What is published is the day fee for the primary stages, as an annual figure. Day
rather than boarding, because boarding is charged on top of tuition and only some
pupils board; primary rather than the school's senior fee, because these are
primary inspections. Schools band the primary years -- Dollar Academy charges less
for P1-P3 than for P4-P7 -- so the sheet carries the lowest and the highest band
it found and the headline figure is the highest, the fee for the last year of
primary. Fees quoted per term are multiplied by three, which is how every school
here divides its year; where a line quotes both a termly and an annual column the
annual column is read rather than derived. Every figure keeps the line it was read
from, the address it was read at and the date that address was archived, so any
of it can be checked.

Inflation adjustment uses the ONS Consumer Prices Index, all items (series D7BT,
2015=100), the general measure of consumer inflation rather than an education
index, so the adjusted figure answers "what would this fee be in today's money".
Each session's fee is deflated from the January in the middle of that session to
the most recent month the ONS has published, which is named in the sheet and in
the column heading rather than left implicit.

Inputs
  data/interim/report_meta.csv   which schools were inspected, and when
  data/raw/schools.csv           the HMIE register, through 05_build_dataset.py
  the Internet Archive           CDX index and snapshots, cached in data/interim/fees
  the ONS time series API        CPI all items, cached in data/raw

Output
  data/interim/school_fees.csv   one row per school and session, read by
                                 05_build_dataset.py into the inspection sheet

Fetching is polite: one request at a time, five seconds apart for the archive, and
every snapshot is kept on disk so that a re-run reads the copy. --offline forbids
fetching, and --school limits a run to one SEED code while the reading of a
schedule is being worked on.
"""
import argparse
import collections
import csv
import gzip
import importlib.util
import json
import re
import subprocess
import time
import zlib
from datetime import date
from html import unescape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).parents[1]
INTERIM = ROOT / "data/interim"
RAW = ROOT / "data/raw"
FEES = INTERIM / "fees"

USER_AGENT = "school-statistics-research/0.1"
CDX = "https://web.archive.org/cdx/search/cdx"
WAYBACK = "https://web.archive.org/web"
# The index and the snapshots are rate-limited hard, and answer 429 rather than
# queueing, so requests are spaced and a refusal is waited out rather than retried
# straight away.
ARCHIVE_PAUSE = 5.0
ARCHIVE_ATTEMPTS = 3
ARCHIVE_WAIT = 60.0

CPI_SERIES = "d7bt"
CPI_URL = ("https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/"
           f"{CPI_SERIES}/mm23/data")
CPI_FILE = RAW / f"ons_cpi_{CPI_SERIES}.json"

spec = importlib.util.spec_from_file_location(
    "dataset_builder", Path(__file__).parent / "05_build_dataset.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

# What in a web address is worth looking at. "admission" is included because a
# school as often puts its schedule under admissions as under fees, and "charges"
# and "prices" because a few of the small schools call it that. The word has to
# be a word of its own, or every page a school wrote about coffee and bird feeders
# comes with it.
FEE_URL_RE = re.compile(r"(?<![a-z])(fees?|tuition|admissions?|charges?|prices?)"
                        r"(?![a-z])", re.I)
# ... and what to leave alone, however it is addressed: forms for the extras
# charged on top of tuition, and the archive's own machine-readable side doors.
NOT_FEE_URL_RE = re.compile(
    r"instrumental|music-tuition|piping|drumming|riding|"
    r"wp-json|oembed|feed/?$|comments|\.(?:xml|json|jpe?g|png|gif|svg|css|js)$", re.I)

MONEY = re.compile(r"£\s?(\d[\d,]{2,8})(?:\.(\d\d))?")
# A thousands separator a school has typed with a space after it. The
# International School of Aberdeen prints its whole schedule as "£10, 400", and
# read literally that is ten pounds.
SPACED_THOUSANDS = re.compile(r"£\s?(\d{1,3}),\s+(\d{3})\b")
# The stages a primary inspection is about, as schools name them. Nursery and
# kindergarten are not primary and are priced by the session or the half-day, so
# they are matched in order to be excluded rather than read.
PRIMARY_STAGE_RE = re.compile(
    r"\b(?:p[1-7]\b|primary\s*[1-7]\b|primary\s+school|junior\s+school|junior\b|"
    r"prep(?:aratory)?(?:\s+school)?\b|lower\s+school|years?\s*[1-7]\b|y[1-7]\b|"
    r"form\s*[1-7]\b|transitus|class\s*[1-7]\b|grades?\s*[1-7]\b)\b", re.I)
NURSERY_STAGE_RE = re.compile(
    r"\b(?:nursery|kindergarten|pre[- ]?school|pre[- ]?prep|reception|"
    r"early\s+years|elc)\b", re.I)
SENIOR_STAGE_RE = re.compile(
    r"\b(?:s[1-6]\b|secondary|senior\s+school|senior\b|upper\s+school|"
    r"sixth\s+form|years?\s*(?:8|9|1[0-3])\b|y(?:8|9|1[0-3])\b|form\s*[45]\b)\b", re.I)
# A bare number in a column of its own is a year group: Fairview International
# School's schedule is a list running "1 £9,000" to "10 £13,000", where 1 to 7 are
# the primary years and 8 upwards are not.
BARE_YEAR_RE = re.compile(r"^(?:year\s+)?(\d{1,2})\b(?!\s*(?:%|years?\b))")
# What is charged besides tuition. A schedule prices all of it on the same page,
# and none of it is the fee for a year of primary school.
EXTRA_RE = re.compile(
    r"\badditional\b|\bin\s+addition\b|\bwill\s+be\s+added\b|"
    r"\bsupplement|\bsurcharge|\bdeposit\b|\bregistration fee\b|"
    r"\bapplication fee\b|\bacceptance\b|\bwrap[- ]?around\b|\bbefore[- ]school\b|"
    r"\bafter[- ]school\b|\bbreakfast\b|\btea[- ]?time\b|\bclub\b|\bper hour\b|"
    r"\bper lesson\b|\bper quarter\b|\bper month\b|\bmonthly\b|\blate payment\b|"
    r"\binsurance\b|\brefund\b|\bbursary\b|\bscholarship\b|\bdiscount\b|"
    r"\bsibling\b|\bexam(?:ination)? (?:fee|entr)|\buniform\b|\btrip\b|"
    r"\bminibus\b|\btransport\b|\bmusic (?:lesson|tuition)\b|\binstrumental\b|"
    r"\bexcursion\b|\bEAL\b|\blearning support\b|\bper night\b|\bper week\b|"
    r"\bmeal|\bstationery\b|\bgap\b|\bfine\b", re.I)
# A figure priced for named terms rather than for the session. The autumn of 2024
# was the last term before VAT was charged on school fees, so several schools
# re-priced in January 2025 and their pages give the autumn one price and the
# spring and summer another. Whether "£16,750 per the Spring and Summer Terms" is
# the price of each of those terms or of both together cannot be decided from the
# page -- two of Fettes' own snapshots read the two ways -- so a figure qualified
# like this is not turned into a year's fee at all, and the schedule the school
# published for the whole session is used instead.
NAMED_TERM_RE = re.compile(
    r"\b(?:autumn|winter|spring|summer|michaelmas|lent|trinity)\b(?=[^.]{0,30}?\bterm)"
    r"|\bterm\s+only\b|\b(?:two|2|remaining)\s+terms?\b", re.I)
# A place priced by the morning or the half day. A primary fee is the fee for a
# full year of school; these belong to the nursery and the after-school club. The
# count may be a digit: the International School of Aberdeen prices its preschool
# "3 Days £7,435", and a table of days read as a table of year groups turns the
# nursery's three-day rate into the fee for Primary 3. "Per session" is not among
# them: in Scotland a session is the school year.
PART_TIME_RE = re.compile(
    r"\b(?:half|one|two|three|four|five|\d{1,2})\s+"
    r"(?:mornings?|afternoons?|days?|sessions?)\b"
    r"|\bpart[- ]time\b|\bper\s+(?:morning|afternoon|half[- ]day|full\s+day|day)\b"
    r"|\bhalf[- ]day\b|\b\d{1,2}\s+weeks?\b", re.I)
# Below this, a yearly figure is not a year of primary school. The cheapest fees in
# the corpus are the small church schools at a little over three thousand pounds.
FEE_FLOOR_GBP = 1500

BOARDING_RE = re.compile(r"\bboard(?:er|ers|ing)\b|\bresidential\b", re.I)
DAY_RE = re.compile(r"\bday(?:\s+pupils?)?\b", re.I)
# Fees became liable to VAT on 1 January 2025, which puts a fifth on the bill in
# the middle of the corpus, so how a schedule treats it is recorded rather than
# smoothed over.
VAT_INCLUSIVE_RE = re.compile(r"\b(?:inclusive of|including|incl\.?|inc\.?|with)\s+VAT\b"
                              r"|\bVAT[- ]inclusive\b", re.I)
VAT_EXTRA_RE = re.compile(r"\b(?:plus|excluding|exclusive of|before|ex\.?)\s+VAT\b"
                          r"|\bVAT\s+(?:will be|is)\s+add", re.I)
TERM_RE = re.compile(r"\bper\s+term\b|\btermly\b|\beach\s+term\b|\ba\s+term\b|"
                     r"\bterm(?:'s)?\s+fee\b|\bper\s+instalment\b", re.I)
YEAR_RE = re.compile(r"\bper\s+annum\b|\bp\.?a\.?\b|\bannual(?:ly)?\b|"
                     r"\bper\s+year\b|\bper\s+session\b|\bfull\s+session\b|"
                     r"\byearly\b|\btotal\b|\bacademic\s+year\b|\bfull\s+year\b|"
                     r"\bfor\s+the\s+(?:session|academic\s+year|year)\b", re.I)
# What the small schools charge instead of a fee per year group: one fee for the
# whole school, billed by the month or by the year and discounted for the second
# child in a family rather than banded by stage.
PER_PUPIL_RE = re.compile(r"\bper\s+(?:pupil|child|student)\b|\bper\s+famil(?:y|ies)\b"
                          r"|\b(?:1st|first)\s+child\b|\beach\s+child\b", re.I)
A_YEAR_RE = re.compile(r"\ba\s+year\b|\bper\s+year\b|\bper\s+annum\b|\bannual|"
                       r"\bper\s+session\b|\bfor\s+the\s+(?:year|session)\b", re.I)
A_MONTH_RE = re.compile(r"\bper\s+month\b|\bmonthly\b|\ba\s+month\b|"
                        r"\brate\s+per\s+month\b", re.I)
MONTHS_A_YEAR_RE = re.compile(r"\b(9|10|11|12)\s+months\b", re.I)
# The extras, as they appear on the pages of schools that charge one flat fee. This
# is EXTRA_RE without the clauses about months and terms, because for these schools
# the monthly figure is the fee rather than a sign that something else is being
# priced.
FLAT_EXTRA_RE = re.compile(
    r"\bin\s+addition\b|\bwill\s+be\s+added\b|\badditional\b|"
    r"\bdeposit\b|\bregistration fee\b|\bapplication fee\b|\bacceptance\b|"
    r"\bwrap[- ]?around\b|\bbefore[- ]school\b|\bafter[- ]school\b|\bbreakfast\b|"
    r"\bclub\b|\bper hour\b|\bper lesson\b|\blate payment\b|\brefund\b|"
    r"\bbursary\b|\bscholarship\b|\buniform\b|\btrip\b|\bexcursion\b|\bminibus\b|"
    r"\btransport\b|\bmeal|\bstationery\b|\bper night\b|\bper week\b|\bfine\b|"
    r"\bfundrais|\bdonation", re.I)
# A flat fee is stated on its own terms -- "£400 per pupil per month for 12 months
# of the year" -- so it does not need the protection the banded reading needs
# against a figure that is really a term's instalment, and the floor is lower:
# Melville-Knox charges £120 a month over ten months, which is £1,200 a year and
# is the cheapest school fee in the corpus.
FLAT_FEE_FLOOR_GBP = 900

# A session as a school writes it: "2022-2023", "2022/23", "2022 - 23".
SESSION_RE = re.compile(r"\b(20[1-3]\d)\s*[/–—-]\s*(20[1-3]\d|[1-3]\d)\b")
# A session written as the year it begins in, which is how a school that charges the
# same all year names it: "The cost for the 2024 academic year is £400 per pupil per
# month". A school year beginning in 2024 is session 2024-2025.
ONE_YEAR_RE = re.compile(r"\b(20[1-3]\d)\s+(?:academic\s+year|school\s+year|session)\b"
                         r"|\b(?:academic\s+year|school\s+year|session)\s+(20[1-3]\d)\b",
                         re.I)

FIELDS = ["seed_code", "school_name", "session", "inspection_dates",
          "tuition_fee_annual_gbp", "tuition_fee_real_gbp", "price_base_month",
          "fee_stage", "fee_primary_min_gbp", "fee_primary_max_gbp", "fee_basis",
          "vat_treatment", "document_session", "source_url", "snapshot_date",
          "quote", "note"]


def session_of(date):
    """The school session a date falls in, as schools write it: 2022-2023.

    August to July, because that is when a Scottish school year and the fee
    schedule that goes with it begin: an inspection on 16 January 2023 was paying
    the fees set for session 2022-2023.
    """
    year, month = int(date[:4]), int(date[5:7] or 8)
    start = year if month >= 8 else year - 1
    return f"{start}-{start + 1}"


def session_window(session):
    """The first and last month of a session, as YYYYMM strings for the archive."""
    start = int(session[:4])
    return f"{start}08", f"{start + 1}07"


def normalise_session(first, second):
    """A session written any of the ways schools write it, as 2022-2023."""
    start = int(first)
    end = int(second) if len(second) == 4 else start // 100 * 100 + int(second)
    return f"{start}-{end}" if end == start + 1 else ""


def sessions_wanted(schools):
    """Which sessions each fee-charging school was inspected in.

    Taken from the reports rather than from the built inspection sheet, so that
    this script depends on the same reading of the reports as everything else and
    not on the order the scripts are run in. Grouping documents into visits does
    not matter here: two documents from one visit fall in the same session.
    """
    meta = {row["pdf_name"]: row for row in B.read_csv(INTERIM / "report_meta.csv")}
    B.resolve_report_schools(meta, schools)
    wanted = collections.defaultdict(lambda: collections.defaultdict(set))
    for name, row in meta.items():
        school = schools.get(row["seed_code"])
        if not school or school["sector"] != "independent":
            continue
        date = row["inspection_date"] or B.event_date(name, row["report_date"])
        if date:
            wanted[row["seed_code"]][session_of(date)].add(date)
    return wanted


def cpi_index():
    """The ONS consumer prices index by month, and the latest month it has."""
    if not CPI_FILE.exists():
        request = Request(CPI_URL, headers={"User-Agent": USER_AGENT,
                                           "Accept": "application/json"})
        with urlopen(request, timeout=60) as response:
            CPI_FILE.write_bytes(response.read())
    data = json.loads(CPI_FILE.read_text(encoding="utf-8"))
    months = {}
    for entry in data.get("months", []):
        stamp = time.strptime(entry["date"], "%Y %b")
        months[f"{stamp.tm_year}-{stamp.tm_mon:02d}"] = float(entry["value"])
    base = max(months)
    print(f"  ONS CPI ({data['description']['title']}): {len(months)} months, "
          f"latest {base} = {months[base]}")
    return months, base


def plain(body):
    """The bytes as the school's server meant them to be read.

    A snapshot asked for as it was stored comes back exactly as the server sent
    it, headers and all, so a page the server compressed arrives compressed. Left
    alone it reads as line noise, which is indistinguishable from a fee page with
    no fees on it -- the International School of Aberdeen's schedule was lost that
    way -- so it is expanded here.
    """
    try:
        if body[:2] == b"\x1f\x8b":
            return gzip.decompress(body)
        if body[:1] == b"\x78" and body[1:2] in (b"\x01", b"\x5e", b"\x9c", b"\xda"):
            return zlib.decompress(body)
    except (OSError, zlib.error):
        return body
    return body


def fetch_bytes(url, dest, offline, pause=1.0, attempts=1, wait=0.0):
    """Fetch a document once and keep it, or read the copy already kept.

    Kept as bytes because half of these documents are PDFs. A compressed document
    is written out expanded, in place, so that the copy on disk is the document
    itself and pdftotext can be pointed straight at it. A refusal is recorded
    beside the place the document would have been, so that a re-run does not ask
    again and the gap can be explained.
    """
    if dest.exists():
        kept = dest.read_bytes()
        opened = plain(kept)
        if opened != kept:
            dest.write_bytes(opened)
            # Whatever pdftotext made of the compressed copy is worthless.
            dest.with_suffix(".txt").unlink(missing_ok=True)
        return opened
    if dest.with_suffix(".error").exists() or offline:
        return b""
    request = Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=90) as response:
                body = response.read(20_000_000)
        except (HTTPError, URLError, TimeoutError, ConnectionError, OSError) as error:
            time.sleep(pause)
            if attempt + 1 < attempts:
                time.sleep(wait)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.with_suffix(".error").write_text(f"{url}\n{error}\n", encoding="utf-8")
            return b""
        time.sleep(pause)
        dest.parent.mkdir(parents=True, exist_ok=True)
        body = plain(body)
        dest.write_bytes(body)
        return body
    return b""


def host_of(website):
    if not website.strip():
        return ""
    host = urlsplit(website if urlsplit(website).scheme else "https://" + website).netloc
    return host.lower().removeprefix("www.").split(":")[0]


# Addresses schools use for their mail without owning the domain, which say nothing
# about where their site is.
MAIL_PROVIDERS = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com",
                  "hotmail.co.uk", "yahoo.com", "yahoo.co.uk", "btinternet.com",
                  "btconnect.com", "icloud.com", "live.co.uk", "aol.com",
                  "modschools.org"}


def register_emails():
    """The address each independent school gives the Registrar, by SEED code."""
    register, _ = B.read_sheet("independent_schools_register_*.xlsx",
                               "Registered independent Schools ", 1)
    emails = {}
    for row in register:
        code = B.seed(row.get("SEED Code"))
        address = B.cell(row.get("Email address ") or row.get("Email address"))
        if code and "@" in address:
            emails[code] = address.split()[0]
    return emails


def hosts_for(code, school, emails, offline):
    """Where a school's site is now and where it used to be.

    The addresses in the registers go stale: the register still sends readers to
    glasgowhigh.com for the High School of Glasgow and to a page of
    cargilfield.edin.sch.uk that no longer answers. Three sources are put together
    rather than one being trusted -- the address as registered, wherever that
    address now redirects to, and the domain of the school's own email address in
    the Registrar's register -- because the archive indexes a site under the host it
    was served from, and a school that has moved has its old fees under the old
    host and its recent ones under the new.
    """
    found = []
    registered = host_of(school["website"])
    if registered:
        found.append(registered)

    cache = FEES / "hosts.json"
    known = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    if registered and code not in known and not offline:
        target = registered
        try:
            request = Request(f"https://{registered}/",
                              headers={"User-Agent": USER_AGENT})
            with urlopen(request, timeout=30) as response:
                response.read(2048)
                target = host_of(response.geturl()) or registered
        except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
            pass
        finally:
            time.sleep(1.0)
        known[code] = target
        cache.write_text(json.dumps(known, indent=1, sort_keys=True), encoding="utf-8")
    if known.get(code):
        found.append(known[code])

    domain = emails.get(code, "").split("@")[-1].lower()
    if domain and domain not in MAIL_PROVIDERS:
        found.append(domain)
    return list(dict.fromkeys(host for host in found if host))


def archived_pages(host, offline):
    """Everything the archive holds for a host that might state a fee.

    One index request per host, asking only for pages that were served
    (statuscode 200) whose address holds a word about fees, and keeping one
    snapshot per address per month. The date range is left out of the request and
    applied here instead: the index applies a collapse before it applies a range,
    so asking for one row per address and for 2019 onwards in the same request
    answers with the schools whose earliest fee page happens to postdate 2019 and
    with nothing at all for everyone else.

    The request has to be for the whole domain, because a school's pages are served
    with and without the www, but the answer is then held to the host that was
    asked for. Melville-Knox runs a school in the Highlands and another in Glasgow
    on one domain, one subdomain each, and the domain-wide answer offers Glasgow's
    schedule to whichever of them is being priced -- which would put a fee against a
    school that never charged it. Two schools of a group are two schools.
    """
    dest = FEES / f"cdx-{B.slug(host)}.json"
    query = urlencode([
        ("url", host), ("matchType", "domain"), ("output", "json"),
        ("limit", "3000"),
        ("filter", "statuscode:200"),
        ("filter", "urlkey:.*(fee|tuition|admission|charge|price).*"),
        ("collapse", "timestamp:6"),
    ])
    body = fetch_bytes(f"{CDX}?{query}", dest, offline, pause=ARCHIVE_PAUSE,
                       attempts=ARCHIVE_ATTEMPTS, wait=ARCHIVE_WAIT)
    if not body.strip():
        return []
    try:
        rows = json.loads(body)
    except json.JSONDecodeError:
        return []
    if not rows:
        return []
    header, pages = rows[0], []
    for row in rows[1:]:
        page = dict(zip(header, row))
        url = page["original"]
        if host_of(url) != host:
            continue
        if NOT_FEE_URL_RE.search(url) or not FEE_URL_RE.search(url):
            continue
        if page["mimetype"] not in ("text/html", "application/pdf"):
            continue
        pages.append({"url": url, "timestamp": page["timestamp"],
                      "pdf": page["mimetype"] == "application/pdf"})
    return pages


def pdf_lines(path):
    """A fee PDF as lines, laid out as it is printed.

    pdftotext -layout, as 04_parse_reports.py reads the inspection reports, and
    for the same reason: a fee table is a grid, and only layout mode keeps
    "Junior Day Fee" on the same line as the money beside it. Where a school's
    typesetting defeats even that -- Strathallan's 2020-2021 schedule prints its
    six figures in one text block and their labels in another -- the figures come
    out with no stage attached to them and are dropped rather than paired by
    guesswork.
    """
    text = path.with_suffix(".txt")
    if not text.exists():
        subprocess.run(["pdftotext", "-layout", str(path), str(text)],
                       check=False, capture_output=True)
    if not text.exists():
        return []
    return text.read_text(encoding="utf-8", errors="replace").splitlines()


def text_lines(body):
    """An HTML page as the lines a reader sees, with table rows kept whole.

    A fee table only makes sense row by row -- the stage in one cell, the money in
    the next -- so the mark-up that ends a row or a cell becomes a separator
    instead of disappearing, and the rest of the mark-up is dropped.
    """
    html = body.decode("utf-8", errors="replace")
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?is)</t[dh]>|</th>", " \t ", html)
    html = re.sub(r"(?is)</tr>|</p>|<br[^>]*>|</li>|</h[1-6]>|</div>", "\n", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return [" ".join(line.split()) for line in unescape(html).splitlines()]


# A fee document a page points at rather than states: the schedule as a PDF, or --
# Fernhill School publishes its fees this way -- as a photograph of a table.
FEE_LINK_RE = re.compile(
    r"""(?:href|src)\s*=\s*["']([^"']*(?:fee|tuition)[^"']*"""
    r"""\.(?:pdf|jpe?g|png|webp|docx?))["']""", re.I)
IMAGE_RE = re.compile(r"\.(?:jpe?g|png|webp)$", re.I)


def linked_documents(body):
    """The fee documents a page points at, by file name.

    Read so that an empty page can say what is missing from it. A school that puts
    its schedule in a PDF the archive never crawled and a school that publishes it
    as an image both leave a fee page with no fee on it, and those are different
    gaps with different remedies.
    """
    found = []
    for href in FEE_LINK_RE.findall(body.decode("utf-8", errors="replace")):
        name = urlsplit(unescape(href.strip())).path.rsplit("/", 1)[-1]
        if name:
            found.append(name)
    return list(dict.fromkeys(found))


def stated_session(lines):
    """The session a fee schedule says it is for, if it says.

    The first session named in the document, because a schedule names its own
    session in its title and only mentions others in passing ("an increase of 4%
    on 2021/22"). The whole document is searched: a page can carry a thousand lines
    of navigation above the heading that says which session its table is for.

    Failing a session written as a span, a year written on its own is taken:
    Mannafields says "the cost for the 2024 academic year", and a page that says so
    is a page about session 2024-2025 even when it is still up two years later.
    """
    for line in lines:
        match = SESSION_RE.search(line)
        if match and re.search(r"fee|session|year|charge|schedule|tuition", line, re.I):
            session = normalise_session(match.group(1), match.group(2))
            if session:
                return session
    for line in lines:
        match = ONE_YEAR_RE.search(line)
        if match:
            start = int(match.group(1) or match.group(2))
            return f"{start}-{start + 1}"
    return ""


def tidy(line):
    """A line with its spacing regularised, thousands separators and all."""
    return SPACED_THOUSANDS.sub(r"£\1,\2", " ".join(line.split()))


def amounts(line):
    """Every sum of money on a line, in pounds."""
    found = []
    for match in MONEY.finditer(line):
        pounds = int(match.group(1).replace(",", ""))
        if match.group(2):
            pounds += int(match.group(2)) / 100
        found.append(pounds)
    return found


def annual_from(line, sums, context):
    """The annual fee a line states, and how it was read.

    Schedules are laid out three ways. A line may give one figure with the basis
    said in words or in the table's heading; it may give a termly figure beside
    the annual total, which is three times it; or it may give the three terms'
    instalments, which add up to the year. Anything else is left alone: a line
    with two unrelated figures is as likely to be a discount or a deposit as a
    fee.

    A figure priced for a named term or for a part-time place is not turned into a
    year's fee: what it would take to do that -- how many terms it covers, how many
    mornings a week -- is the thing the page has left unsaid.
    """
    sums = [pounds for pounds in sums if pounds >= 200]
    if not sums:
        return 0, ""
    if NAMED_TERM_RE.search(line) or PART_TIME_RE.search(line):
        return 0, ""

    low, high = min(sums), max(sums)
    if len(sums) >= 2 and abs(high - low * 3) <= low * 0.08:
        return high, "annual column beside a termly one"
    if len(sums) == 3 and high - low <= low * 0.02:
        return sum(sums), "three termly instalments added"
    if len(sums) == 1:
        if TERM_RE.search(line) or (TERM_RE.search(context)
                                    and not YEAR_RE.search(line)):
            return low * 3, "termly figure times three"
        if YEAR_RE.search(line) or YEAR_RE.search(context):
            return low, "stated for the year"
    return 0, ""


# How the sheet says who a fee is charged to. What the reader works with is a bare
# "day" or "boarding"; what a reader of the sheet wants is a sentence.
WHOM = {"day": "charged to day pupils"}


def charged_for(text):
    """Whether a piece of a schedule is about day pupils or about boarders."""
    boarding, day = BOARDING_RE.search(text), DAY_RE.search(text)
    if day and not boarding:
        return "day"
    if boarding and not day:
        return "boarding"
    return ""


def day_column_first(heading):
    """Whether a table's heading puts the day fee in the first money column.

    Loretto's schedule is a grid: "Year Group | Day fee | Flexi Boarding | Weekly
    Boarding | Full Boarding", and every row after it carries four figures. The
    heading names both, so it cannot say what a single row is, but it does say
    which column comes first.
    """
    day, boarding = DAY_RE.search(heading), BOARDING_RE.search(heading)
    return bool(day and boarding and day.start() < boarding.start())


def vat_treatment(text):
    """Whether a figure is quoted with VAT in it, on top of it, or neither."""
    if VAT_INCLUSIVE_RE.search(text):
        return "inclusive of VAT"
    if VAT_EXTRA_RE.search(text):
        return "VAT charged on top"
    return ""


# How far the shadow of a boarding price reaches. Cargilfield prices its Pre-Prep
# stages nine lines above the boarders' fee, under a heading of their own, and a
# boarding house at the other end of a schedule says nothing about what the seven
# year olds pay.
BOARDING_REACH = 8


def boarding_zone(lines):
    """The lines close enough to a boarding price for a bare figure to be ambiguous.

    A page that merely mentions boarding says nothing about which of its figures
    are which: the Edinburgh Academy's schedule mentions residential trips and
    Robert Gordon's mentions what to budget for, and reading the word as a warning
    threw away every day fee on both pages. What makes an unlabelled figure
    ambiguous is a boarding figure beside it, or a boarding heading standing over
    the column it is in.
    """
    zone = set()
    for number, line in enumerate(lines):
        if not BOARDING_RE.search(line):
            continue
        if amounts(line) or (len(line.split()) <= 8
                             and re.search(r"\bfees?\b|\bcharges?\b", line, re.I)):
            zone.update(range(number - BOARDING_REACH, number + BOARDING_REACH + 1))
    return zone


# What can pass for a heading over a column of figures: a short line that does not
# end as a sentence does. Belhaven Hill's longest heading, "Form 3 (Year 6), Form 2
# (Year 7) and Form 1 (Year 8)", is thirteen words, and its shortest paragraph of
# prose is twenty-one. Mistaking prose for a heading loses a fee; mistaking prose
# for nothing at all leaves the heading above it standing over figures it has
# nothing to do with, which is the error that puts a wrong number in the sheet.
HEADING_WORDS = 16
HEADING_REACH = 30


def fee_lines(lines):
    """Every annual day fee for a primary stage a document states.

    Schedules are written as sections with the rows underneath them, so the
    reading is stateful: a heading says "Day Fees" and the four rows below it are
    day fees until "Boarding Fees" says otherwise, a heading says "Prep School" and
    the rows below it name only a year group, and a column heading says "per term"
    once for the whole table. What a row does say for itself always wins over what
    the section says.

    The stage of an unlabelled row is taken from the heading nearest above it,
    whatever that heading says -- not from the last heading that happened to name a
    stage. Fettes prices "Fettes Prep - 7-13 Years" and then "Fettes College -
    13-18 Years", and neither this reader nor any list of stage names knows what a
    school will call its senior school, so a heading it does not recognise has to
    put a stop to the one before it rather than let it stand. A heading more than
    thirty lines above a figure is not treated as governing it either.

    A row is only read as a day fee if it is one. An unlabelled figure standing
    beside a boarding price could be either, so it is left alone; one nowhere near a
    boarding price is a day fee, even if the same schedule prices boarding for older
    pupils further down. Cargilfield's Pre-Prep stages are priced under a heading of
    their own, nine lines above the boarders' fee, and reading the whole document as
    ambiguous lost the only figure it gives for the primary years.
    """
    zone = boarding_zone(lines)
    found = []
    stage_heading = basis_heading = vat_heading = ""
    stage_heading_at = -HEADING_REACH
    section = ""
    for number, line in enumerate(lines):
        line = tidy(line)
        if not line:
            continue
        sums = amounts(line)
        if not sums:
            # A line with no money in it may still say what the lines below are.
            if re.search(r"\bfees?\b", line, re.I) and charged_for(line):
                section = charged_for(line)
            if TERM_RE.search(line) or YEAR_RE.search(line):
                basis_heading = line
            elif len(line.split()) <= HEADING_WORDS and line[-1] not in ".!?;":
                stage_heading, stage_heading_at = line, number
            if vat_treatment(line):
                vat_heading = vat_treatment(line)
            continue

        if EXTRA_RE.search(line):
            continue
        if number - stage_heading_at > HEADING_REACH:
            stage_heading = ""

        # A row of a table that numbers the year groups and nothing else.
        bare = BARE_YEAR_RE.match(line)
        if bare and not PRIMARY_STAGE_RE.search(line) \
                and not SENIOR_STAGE_RE.search(line):
            if not 1 <= int(bare.group(1)) <= 7:
                continue
            line = f"Year {line}"

        own_stage = (PRIMARY_STAGE_RE.search(line) or NURSERY_STAGE_RE.search(line)
                     or SENIOR_STAGE_RE.search(line))
        stage_text = line if own_stage else f"{stage_heading} {line}"
        stage = PRIMARY_STAGE_RE.search(stage_text)
        if not stage:
            continue
        # Nursery is priced by the session or the half day, so a figure under a
        # nursery heading is not a year of primary school. A band that runs from
        # primary into secondary is a different matter: Belhaven Hill charges one
        # fee for "Form 3 (Year 6), Form 2 (Year 7) and Form 1 (Year 8)", and that
        # fee is what the last year of primary costs there.
        if not PRIMARY_STAGE_RE.search(line) and NURSERY_STAGE_RE.search(stage_text):
            continue
        if SENIOR_STAGE_RE.search(line) and not PRIMARY_STAGE_RE.search(line):
            continue
        # Boarding is charged on top of tuition and only some pupils board.
        for_whom = charged_for(line) or charged_for(stage_heading) or section
        column = ""
        if for_whom != "boarding" and len(sums) > 1 and day_column_first(stage_heading):
            sums, for_whom = sums[:1], "day"
            column = ", read from the first column of a day and boarding table"
        if for_whom == "boarding" or (not for_whom and number in zone):
            continue

        annual, how = annual_from(line, sums, f"{stage_heading} {basis_heading}")
        if annual < FEE_FLOOR_GBP:
            continue
        found.append({"stage": stage.group(0),
                      "stage_text": " ".join(stage_text.split())[:120],
                      "annual": annual, "how": how + column,
                      "for_whom": for_whom or "day or boarding not stated, and no "
                                             "boarding fee stands near it",
                      "vat": vat_treatment(line) or vat_treatment(stage_heading)
                             or vat_heading,
                      "line": line[:220], "at": number})
    return one_price_per_stage(without_termly_twins(found))


def one_price_per_stage(found):
    """Where a stage is priced more than once, the lowest of its prices.

    A schedule prices the same year twice when it charges some families more:
    St Mary's Music School gives "Junior instrumentalist fees" for pupils from
    the United Kingdom and again, higher, for pupils from outside it, and Robert
    Gordon's College gives each primary year with lunch and without. The lower is
    the fee the school charges for the year of school; the higher includes
    something else, and taking it would make the schools look dearer than they
    charge. The range beside the headline still shows the spread.
    """
    lowest = {}
    for fee in found:
        stage = " ".join(MONEY.sub("", fee["stage_text"]).lower().split())
        if stage not in lowest or fee["annual"] < lowest[stage]["annual"]:
            lowest[stage] = fee
    return sorted(lowest.values(), key=lambda fee: fee["at"])


def without_termly_twins(found):
    """Drop a figure that is exactly a third of another the document states.

    A schedule usually prints the term's figure in one column and the year's in
    the next. Where the page puts them in cells of their own -- St Aloysius'
    College prints "£3,807" and "£11,421" as two lines with nothing to tell them
    apart -- the smaller is the term's, and reading it as a year's fee would make
    the school look a third of its price.
    """
    stated = {fee["annual"] for fee in found}
    return [fee for fee in found
            if not any(abs(other - fee["annual"] * 3) <= other * 0.01
                       for other in stated)]


def flat_fee_lines(lines):
    """The one fee a school charges when it does not price by year group.

    The small church schools charge a household rather than a stage. Mannafields
    asks "£400 per pupil per month for 12 months of the year", Dóxa Theó lists
    "1st child enrolled / No discount / £2000 a year" and less for the second, and
    Melville-Knox bills "£120 per month, all over 10 months". There is no primary
    band to read because every year of the school costs the same, so the figure is
    taken as it stands and the sheet says that is what it is.

    A figure is only read where the page says what period it covers: a year, or a
    month together with the number of months the school bills for. A monthly figure
    with no count beside it is left alone, because whether a school bills over ten
    months or twelve is the thing the page has not said and the difference is a
    fifth of the fee. The highest of the figures is the one published: these
    schedules are graded by how many children a family has, and the first child's
    rate is what one pupil costs.

    This is a fallback. It reads only documents that priced nothing by stage, so a
    schedule with a primary band in it is never read this way.
    """
    found, recent = [], collections.deque(maxlen=3)
    for number, raw in enumerate(lines):
        line = tidy(raw)
        if not line:
            continue
        sums = [pounds for pounds in amounts(line) if pounds >= 60]
        context = " ".join(recent)
        recent.append(line)
        if len(sums) != 1:
            continue
        if (FLAT_EXTRA_RE.search(line) or NAMED_TERM_RE.search(line)
                or PART_TIME_RE.search(line) or BOARDING_RE.search(line)
                or PRIMARY_STAGE_RE.search(line) or NURSERY_STAGE_RE.search(line)
                or SENIOR_STAGE_RE.search(line)):
            continue
        both = f"{line} {context}"
        # Something has to say the figure is a fee for a child at the school, or
        # every sum a school has ever printed becomes one.
        if not re.search(r"\bfees?\b|\bcost\b|\btuition\b|\bchild\b|\bpupil\b|"
                         r"\bfamil(?:y|ies)\b", both, re.I):
            continue
        months = MONTHS_A_YEAR_RE.search(both)
        if A_MONTH_RE.search(both) and months:
            annual = sums[0] * int(months.group(1))
            how = (f"a monthly figure over the {months.group(1)} months the school "
                   f"bills for")
        elif A_YEAR_RE.search(both):
            annual, how = sums[0], "stated for the year"
        else:
            continue
        if annual < FLAT_FEE_FLOOR_GBP:
            continue
        found.append({"stage": "every stage",
                      "stage_text": "one fee for every stage",
                      "annual": annual, "how": how,
                      "for_whom": "one fee for the whole school, which prices no "
                                  "boarding",
                      "vat": vat_treatment(both),
                      "line": line[:220], "at": number})
    if not found:
        return []
    top = max(found, key=lambda fee: fee["annual"])
    if len(found) > 1:
        top = dict(top, how=f"{top['how']}, at the rate for a family's first child")
    return [top]


# Addresses that hold a word about fees and are still not a schedule: the page
# about paying for a place rather than the price of one, and the fees a school
# quotes to somebody other than a Scottish day family.
JUNK_URL_RE = re.compile(
    r"bursar|scholarship|assistance|concession|remission|discount|"
    r"payment[-_]?(?:success|fail)|enquir|contact|form|faq|event|news|vacanc|"
    r"booking|open[-_](?:day|morning|evening)|policy|terms[-_]and[-_]conditions|"
    r"overseas|international[-_]famil|military|forces|prospectus[-_]request", re.I)


def promise(page):
    """How likely an archived address is to be the schedule itself.

    Judged on the last segment of the path before the rest of it, because a school
    puts its schedule at /admissions/fees and its bursary policy at
    /admissions/fees/bursaries, and only the first of those states a price. Which
    is also why a refusal is decided on that last segment alone and why a fee word
    in it overrules the refusal: the International School of Aberdeen publishes its
    schedule at /admissions/fees-bursaries, one page for both. A PDF named for fees
    outranks a page: schools publish the schedule as a document and link to it. A
    negative score is not a ranking but a refusal.
    """
    path = urlsplit(page["url"]).path.lower()
    last = path.rstrip("/").rsplit("/", 1)[-1]
    if JUNK_URL_RE.search(last) and not re.search(r"fee|tuition", last):
        return -1
    score = (3 if re.search(r"fee|tuition", last) else
             2 if re.search(r"fee|tuition", path) else
             1 if re.search(r"charge|price", path) else 0)
    if page["pdf"] and re.search(r"fee|tuition|schedule", path):
        score += 2
    return score


def read_documents(code, school, sessions, emails, offline):
    """Read every fee document the archive has for one school, once each."""
    pages = []
    for host in hosts_for(code, school, emails, offline):
        pages += archived_pages(host, offline)
    if not pages:
        return []
    pages.sort(key=lambda page: page["timestamp"])

    # Only the snapshots that could bear on a session the school was inspected in:
    # the ones taken inside it, and the nearest on either side, since a schedule
    # for the coming session goes up before the session starts and is archived
    # again after it ends. Eight documents a session is enough to find a schedule
    # that exists, so the archive is not asked for more than that, and which eight
    # matters: a page whose last path segment is about fees is the schedule, a page
    # about bursaries or about fees for international families is not, and two
    # snapshots of the same address inside one session say the same thing twice.
    keep = {}
    for session in sessions:
        first, last = session_window(session)
        inside = [page for page in pages if first <= page["timestamp"][:6] <= last]
        before = [page for page in pages if page["timestamp"][:6] < first]
        after = [page for page in pages if page["timestamp"][:6] > last]
        # A snapshot of an address the school has not touched says what the last
        # one said, so the addresses are taken a round at a time -- the best page
        # first, then the next page, then the second snapshot of the first page --
        # and a school with one fee page still gets six looks at it.
        groups = collections.defaultdict(list)
        for page in inside:
            if promise(page) >= 0:
                groups[page["url"]].append(page)
        order = sorted(groups, key=lambda url: promise(groups[url][0]), reverse=True)
        chosen = []
        while len(chosen) < 6 and any(groups[url] for url in order):
            for url in order:
                if groups[url] and len(chosen) < 6:
                    chosen.append(groups[url].pop(0))
        edge = sorted(before[-8:] + after[:8], key=promise, reverse=True)
        chosen += [page for page in edge if promise(page) >= 0][:2]
        for page in chosen:
            keep[(page["url"], page["timestamp"])] = page

    documents = []
    for (url, timestamp), page in sorted(keep.items(), key=lambda kv: kv[0][1]):
        suffix = ".pdf" if page["pdf"] else ".html"
        name = B.slug(urlsplit(url).path)[-60:] or "index"
        dest = FEES / f"{code}-{timestamp}-{name}{suffix}"
        body = fetch_bytes(f"{WAYBACK}/{timestamp}id_/{url}", dest, offline,
                           pause=ARCHIVE_PAUSE, attempts=ARCHIVE_ATTEMPTS,
                           wait=ARCHIVE_WAIT)
        if not body:
            continue
        lines = pdf_lines(dest) if page["pdf"] else text_lines(body)
        if not lines:
            continue
        documents.append({"url": url, "timestamp": timestamp, "lines": lines,
                          "session": stated_session(lines),
                          "links": [] if page["pdf"] else linked_documents(body),
                          "fees": fee_lines(lines) or flat_fee_lines(lines)})

    # A linked document the archive does have is not a gap, whether or not this
    # session's reading happened to reach it, so only the ones the archive never
    # crawled are kept to be explained.
    archived = " ".join(page["url"] for page in pages)
    for document in documents:
        document["links"] = [name for name in document["links"]
                             if name not in archived]
    return documents


def days_apart(timestamp, when):
    """How far an archive timestamp is from a date, in days.

    The date may be a month with no day in it, because that is all some reports
    give; the first of the month is near enough for choosing between two snapshots
    months apart.
    """
    day = f"{when}-01"[:10] if len(when) == 7 else when
    try:
        return abs((date.fromisoformat(day)
                    - date(int(timestamp[:4]), int(timestamp[4:6]),
                           int(timestamp[6:8]))).days)
    except ValueError:
        return 10_000


def choose_session_fee(session, documents, dates):
    """The fee to publish for one school in one session, out of what was read.

    A document that names the session is believed over one that only happens to
    have been archived during it. Among documents of equal standing, the one that
    prices the most of the primary years is the schedule rather than a page that
    mentions a fee in passing, and of those the one archived closest to the visit is
    the one the school was charging when the inspectors came. That last test is
    there for VAT: fees became liable to it on 1 January 2025, and Strathallan's
    schedule went from £6,400 a term to £7,296 in the middle of the session the
    inspectors visited in, so the figure the session opened with is not the figure
    that was being charged. Nothing is carried across sessions.

    The figure published is the highest primary band, the fee for the last year of
    primary, with the lowest and highest kept beside it so that a banded schedule
    can be seen for what it is.
    """
    first, last = session_window(session)
    when = min(dates) if dates else f"{int(session[:4]) + 1}-01-01"
    named = [d for d in documents if d["session"] == session and d["fees"]]
    dated = [d for d in documents if not d["session"] and d["fees"]
             and first <= d["timestamp"][:6] <= last]
    for standing, group in (("names the session", named),
                            ("archived in the session", dated)):
        if not group:
            continue
        document = min(group, key=lambda d: (-len({fee["annual"] for fee in d["fees"]}),
                                             days_apart(d["timestamp"], when),
                                             d["timestamp"]))
        bands = sorted({fee["annual"] for fee in document["fees"]})
        # Where two stages cost the same -- Robert Gordon's charges Primary 3 and
        # Primary 4-7 alike -- the later row is the one to name, because a schedule
        # runs up the school and the last of them is the last year of primary.
        top = max(document["fees"], key=lambda fee: (fee["annual"], fee["at"]))
        return {
            "tuition_fee_annual_gbp": f"{top['annual']:.0f}",
            "fee_stage": top["stage_text"],
            "fee_primary_min_gbp": f"{bands[0]:.0f}",
            "fee_primary_max_gbp": f"{bands[-1]:.0f}",
            "fee_basis": f"{top['how']}; {WHOM.get(top['for_whom'], top['for_whom'])}",
            "vat_treatment": top["vat"],
            "document_session": document["session"],
            "source_url": document["url"],
            "snapshot_date": (f"{document['timestamp'][:4]}-"
                              f"{document['timestamp'][4:6]}-"
                              f"{document['timestamp'][6:8]}"),
            "quote": top["line"],
            "note": (f"{standing}; {len(bands)} "
                     f"band{'' if len(bands) == 1 else 's'} read"),
        }
    return {}


def why_not(session, documents):
    """Why a session has no fee, in terms of what was actually read.

    A blank cell with no explanation beside it is indistinguishable from a school
    that charges nothing, so each unpriced session says which of the four things
    happened: the archive has no fee page for the school, the pages it has state no
    fee, the schedules found belong to other sessions, or a fee was found in a
    document that cannot be tied to this session.
    """
    if not documents:
        return "no fee page for this school in the archive"
    pages = f"{len(documents)} fee page{'' if len(documents) == 1 else 's'} read"
    priced = [document for document in documents if document["fees"]]
    if not priced:
        return f"{pages}, none of them stating a fee{elsewhere(documents)}"
    named = sorted({document["session"] for document in priced
                    if document["session"]})
    if named:
        return (f"{pages}; the schedules found name "
                f"{', '.join(named)}, and a fee is not carried across sessions"
                f"{elsewhere(documents)}")
    return f"{pages} with fees in them, none tied to this session"


def elsewhere(documents):
    """Where a page with no fee on it says the fee is, if it says.

    Fernhill School publishes its schedule as a photograph of a table, and
    Cargilfield's page for 2022-2023 links to a PDF the archive never crawled and
    the school has since taken down. Both leave a fee page with no fee on it, and
    the row is worth more for saying which.
    """
    linked = [name for document in documents for name in document.get("links", [])]
    images = [name for name in linked if IMAGE_RE.search(name)]
    if images:
        return (f"; the schedule is published as an image ({images[0]}), which "
                f"cannot be read as text")
    if linked:
        return f"; the page links to {linked[0]}, which the archive has not kept"
    return ""


def adjust(fee, session, months, base):
    """A fee in the money of the base month, deflated from mid-session.

    January is the middle of a session and so the month a session's fee is dated
    to. The difference between deflating from January and from the month of the
    inspection itself is a few tenths of a percent, and the fee is a figure for
    the whole session rather than for the day of the visit.
    """
    middle = f"{int(session[:4]) + 1}-01"
    if middle not in months:
        middle = max(m for m in months if m <= middle)
    return float(fee) * months[base] / months[middle]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true",
                        help="read only what is already cached")
    parser.add_argument("--school", action="append", default=[],
                        help="limit the run to a SEED code, repeatable")
    args = parser.parse_args()

    FEES.mkdir(parents=True, exist_ok=True)
    schools, _ = B.build_schools()
    wanted = sessions_wanted(schools)
    if args.school:
        wanted = {code: sessions for code, sessions in wanted.items()
                  if code in args.school}
    months, base = cpi_index()
    emails = register_emails()

    print(f"  {len(wanted)} independent schools inspected, "
          f"{sum(len(s) for s in wanted.values())} school-sessions to price")

    rows, priced, without_site, without_document = [], 0, [], []
    for code, sessions in sorted(wanted.items()):
        school = schools[code]
        # A school with no address in either register keeps its rows, because a row
        # that says why it is empty is worth more than a school quietly missing from
        # the sheet.
        sited = bool(school["website"].strip() or emails.get(code))
        documents = read_documents(code, school, sessions, emails,
                                   args.offline) if sited else []
        if not sited:
            without_site.append(school["school_name"])
        for session, dates in sorted(sessions.items()):
            row = {"seed_code": code, "school_name": school["school_name"],
                   "session": session,
                   "inspection_dates": "|".join(sorted(dates)),
                   "price_base_month": base}
            found = choose_session_fee(session, documents, dates)
            row.update(found)
            if found:
                row["tuition_fee_real_gbp"] = (
                    f"{adjust(found['tuition_fee_annual_gbp'], session, months, base):.0f}")
                priced += 1
            else:
                row["note"] = ("neither register gives the school a website or an "
                               "email address, so its site could not be found"
                               if not sited else why_not(session, documents))
                without_document.append(f"{school['school_name']} {session}")
            rows.append({field: row.get(field, "") for field in FIELDS})

    out = INTERIM / "school_fees.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} rows -> {out}")
    print(f"  {priced} school-sessions priced")
    if without_site:
        print(f"  no website in the register: {', '.join(sorted(without_site))}")
    if without_document:
        print(f"  no schedule found for the session: "
              f"{'; '.join(sorted(without_document))}")


if __name__ == "__main__":
    main()

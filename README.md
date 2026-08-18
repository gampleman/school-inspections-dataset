# Primary school inspection results in Scotland

A dataset of every inspection of a Scottish primary school that His Majesty's
Inspectors of Education (HM Inspectors, part of Education Scotland) have published
and still have on their site, with the grades the inspectors gave, the date of the
visit, and what can be established about the school: council-funded or
independent, tuition at the time of the inspection where fees are charged, general
or special, boarding or not, and the year it was founded. Beside the data are the
sheets that make the grades mean something: the inspectorate's own wording for
every level of every scale, every quality indicator, and a timeline of the changes
to how inspections are carried out and reported.

Everything is built from the primary sources by the scripts in `scripts/`. Nothing
is hand-typed except the reference sheets that are transcriptions of framework
documents, and those name the document and page they come from.

## Was this already published?

No. Two records on data.gov.uk look like this dataset and are not: both are
metadata stubs describing inspection reports with no data behind them. Education
Scotland publishes one PDF per inspection through a search interface, and the
Scottish Government's school statistics publish rolls, staffing and attainment but
no inspection results. The Care Inspectorate publishes its own gradings for
nursery classes as data, which is a different scale and a different inspectorate.
So the grades in this dataset were read out of 3,175 PDFs.

## What is in it

`data/out/scottish-primary-school-inspections.xlsx` holds everything, one sheet
each. The same sheets are in `data/processed/` as CSV, and the fee schedules in
`data/interim/school_fees.csv`.

| Sheet | Rows | What it is |
| --- | --- | --- |
| About | | What the dataset is, with the coverage counts computed as the workbook is written |
| Inspections | 1,148 | One row per visit; the grades as columns |
| Schools | 3,873 | One row per school on the register, inspected or not |
| Grades | 9,149 | One row per grade, including indicators too rare to earn a column |
| Tuition fees | 29 | One row per fee-charging school and session, as the school published it |
| Scale | 24 | Every level of every scale, in the inspectorate's words |
| Frameworks | 7 | The documents inspectors grade against |
| Quality indicators | 70 | Every indicator each framework defines |
| Methodology timeline | 14 | Changes to how inspections are done and reported |
| Framework usage | 68 | Which framework the corpus cites, by year |

Every column of every sheet is documented in [docs/columns.md](docs/columns.md) —
what it holds, how full it is, and what is in it — generated from the sheets
themselves so it cannot drift from the data.

The corpus runs from reports published 22 January 2019 to the day it was built.
Nothing was published between 19 November 2019 and 14 December 2021: inspection
stopped for the pandemic and the earlier reports have been taken off the site. Of
the 1,148 visits, 817 carry at least one grade; the rest are visit letters,
progress reports and questionnaires, which the inspectorate publishes without
grades.

## What the grades are

Inspectors grade a school against numbered quality indicators on a six-point
scale, 6 excellent down to 1 unsatisfactory, defined in *How good is our school?*
(4th edition) for the school and in *How good is our early learning and
childcare?* for the nursery class. A primary inspection normally grades four
indicators for the primary stages and, where there is a nursery class, a further
set for it under a different framework, on a scale whose top level is called
"excellent" in both but whose middle levels are worded differently. The Scale
sheet gives both, verbatim; the Inspections sheet keeps them in separate columns
(`primary_stages__…`, `nursery_class__…`) so the two are never averaged together
by accident.

Which framework applies changed twice inside the corpus, which is what the
Methodology timeline sheet is for. Grades from either side of a change are not
strictly comparable, and the sheet says where the joins are.

## How each column was established

| Column | Source |
| --- | --- |
| grades, inspection date, follow-up action, context notes | the report PDFs, parsed |
| school name, local authority, postcode, coordinates, website | HMIE register and the Scottish Government's school contact details |
| sector (council-funded or independent) | HMIE register, confirmed against the Registrar's register of independent schools |
| general or special school | school contact details (centre type, special department) and the Registrar's ASN flag |
| boarding | the Care Inspectorate's register of care services: residential accommodation for pupils must be registered as a school care accommodation service |
| tuition at the time of the inspection | each school's own fee schedule for the session of the visit, from the Internet Archive; the snapshot nearest the visit, because VAT was added to school fees on 1 January 2025 and mid-session schedules were reissued; adjusted with ONS CPI |
| year founded | the government register's record of schools opened since 1972, foundings mentioned in inspection reports, independent schools' history pages, Wikidata — in that order of precedence |
| roll, staffing, class size, ASN, denomination, urban/rural | the Scottish Government's school level summary statistics |

## What is thin, and why

Stated plainly, because a dataset that hides its gaps is worse than one that has
them.

- **Year founded** is the thinnest column: 207 of 3,873 schools, 61 of the 861
  inspected schools that are still on the register. No register records it. A
  sample of 30 council schools' websites found not one that states a founding
  year, so the ~2,800-site crawl that would have been needed was not run;
  English Wikipedia yielded one usable year in 40. What is here is sourced
  school by school, and `year_founded_source` says which source gave it.
- **Boarding** is answered for nearly every school (3,797 of 3,873) because
  registration is compulsory, so a school absent from the Care Inspectorate's
  register of school care accommodation is not boarding. 76 schools are left
  blank rather than answered "no": 24 registered residential services could not
  be tied to a school with confidence, and the schools they might belong to are
  left open instead of being guessed at.
- **Tuition** covers only fee-charging schools, of which 25 were inspected here,
  and 14 of their 29 school-sessions could be priced — 15 of the 29 independent
  visits. Council schools charge no tuition and are blank by definition, not by
  omission. Where a school's schedule for the session of its inspection could not
  be found, the fee is left blank rather than taken from the year before or after,
  and the row says which of four things happened: the Internet Archive has no fee
  page for the school, the pages it has state no figure, the schedules found belong
  to other sessions, or the schedule is published as an image and cannot be read as
  text. Several of the smallest schools publish no figure at all, and Queen Victoria
  School is funded by the Ministry of Defence and asks for a parental contribution
  instead of tuition.
- **13 inspected SEED codes** are not on the current register: those schools have
  closed or merged since, so their sector, kind and boarding are blank.
- **3 published reports are not in the dataset at all.** The inspectorate still
  publishes three 2023 reports on Fountainhall Primary School, Scottish Borders,
  which is no longer on its register of schools, so no page ties those reports to a
  school and nothing gives them a SEED code to be joined on.
  `data/raw/unlisted_reports.csv` is the record of what is being left out and why.
- **34 independent schools' websites** could not be read when founding years were
  being gathered — the address in the register has gone stale or the site refuses
  automated readers.
- **Inspection dates**: 857 visits have a day, 61 only a month, and 230 have no
  visit date at all, because the document does not give one. Every event has a
  publication date.

## What is in this repository

The sheets, the scripts that build them, and the sources they were built from:
`data/raw/` holds the register snapshots, the Care Inspectorate's datastore, the
ONS price index and the framework PDFs as they were downloaded, so a figure can be
traced to a file rather than to a promise about a website. Beside them are the three
lists the pipeline works from — `report_files.csv`, every report the inspectorate
publishes; `schools.csv` and `school_reports.csv`, its register and each school's own
list of reports; and `pdf_manifest.csv`, what was fetched, with a checksum each.

What is not committed is the fetched corpus itself — 3,175 report PDFs and the text
extracted from them, about a gigabyte, none of it ours to republish in bulk. It is
all re-fetchable, and it does not have to be: `data/raw/pdf_manifest.csv` gives the
address of every report, and `data/interim/report_meta.csv` and `evaluations.csv`
carry everything that was read out of them. With those, `05`, `08`, `09` and `10`
rebuild every sheet from a fresh clone without a single network request.

## Running it

```
python scripts/01_harvest_index.py      # the inspectorate's report index
python scripts/02_harvest_schools.py    # its school register and per-school report lists
python scripts/03_download_reports.py   # the PDFs
python scripts/04_parse_reports.py      # grades, dates, context out of the PDFs
python scripts/05_build_dataset.py      # the three data sheets
python scripts/06_enrich_schools.py     # founding years and boarding
python scripts/07_fees.py               # fees by session, and inflation
python scripts/05_build_dataset.py      # again, to take 06 and 07 in
python scripts/08_reference_sheets.py   # the scale, frameworks, indicators, timeline
python scripts/09_workbook.py           # one workbook out of all of it
python scripts/10_columns.py            # the column dictionary, from the sheets
python scripts/11_update.py             # or: all of the above, incrementally
```

`05` is run twice because `06` and `07` gather what the registers do not carry and
`05` is what joins it to the visits. Both take `--offline` and read only what has
already been fetched.

## Keeping it up to date

```
python scripts/11_update.py --dry-run   # what has changed, in eight requests
python scripts/11_update.py             # do it, and write a CHANGELOG entry
```

`data/raw/report_files.csv` is the census: every report file the inspectorate
currently publishes, fetched in eight requests. Compared against
`data/raw/pdf_manifest.csv` it answers both questions an update has to ask — what is
new, what has been taken down — before anything is crawled, and if the answer to
both is nothing then the school register is left alone. When there is something new
the register is re-harvested in full, because a school's own page is the only thing
that ties a report to a school; everything downstream is skipped when it has nothing
to do. [CHANGELOG.md](CHANGELOG.md) records what each run changed.

Two things are recorded rather than acted on, because acting would mean throwing
published information away. Reports the inspectorate has taken down since the first
harvest stay in the dataset, with `data/raw/withdrawn_reports.csv` saying which are
no longer up; reports it publishes that no school on the register lists — so nothing
says which school they belong to — stay out of it, with
`data/raw/unlisted_reports.csv` saying which and why.

The three registers that are published as spreadsheets have to be replaced by hand
when a new edition comes out; the updater checks how old each one is and says so.

Every page and PDF is cached under `data/raw/` and `data/interim/`, so a rebuild
reads the copies and does not depend on a site still being up, and any figure can
be traced to the document it was read from. `scripts/audit_grades.py` checks the
parser against the cached text: it counts every grade word printed inside a grade
table and fails if any is not in the output.

Requires Python 3, `openpyxl`, and `pdftotext` (poppler) on the path.

## Licence and attribution

The code, under `scripts/`, is MIT ([LICENSE](LICENSE)). The data is CC BY 4.0
([LICENSE-data](LICENSE-data)), which also names every source and what it gave.
[CITATION.cff](CITATION.cff) is what to cite.

The public-sector sources — Education Scotland's reports and register, the
Scottish Government's school statistics and register of independent schools, the
Care Inspectorate's register of care services, and ONS price indices — are Open
Government Licence v3.0, which permits reuse with attribution. Wikidata is CC0.
Fee figures are facts taken from schools' own published schedules rather than
copied text; the archived address and date each was read from is in the sheet.
Inspection prose quoted in the notes columns remains Education Scotland's, under
the same licence.

Contains information from Education Scotland, the Scottish Government, the Care
Inspectorate and the Office for National Statistics licensed under the Open
Government Licence v3.0.

"""Thin client for the HMIE 'Find an inspection report' Azure Search endpoint.

The public search page (https://educationinspectorate.gov.scot/inspection-reports/
find-an-inspection-report/) posts a multipart form to an Umbraco surface controller.
Passing ?jsonResults=true returns the indexed document for each hit; omitting it
returns the rendered result list, which is the only place the PDF URL appears.
Both are needed, and they join on the document `name` (== the PDF filename stem).
"""
import re
import subprocess
import tempfile

BASE = "https://educationinspectorate.gov.scot"
SEARCH_PAGE = "/inspection-reports/find-an-inspection-report/"
ENDPOINT = "/Umbraco/AzureSearch/Search/Search"

# data-alias of each FormFields[i] control on the search form
FIELD_INDEX = {
    "view": 0,            # schoolsOrganisations | reports
    "organisationType": 1,
    "fundingType": 2,     # '' | Independent | State Funded | Grant Aided
    "localAuthorityArea": 3,
    "gaelic": 4,
    "nursery": 5,
    "primary": 6,
    "secondary": 7,
    "special": 8,
    "gme": 9,
    "dateFrom": 10,       # dd/mm/yyyy
    "dateTo": 11,
}
BOOL_FIELDS = {"gaelic", "nursery", "primary", "secondary", "special", "gme"}


class HmieSearch:
    def __init__(self):
        self._cookies = tempfile.NamedTemporaryFile(suffix=".txt", delete=False).name
        self._refresh_tokens()

    def _refresh_tokens(self):
        html = subprocess.run(
            ["curl", "-sS", "-c", self._cookies, BASE + SEARCH_PAGE],
            capture_output=True, text=True, check=True).stdout
        self.token = re.search(
            r'name="__RequestVerificationToken" type="hidden" value="([^"]+)"', html).group(1)
        self.ufprt = re.search(r'name="ufprt" type="hidden" value="([^"]+)"', html).group(1)
        self.page_id = re.search(r'id="Id" name="Id" value="(\d+)"', html).group(1)
        self.field_ids = {
            int(m.group(1)): m.group(2)
            for m in re.finditer(
                r'id="FormFields_(\d+)__Id" name="FormFields\[\d+\]\.Id" value="(\d+)"', html)
        }

    def _form(self, page, page_size, term, order, filters):
        values = {i: "" for i in self.field_ids}
        for name in BOOL_FIELDS:
            values[FIELD_INDEX[name]] = "false"
        for name, value in filters.items():
            idx = FIELD_INDEX[name]
            values[idx] = "true" if name in BOOL_FIELDS and value is True else str(value)
        fields = [("Id", self.page_id), ("Page", str(page)), ("SearchTerm", term)]
        for i in sorted(self.field_ids):
            fields += [(f"FormFields[{i}].Id", self.field_ids[i]),
                       (f"FormFields[{i}].Value", values[i]),
                       ("FormFields.Index", str(i))]
        fields += [("OrderAlias", order),
                   ("__RequestVerificationToken", self.token), ("ufprt", self.ufprt)]
        return fields

    def search(self, page=1, page_size=1000, term="", order="relevance",
               as_json=True, **filters):
        """Return the raw response body (JSON text, or rendered result-list HTML)."""
        filters.setdefault("view", "reports")
        url = f"{BASE}{ENDPOINT}?pageSizeOverride={page_size}"
        if as_json:
            url += "&jsonResults=true"
        cmd = ["curl", "-sS", "--retry", "3", "--retry-delay", "2",
               "-b", self._cookies, "-H", "Referer: " + BASE + SEARCH_PAGE, url]
        for key, value in self._form(page, page_size, term, order, filters):
            cmd += ["-F", f"{key}={value}"]
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol
from xml.etree import ElementTree

import httpx
from pydantic import ValidationError

from backend.job_models import Compensation, JobData, RefreshStatus, SourceView, canonical_job_url, safe_job_url
from backend.provider_http import read_json

PAGE_SIZE = 100
MAX_PAGES = 20
MAX_ROWS = 5000
REQUEST_TIMEOUT = 5
_NOT_MODIFIED = object()
MAX_RESPONSE = 6 * 1024 * 1024


@dataclass
class Page:
    jobs: list[tuple[str, JobData]] = field(default_factory=list)
    skipped: int = 0
    complete: bool = False
    unchanged: bool = False
    etag: str | None = None
    modified: str | None = None
    summary_only: bool = False


class SourceFailure(RuntimeError):
    def __init__(self, status: RefreshStatus, retry_after: float = 0) -> None:
        super().__init__(status)
        self.status = status
        self.retry_after = retry_after


class JobSource(Protocol):
    def host(self, source: SourceView) -> str: ...

    def pages(
        self, source: SourceView, client: httpx.AsyncClient,
        before_request: Callable[[str], Awaitable[None]], validators: dict[str, str],
    ) -> AsyncIterator[Page]: ...


class _VisibleText(HTMLParser):
    _BLOCK = ("br", "li", "ul", "ol", "div", "p", "h1", "h2", "h3", "h4", "tr")
    _HIDDEN = ("script", "style", "template")

    def __init__(self) -> None:
        super().__init__()
        self.fragments: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self._HIDDEN:
            self.hidden.append(tag)
        elif tag in self._BLOCK and not self.hidden:
            self.fragments.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self._BLOCK:
            self.fragments.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.fragments.append(data)


def _text(value: object, limit: int = 240) -> str | None:
    return (" ".join(value.split())[:limit] or None) if isinstance(value, str) else None


def _description(plain: object, html: object = None) -> str | None:
    if isinstance(plain, str) and plain.strip():
        return plain.strip()[:24000]
    if not isinstance(html, str):
        return None
    parser = _VisibleText()
    try:
        parser.feed(unescape(unescape(html[:100000])))
        parser.close()
    except (AssertionError, ValueError):
        return None
    return ("\n".join(line.strip() for line in "".join(parser.fragments).splitlines() if line.strip())[:24000] or None)


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _locations(*values) -> list[str]:
    return list(dict.fromkeys(text for value in values if (text := _text(value))))[:24]


def _workplace(value: object) -> str | None:
    return {"onsite": "on_site", "remote": "remote", "hybrid": "hybrid"}.get(
        str(value).lower().replace("-", "").replace("_", "")
    )


def _date(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 45:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def _pay(data: dict, summary: object = None, *, ashby: bool = False) -> Compensation | None:
    details = {
        "minimum": _amount(data.get("minValue" if ashby else "min")),
        "maximum": _amount(data.get("maxValue" if ashby else "max")),
        "currency": _text(data.get("currencyCode" if ashby else "currency")),
        "interval": _text(data.get("interval")),
        "summary": _text(summary, 600),
    }
    try:
        return Compensation.model_validate(details)
    except ValidationError:
        return Compensation(summary=details["summary"]) if details["summary"] else None


def _amount(value: object) -> int | float | None:
    return value if type(value) in (int, float) and 0 <= value <= 10**12 else None


def _greenhouse(item: dict, source: SourceView) -> tuple[str, JobData] | None:
    if "internal_job_id" in item and item["internal_job_id"] is None:
        return None
    if type(item.get("id")) is not int or item["id"] <= 0:
        raise ValueError
    metadata = {
        str(entry.get("name", "")).strip().casefold(): entry.get("value")
        for entry in map(_object, _list(item.get("metadata")))
    }
    url = safe_job_url(item.get("absolute_url")) if isinstance(item.get("absolute_url"), str) else None
    sponsorship = _text(metadata.get("visa sponsorship"))
    return str(item["id"]), JobData(
        company=source.company, title=_text(item.get("title")), description=_description(None, item.get("content")),
        locations=_locations(_object(item.get("location")).get("name")),
        posting_url=url, application_url=url, posting_date=_date(item.get("first_published")),
        deadline=_date(item.get("application_deadline")),
        employment_type=_text(metadata.get("employment type")),
        eligibility=_text(metadata.get("eligibility"), 600),
        work_authorization=_text(metadata.get("work authorization"), 600),
        sponsorship={"yes": "offered", "no": "not_offered"}.get(sponsorship.casefold() if sponsorship else ""),
        compensation=_pay({}, metadata.get("salary range")),
    )


def _lever(item: dict, source: SourceView) -> tuple[str, JobData]:
    key = item.get("id")
    if not isinstance(key, str) or not key.strip() or len(key) > 120 or any(ord(char) < 33 for char in key):
        raise ValueError
    categories = _object(item.get("categories"))
    sections = [_description(item.get("descriptionPlain"), item.get("description"))]
    for entry in map(_object, _list(item.get("lists"))[:64]):
        sections.extend((_text(entry.get("text")), _description(None, entry.get("content"))))
    sections.append(_description(item.get("additionalPlain"), item.get("additional")))
    return key, JobData(
        title=_text(item.get("text")), company=source.company,
        description="\n\n".join(section for section in sections if section)[:24000] or None,
        locations=_locations(categories.get("location"), *_list(categories.get("allLocations"))[:24]),
        employment_type=_text(categories.get("commitment")), workplace_type=_workplace(item.get("workplaceType")),
        compensation=_pay(_object(item.get("salaryRange")), item.get("salaryDescriptionPlain")),
        posting_url=safe_job_url(item["hostedUrl"]) if isinstance(item.get("hostedUrl"), str) else None,
        application_url=safe_job_url(item["applyUrl"]) if isinstance(item.get("applyUrl"), str) else None,
    )


def _ashby(item: dict, source: SourceView) -> tuple[str, JobData] | None:
    listed = item.get("isListed")
    if listed is False:
        return None
    if listed is not True:
        raise ValueError
    url = safe_job_url(item["jobUrl"]) if isinstance(item.get("jobUrl"), str) else None
    key = canonical_job_url(url)
    if key is None:
        raise ValueError
    compensation = _object(item.get("compensation"))
    salary = [
        component for component in map(_object, _list(compensation.get("summaryComponents")))
        if component.get("compensationType") == "Salary"
    ]
    return key, JobData(
        title=_text(item.get("title")), company=source.company,
        description=_description(item.get("descriptionPlain"), item.get("descriptionHtml")),
        locations=_locations(item.get("location"), *(value.get("location") for value in map(_object, _list(item.get("secondaryLocations"))[:24]))),
        workplace_type=_workplace(item.get("workplaceType")), employment_type=_text(item.get("employmentType")),
        compensation=_pay(
            salary[0] if len(salary) == 1 else {},
            compensation.get("scrapeableCompensationSalarySummary") or compensation.get("compensationTierSummary"),
            ashby=True,
        ),
        posting_date=_date(item.get("publishedAt")), posting_url=url,
        application_url=safe_job_url(item["applyUrl"]) if isinstance(item.get("applyUrl"), str) else None,
    )


def _normalize(items: list, source: SourceView, normalizer) -> Page:
    page = Page(skipped=max(0, len(items) - MAX_ROWS))
    identifiers = set()
    for item in items[:MAX_ROWS]:
        try:
            if not isinstance(item, dict):
                raise ValueError
            result = normalizer(item, source)
            if result is None:
                continue
            if result[0] in identifiers:
                raise ValueError
            identifiers.add(result[0])
            page.jobs.append(result)
        except (ValidationError, ValueError):
            page.skipped += 1
    return page


def _retry_seconds(value: str | None) -> float:
    if value and len(value) < 100:
        if value.isascii() and value.isdecimal():
            return min(253402214400 - datetime.now(UTC).timestamp(), max(1, int(value)))
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is not None:
                return max(1, (parsed - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return 60


async def _get(client, before_request, host, path, *, params=None, validators=None, accept=None, xml=False):
    await before_request(host)
    try:
        headers = dict(validators or {})
        if accept:
            headers["Accept"] = accept
        async with client.stream("GET", f"https://{host}{path}", params=params, headers=headers) as response:
            status = response.status_code
            if status == 304 and validators:
                return _NOT_MODIFIED, response.headers
            if status == 429:
                raise SourceFailure("rate_limited", _retry_seconds(response.headers.get("retry-after")))
            if status == 403 and host == "api.github.com":
                retry = response.headers.get("retry-after")
                if retry:
                    raise SourceFailure("rate_limited", _retry_seconds(retry))
                if response.headers.get("x-ratelimit-remaining") == "0":
                    reset = response.headers.get("x-ratelimit-reset", "")
                    wait = max(60, int(reset) - datetime.now(UTC).timestamp()) if reset.isascii() and reset.isdecimal() and len(reset) <= 10 else 60
                    raise SourceFailure("rate_limited", wait)
            if status in (401, 403, 451):
                retry = response.headers.get("retry-after")
                raise SourceFailure("restricted", _retry_seconds(retry) if retry else 0)
            if status == 503 and response.headers.get("retry-after"):
                raise SourceFailure("unavailable", _retry_seconds(response.headers["retry-after"]))
            if status != 200:
                raise SourceFailure("unavailable")
            if xml:
                data = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=16_384):
                    if len(data) + len(chunk) > 512 * 1024:
                        raise SourceFailure("invalid")
                    data.extend(chunk)
                try:
                    markup = data.decode("utf-8")
                    if "<!" in markup:
                        raise ValueError
                    return ElementTree.fromstring(markup), response.headers
                except (ValueError, ElementTree.ParseError):
                    raise SourceFailure("invalid") from None
            return await read_json(response, MAX_RESPONSE), response.headers
    except httpx.TimeoutException:
        raise SourceFailure("timeout") from None
    except httpx.RequestError:
        raise SourceFailure("unavailable") from None


def _validator(value: str | None) -> str | None:
    return value if value and len(value) <= 256 and value.isascii() and all(32 <= ord(c) < 127 for c in value) else None


class SnapshotBoard:
    def __init__(self, provider: str) -> None:
        self.provider = provider

    def host(self, source: SourceView) -> str:
        return "boards-api.greenhouse.io" if self.provider == "greenhouse" else "api.ashbyhq.com"

    async def pages(self, source, client, before_request, validators):
        greenhouse = self.provider == "greenhouse"
        path = f"/v1/boards/{source.board}/jobs" if greenhouse else f"/posting-api/job-board/{source.board}"
        params = {"content": "true"} if greenhouse else {"includeCompensation": "true"}
        payload, headers = await _get(client, before_request, self.host(source), path, params=params, validators=validators)
        if payload is _NOT_MODIFIED:
            yield Page(unchanged=True)
            return
        summary_only = greenhouse and payload is None
        if summary_only:
            payload, headers = await _get(client, before_request, self.host(source), path)
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise SourceFailure("invalid")
        items = payload["jobs"]
        page = _normalize(items, source, _greenhouse if greenhouse else _ashby)
        if greenhouse:
            total = _object(payload.get("meta")).get("total")
            expected = type(total) is int and total == len(items)
        else:
            expected = payload.get("apiVersion") == "1"
        page.complete = expected and not page.skipped and not summary_only
        page.summary_only = summary_only
        page.etag = _validator(headers.get("etag"))
        page.modified = _validator(headers.get("last-modified"))
        yield page


class LeverBoard:
    def host(self, source: SourceView) -> str:
        return "api.eu.lever.co" if source.region == "eu" else "api.lever.co"

    async def pages(self, source, client, before_request, validators):
        seen = set()
        for index in range(MAX_PAGES):
            items, _ = await _get(client, before_request, self.host(source), f"/v0/postings/{source.board}", params={
                "mode": "json", "skip": index * PAGE_SIZE, "limit": PAGE_SIZE,
            })
            if not isinstance(items, list) or len(items) > PAGE_SIZE:
                raise SourceFailure("invalid")
            page = _normalize(items, source, _lever)
            current = {key for key, _ in page.jobs}
            if seen.intersection(current):
                # Offset feeds can move while paging. Keep the earlier reads and leave listings open.
                raise SourceFailure("invalid")
            seen.update(current)
            page.complete = len(items) < PAGE_SIZE
            yield page
            if page.complete:
                break


def _smartrecruiters(item: dict, source: SourceView) -> tuple[str, JobData] | None:
    if item.get("visibility") not in (None, "PUBLIC"):
        return None
    key = item.get("id")
    company = _object(item.get("company")).get("identifier")
    title = _text(item.get("name"))
    if (not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 32
            or not isinstance(company, str) or company.casefold() != source.board.casefold() or not title):
        raise ValueError
    location = _object(item.get("location"))
    url = f"https://jobs.smartrecruiters.com/{source.board}/{key}"
    return key, JobData(
        title=title, company=source.company, posting_url=url,
        locations=_locations(location.get("fullLocation") or location.get("city")),
        workplace_type="remote" if location.get("remote") is True else "hybrid" if location.get("hybrid") is True else None,
        employment_type=_text(_object(item.get("typeOfEmployment")).get("label")),
        posting_date=_date(item.get("releasedDate")), deadline=_date(item.get("unpublishOn")),
    )


class SmartRecruitersBoard:
    def host(self, source: SourceView) -> str:
        return "api.smartrecruiters.com"

    async def pages(self, source, client, before_request, validators):
        seen = set()
        total = None
        for index in range(MAX_PAGES):
            offset = index * PAGE_SIZE
            payload, _ = await _get(client, before_request, self.host(source), f"/v1/companies/{source.board}/postings",
                                    params={"limit": PAGE_SIZE, "offset": offset})
            items = _object(payload).get("content")
            count = _object(payload).get("totalFound")
            if (not isinstance(items, list) or type(count) is not int or count < 0
                    or payload.get("offset") != offset or len(items) != min(PAGE_SIZE, max(0, count - offset))
                    or (total is not None and total != count)):
                raise SourceFailure("invalid")
            total = count
            page = _normalize(items, source, _smartrecruiters)
            current = {key for key, _ in page.jobs}
            if seen.intersection(current):
                raise SourceFailure("invalid")
            seen.update(current)
            page.complete = offset + len(items) >= count
            yield page
            if page.complete:
                break


def _internship(item: dict, source: SourceView) -> tuple[str, JobData] | None:
    if item.get("active") is False or item.get("is_visible") is False:
        return None
    key = _text(item.get("id"), 120)
    title = _text(item.get("title"))
    company = _text(item.get("company_name"))
    raw_url = item.get("url")
    url = safe_job_url(raw_url) if isinstance(raw_url, str) else None
    if item.get("active") is not True or item.get("is_visible") is not True or not all((key, title, company, url)):
        raise ValueError
    stamp = item.get("date_posted")
    posted = datetime.fromtimestamp(stamp, UTC) if type(stamp) is int and 0 < stamp < 4_102_444_800 else None
    return key, JobData(
        company=company, title=title, posting_url=url, employment_type="Internship",
        locations=_locations(*_list(item.get("locations"))[:24]), posting_date=posted,
        sponsorship={"Offers Sponsorship": "offered", "Does Not Offer Sponsorship": "not_offered"}.get(
            _text(item.get("sponsorship"))
        ),
    )


class GitHubInternships:
    def host(self, source: SourceView) -> str:
        return "api.github.com"

    async def pages(self, source, client, before_request, validators):
        owner, repository, ref = source.board.split("/")
        payload, headers = await _get(client, before_request, self.host(source),
                                      f"/repos/{owner}/{repository}/contents/.github/scripts/listings.json",
                                      params={"ref": ref}, validators=validators, accept="application/vnd.github.raw+json")
        if payload is _NOT_MODIFIED:
            yield Page(unchanged=True)
            return
        if not isinstance(payload, list) or len(payload) > 30_000:
            raise SourceFailure("invalid")
        # Archived entries are kept upstream, but only current, visible entries are imported.
        items = [item for item in payload if not isinstance(item, dict)
                 or (item.get("active") is not False and item.get("is_visible") is not False)]
        page = _normalize(items, source, _internship)
        page.complete = not page.skipped
        page.etag = _validator(headers.get("etag"))
        page.modified = _validator(headers.get("last-modified"))
        yield page


CAREER_FEEDS = {"duke-libraries": ("library.duke.edu", "/all-jobs-rss-feed")}


class CareerRSS:
    def host(self, source: SourceView) -> str:
        return CAREER_FEEDS[source.board][0]

    async def pages(self, source, client, before_request, validators):
        host, path = CAREER_FEEDS[source.board]
        payload, headers = await _get(client, before_request, host, path, xml=True, validators=validators,
                                      accept="application/rss+xml, application/xml")
        if payload is _NOT_MODIFIED:
            yield Page(unchanged=True)
            return
        channel = payload.find("channel") if payload.tag == "rss" else None
        if channel is None or not channel.findtext("title") or not channel.findtext("link"):
            raise SourceFailure("invalid")
        items = [{"title": item.findtext("title"), "link": item.findtext("link"),
                  "description": item.findtext("description")} for item in channel.findall("item")]

        def normalize(item, source):
            url = safe_job_url(item["link"])
            title = _text(item["title"])
            if not url or not title:
                raise ValueError
            return canonical_job_url(url), JobData(title=title, company=source.company, posting_url=url,
                                                   description=_description(None, item["description"]))

        page = _normalize(items, source, normalize)
        page.complete = not page.skipped
        page.etag = _validator(headers.get("etag"))
        page.modified = _validator(headers.get("last-modified"))
        yield page


SOURCES: dict[str, JobSource] = {
    "greenhouse": SnapshotBoard("greenhouse"), "lever": LeverBoard(), "ashby": SnapshotBoard("ashby"),
    "smartrecruiters": SmartRecruitersBoard(), "github": GitHubInternships(), "career_rss": CareerRSS(),
}

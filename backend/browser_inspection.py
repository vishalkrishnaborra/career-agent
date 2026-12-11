from __future__ import annotations

import asyncio
import http.client
import ipaddress
import json
import re
import shutil
import socket
import ssl
from contextlib import suppress
from datetime import UTC, datetime
from hashlib import sha256
from threading import Timer
from time import monotonic
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from uuid import UUID, uuid4

from lxml import etree, html
from playwright.async_api import Error as PlaywrightError, async_playwright
from pydantic import Field, StrictBool

from backend.application_answers import manual_question
from backend.applications import application_link
from backend.browser_fill import fill_preview
from backend.browser_compatibility import dynamic_allowed, normalize_controls, render_public_form
from backend.execution import AuditEvent
from backend.job_models import safe_job_url
from backend.resume_templates import TemplateError, VersionGuard
from backend.vault import VaultError

AGENT = "FRIDAY-Form-Inspection"
LIMIT = 2_000_000
MANUAL_HOSTS = ("linkedin.com", "indeed.com", "glassdoor.com", "wellfound.com", "joinhandshake.com", "naukri.com", "simplify.jobs")
PLATFORMS = {
    "boards.greenhouse.io": ("greenhouse", "#application_form, #application-form"),
    "job-boards.greenhouse.io": ("greenhouse", "#application_form, #application-form"),
    "jobs.lever.co": ("lever", ".application-form, .application-page"),
    "jobs.eu.lever.co": ("lever", ".application-form, .application-page"),
    "jobs.ashbyhq.com": ("ashby", "[data-testid=application-form]"),
}
TAGS = frozenset(("main section article header div span p h1 h2 h3 h4 ul ol li form label input select option "
                  "optgroup textarea fieldset legend button progress table thead tbody tr th td strong em br details summary").split())
ATTRS = frozenset(("id class for name role type placeholder autocomplete required disabled hidden inert multiple "
                   "aria-label aria-labelledby aria-describedby aria-required aria-hidden aria-disabled aria-valuemax "
                   "data-testid data-step readonly accept maxlength minlength min max step label").split())
CONTROLS = ("input,select,textarea,[role=textbox],[role=combobox],[role=listbox],"
            "[role=radio],[role=checkbox]")


class BrowserTarget(VersionGuard):
    expected_link: str = Field(max_length=2048)


class BrowserStart(BrowserTarget):
    permitted: StrictBool
    dynamic: StrictBool = False


class BrowserHandoff(BrowserTarget):
    authorized: StrictBool = False


class InspectionBlocked(Exception):
    pass


def inspection_url(value):
    url = safe_job_url(value)
    if not url or not url.isascii():
        raise InspectionBlocked("invalid_link")
    host = urlsplit(url).hostname
    if any(host == root or host.endswith("." + root) for root in MANUAL_HOSTS):
        raise InspectionBlocked("manual_only")
    return url


def public_address(host):
    addresses = sorted({result[4][0] for result in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
    ips = [ipaddress.ip_address(item) for item in addresses]
    if not ips or any(not item.is_global or item.is_multicast or
                      (item.version == 6 and (item.sixtofour or item.teredo or item.ipv4_mapped
                                              or item in ipaddress.ip_network("64:ff9b::/96")))
                      for item in ips):
        raise InspectionBlocked("restricted_network")
    return addresses[0]


def pinned_request(host, address, path, deadline, *, body=None, content_type=None, permit=None, request_id=None,
                   with_policy=False, native=False):
    context = ssl.create_default_context()
    with socket.create_connection((address, 443), timeout=max(.1, deadline - monotonic())) as connection:
        with context.wrap_socket(connection, server_hostname=host) as secured:
            def interrupt():
                try:
                    secured.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = Timer(max(0, deadline - monotonic()), interrupt)
            timer.daemon = True
            timer.start()
            try:
                headers = f"Host: {host}\r\nUser-Agent: {AGENT}\r\nConnection: close\r\n"
                if body is None:
                    headers += "Accept: text/html, text/plain\r\n"
                else:
                    accept = "text/html" if native else "application/json"
                    headers += (f"Accept: {accept}\r\nContent-Type: {content_type}\r\n"
                                f"Content-Length: {len(body)}\r\nIdempotency-Key: {request_id}\r\n")
                method = "GET" if body is None else "POST"
                if permit:
                    permit()
                secured.sendall(f"{method} {path} HTTP/1.1\r\n{headers}\r\n".encode("ascii"))
                if body is not None:
                    secured.sendall(body)
                with http.client.HTTPResponse(secured) as response:
                    response.begin()
                    mime = response.headers.get_content_type()
                    if body is None:
                        accepted = response.status == 200 and mime in ("text/html", "text/plain")
                    else:
                        accepted = (response.status in (200, 201) and mime == "text/html") if native else (
                            response.status in (201, 422) and mime == "application/json")
                    if not accepted:
                        return (response.status, mime, b"", []) if with_policy else (response.status, mime, b"")
                    limit = LIMIT if body is None or native else 4096
                    payload = response.read(limit + 1)
                    if monotonic() >= deadline:
                        raise TimeoutError
                    if len(payload) > limit:
                        raise InspectionBlocked("unsupported")
                    if with_policy:
                        return response.status, mime, payload, response.headers.get_all("Content-Security-Policy", [])
                    return response.status, mime, payload
            finally:
                timer.cancel()


def _get(host, address, path, deadline):
    return pinned_request(host, address, path, deadline)


def permitted_destination(url, permit, deadline):
    parts = urlsplit(inspection_url(url))
    address = public_address(parts.hostname)
    permit()
    status, mime, body = _get(parts.hostname, address, "/robots.txt", deadline)
    if status == 200 and mime == "text/plain":
        robots = RobotFileParser()
        lines = body.decode("utf-8-sig", errors="replace").splitlines()
        # Python's robots parser does not support all wildcard and end-anchor rules.
        if any(re.match(r"\s*disallow\s*:", line, re.I) and re.search(r"[*$]", line.split("#", 1)[0])
               for line in lines):
            raise InspectionBlocked("manual_only")
        robots.parse(lines)
        if (not robots.can_fetch(AGENT, url) or robots.crawl_delay(AGENT)
                or robots.request_rate(AGENT)):
            raise InspectionBlocked("manual_only")
    elif status not in (404, 410):
        raise InspectionBlocked("manual_only")
    return parts, address


def fetch_application(url, permit, *, with_policy=False):
    deadline = monotonic() + 12
    parts, address = permitted_destination(url, permit, deadline)
    permit()
    path = parts.path + ("?" + parts.query if parts.query else "")
    result = (pinned_request(parts.hostname, address, path, deadline, with_policy=True)
              if with_policy else _get(parts.hostname, address, path, deadline))
    status, mime, body = result[:3]
    if status != 200:
        raise InspectionBlocked({401: "login", 403: "restricted", 404: "expired", 410: "expired",
                                 429: "restricted", 451: "restricted"}.get(status, "manual_navigation" if 300 <= status < 400 else "unavailable"))
    if mime != "text/html" or not body:
        raise InspectionBlocked("unsupported")
    return (body, result[3]) if with_policy else body


def check_captcha(root):
    if (root.xpath('//iframe[contains(@src,"captcha")] | //*[@id="challenge-form"] | //*[@data-sitekey]')
            or re.search(r"verify (?:that )?you are human|complete the captcha|just a moment\.\.\.",
                         " ".join(root.xpath("//title/text() | //h1/text()")), re.I)):
        raise InspectionBlocked("captcha")


def snapshot(source):
    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    check_captcha(root)
    normalize_controls(root)
    for node in root.xpath("//comment() | //script | //style | //iframe | //svg | //template | //noscript | //object"):
        node.drop_tree()
    body = root.find("body")
    if body is None:
        raise InspectionBlocked("unsupported")
    for node in list(body.iter()):
        if not isinstance(node.tag, str):
            continue
        if node.tag not in TAGS and node is not body:
            node.drop_tag()
            continue
        custom_validation = "pattern" in node.attrib
        for attr in list(node.attrib):
            if attr not in ATTRS:
                if attr == "style" and re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", node.attrib[attr], re.I):
                    node.set("hidden", "")
                del node.attrib[attr]
        if custom_validation:
            node.set("data-friday-pattern", "")
        if node.tag == "textarea":
            for child in list(node):
                node.remove(child)
            node.text = None
    return html.tostring(body, encoding="unicode")


async def inspect_fields(page, selector):
    fields = await page.locator(CONTROLS).evaluate_all(r"""(nodes, selector) => {
        const scope = selector && document.querySelector(selector)
        const visible = node => !node.closest('[hidden],[inert],[aria-hidden=true]') && node.getClientRects().length
        const form = 'form,[role=form],fieldset'
        const hasForms = nodes.some(node => visible(node) && node.closest(form))
        const clean = text => (text || '').replace(/\s+/g, ' ').trim().slice(0, 400)
        const labelText = item => {
            if (!item) return ''
            const copy = item.cloneNode(true)
            for (const control of copy.querySelectorAll('input,select,textarea,button,[hidden],[aria-hidden=true]')) control.remove()
            return copy.textContent
        }
        const grouped = new Map()
        const fields = []
        for (const [index, node] of nodes.slice(0, 300).entries()) {
            if (!visible(node) || node.matches(':disabled,[aria-disabled=true]') || (scope && !scope.contains(node))) continue
            const role = node.getAttribute('role')
            const type = ['textbox','combobox','listbox','radio','checkbox'].includes(role)
                ? role : node.type || node.tagName.toLowerCase()
            if (!['text','email','tel','url','number','date','file','radio','checkbox','textarea','textbox',
                  'select-one','select-multiple','combobox','listbox','search'].includes(type)) continue
            if (!scope && !node.closest(hasForms ? form : 'main')) continue
            const refs = (node.getAttribute('aria-labelledby') || '').split(/\s+/)
            const named = refs.map(id => document.getElementById(id)?.textContent).filter(Boolean).join(' ')
            const labels = [...(node.labels || [])].map(labelText).join(' ')
            const group = node.closest('fieldset,[role=radiogroup],[role=group]')
            const legend = group?.querySelector('legend')
            const context = clean(legend?.textContent || group?.getAttribute('aria-label'))
            const label = clean(named || node.getAttribute('aria-label') || labels ||
                  labelText(node.parentElement.querySelector(':scope > label')) ||
                  node.placeholder || node.name)
            const required = node.required || node.getAttribute('aria-required') === 'true' || /\*$/.test(label)
            node.setAttribute('data-friday-control', String(index))
            const item = {label: (type === 'radio' && context) || label, context, type, required,
                          control: index, name: node.name || '', explicit: Boolean(named || node.getAttribute('aria-label') || labels || context),
                          custom_validation: node.hasAttribute('data-friday-pattern'),
                          autocomplete: node.getAttribute('autocomplete') || '', members: [{index, label}]}
            const groupKey = node.name && group && type === 'radio' && context ? node.name : null
            if (groupKey) {
                if (!grouped.has(group)) grouped.set(group, new Map())
                const radios = grouped.get(group)
                if (radios.has(groupKey)) {
                    const prior = radios.get(groupKey)
                    prior.required ||= required
                    prior.members.push({index, label})
                    continue
                }
                radios.set(groupKey, item)
            }
            fields.push(item)
        }
        return fields.slice(0, 100)
    }""", selector)
    steps = await page.locator("body").evaluate(r"""body => !!body.querySelector('[data-step],progress,[role=progressbar]') ||
        /\bstep\s+\d+\s+(?:of|\/)\s+\d+\b/i.test(body.innerText) ||
        [...body.querySelectorAll('button')].some(node => /^(next|continue|next step)$/i.test(node.innerText.trim()))""")
    return fields, steps


_NAMES = {
    "first name": "full_name", "last name": "full_name", "given name": "full_name", "surname": "full_name",
    "full name": "full_name", "legal name": "full_name", "name": "full_name", "preferred name": "preferred_name",
    "email": "email", "email address": "email", "phone": "phone", "phone number": "phone",
    "country of residence": "country_of_residence", "residential address": "address", "street address": "address",
    "education": "education", "school": "education", "university": "education", "degree": "education",
    "graduation date": "education", "experience": "experience", "employer": "experience",
    "linkedin": "links", "linkedin profile": "links", "linkedin url": "links",
    "github": "links", "github link": "links", "github url": "links",
    "portfolio": "links", "portfolio url": "links", "website": "links",
}
_AUTOCOMPLETE = {"given-name": "full_name", "family-name": "full_name", "name": "full_name",
                 "email": "email", "tel": "phone", "street-address": "address"}


def map_field(field):
    label = field["label"].lower().strip(" *?:")
    if field["type"] == "file":
        return "document", None
    if re.search(r"\b(agree\w*|consent|waive\w*|attest\w*|certify|signature|terms|privacy)\b", label):
        return "manual", None
    if re.search(r"\bsponsor\w*\b", label):
        return "standard", "sponsorship"
    if re.search(r"\b(?:work authori[sz]\w*|authori[sz]\w* to work|right to work)\b", label):
        return "standard", "work_authorization"
    tokens = field["autocomplete"].split()
    standard = _NAMES.get(label) or (_AUTOCOMPLETE.get(tokens[-1]) if tokens else None)
    if standard:
        return "standard", standard
    if manual_question(label) or not label:
        return "manual", None
    return "screening", None


async def recognize(page, url, source, *, reveal_steps=False):
    content = snapshot(source).replace("<body", "<body data-friday-preview", 1)
    await page.set_content("<!doctype html><meta charset=utf-8><meta http-equiv=Content-Security-Policy "
                           """content="default-src 'none'; form-action 'none'; base-uri 'none'">"""
                           "<title>FRIDAY read-only application preview</title>" + content, timeout=5000)
    body = page.locator("body[data-friday-preview]")
    await body.wait_for(state="attached", timeout=5000)
    text = (await body.inner_text(timeout=5000))[:100_000]
    for code, pattern in {
        "captcha": r"verify (?:that )?you are human|complete the captcha|just a moment\.\.\.",
        "mfa": r"two.factor authentication|multi.factor authentication|enter (?:the|your) verification code",
        "restricted": r"access denied|request blocked|too many requests",
        "expired": r"no longer accepting applications|(?:job|position|listing) (?:has expired|is no longer available|is closed)",
        "login": r"(?:sign in|log in) to (?:continue|apply)",
    }.items():
        if re.search(pattern, text, re.I):
            raise InspectionBlocked(code)
    if await page.locator("input[autocomplete=one-time-code]:visible").count():
        raise InspectionBlocked("mfa")
    if await page.locator("input[type=password]:visible").count():
        raise InspectionBlocked("login")
    step_count = 0
    if reveal_steps:
        await page.locator("form details").evaluate_all(
            "nodes => { for (const node of nodes.slice(0, 10)) if (!node.hidden) node.open = true }")
        step_count = await page.locator("form [data-step]").evaluate_all(r"""nodes => {
            const steps = nodes.filter(node => /^\d{1,2}$/.test(node.dataset.step))
            const keys = steps.map(node => Number(node.dataset.step)).sort((a,b) => a-b)
            if (keys.length < 2 || keys.length > 10 || !keys.every((key, i) => key === i+1) ||
                !steps.every(node => node.closest('form') === steps[0].closest('form'))) return 0
            for (const node of steps) {
                node.hidden = false
                node.removeAttribute('aria-hidden')
                node.prepend(Object.assign(document.createElement('h2'), {textContent: 'Step ' + node.dataset.step}))
            }
            return steps.length
        }""")
    platform, selector = PLATFORMS.get(urlsplit(url).hostname, ("generic", ""))
    fields, steps = await inspect_fields(page, selector)
    if not fields and await body.locator(CONTROLS).count():
        # Chromium can return an empty visibility snapshot just after replacing the document.
        await asyncio.sleep(0.05)
        fields, steps = await inspect_fields(page, selector)
    if not fields:
        raise InspectionBlocked("unsupported")
    return {"platform": platform, "multi_step": steps, "fields": fields, "step_count": step_count}


async def open_offline_preview(runtime, url, source, permit, *, headless=False):
    for attempt in range(2):
        permit()
        browser = None
        ready = False
        try:
            browser = await runtime.chromium.launch(
                executable_path=shutil.which("chromium"), headless=headless, chromium_sandbox=True, timeout=7000,
                args=["--proxy-server=http://127.0.0.1:1", "--proxy-bypass-list=<-loopback>"],
            )
            context = await browser.new_context(offline=True, service_workers="block",
                                                java_script_enabled=False, accept_downloads=False)
            await context.route("**/*", lambda route: route.abort())
            page = await context.new_page()
            report = await recognize(page, url, source)
            await page.locator("body").evaluate("body => { body.inert = true }")
            ready = True
            return browser, page, report
        except PlaywrightError:
            if attempt:
                raise
        finally:
            if browser and not ready:
                with suppress(PlaywrightError):
                    await browser.close()
        # The source is already fetched. Retry only sandboxed, offline preview setup.
        await asyncio.sleep(.15)


class BrowserSessions:
    def __init__(self, applications, supervisor):
        self.applications = applications
        self.supervisor = supervisor
        self.task = None
        self.current = None
        self.report = None
        self.preview = None
        self.fill_scope = None
        self.live_fields = None
        self.rendered_source = False
        self.fill_lock = asyncio.Lock()

    def permitted(self):
        policy, stopped = self.supervisor.policy()
        if stopped or not policy.allow_workspace_reads:
            raise InspectionBlocked("policy_blocked")

    def recover(self):
        with self.applications._db(write=True) as db:
            db.execute("UPDATE browser_inspections SET status='interrupted', updated=? "
                       "WHERE status IN ('starting','inspecting','preview','filled_preview')", (self._now(),))

    @staticmethod
    def _now():
        return datetime.now(UTC).isoformat()

    def _update(self, session, status):
        with self.applications._db(write=True) as db:
            db.execute("UPDATE browser_inspections SET status=?, updated=? WHERE id=?",
                       (status, self._now(), session))

    def inspect(self, application):
        with self.applications._db() as db:
            self.applications._application(db, application)
            row = db.execute("SELECT * FROM browser_inspections WHERE application_id=?", (str(application),)).fetchone()
        if not row:
            return None
        return {**dict(row), "report": self.report if row["id"] == self.current else None}

    def _check_target(self, application, version, url):
        self.permitted()
        with self.applications._db() as db:
            if self._target(db, application, version) != url:
                raise InspectionBlocked("listing_changed")

    @staticmethod
    def _public_report(report):
        internal = {"control", "members", "autocomplete", "explicit", "document_kind", "custom_validation", "name"}
        return {**report, "fields": [{key: value for key, value in field.items() if key not in internal}
                                    for field in report["fields"]]}

    async def fill(self, application, session, command):
        async with self.fill_lock:
            if not self.preview or self.current != str(session):
                raise TemplateError(409, "Start a current browser inspection before preparing the filled preview.")
            owner, version, url, previous_page, source = self.preview
            if (owner, version, url) != (application, command.expected_version, command.expected_link):
                raise TemplateError(409, "The browser inspection no longer matches the selected application.")
            page = None
            try:
                async with asyncio.timeout(20):
                    self._check_target(application, version, url)
                    page = await previous_page.context.new_page()
                    report = await recognize(page, url, source, reveal_steps=True)
                    for field in report["fields"]:
                        field["mapping"], field["standard"] = map_field(field)
                    values = await asyncio.to_thread(self.applications.map_browser_fields, application, version,
                                                     report["fields"], resolve_values=True)
                    self._check_target(application, version, url)
                    documents = {}

                    async def document(kind):
                        self._check_target(application, version, url)
                        status, data = await asyncio.to_thread(self.applications.browser_document, application, version, kind)
                        self._check_target(application, version, url)
                        if data:
                            documents[kind] = sha256(data).digest()
                        return status, data

                    await fill_preview(page, report, values, document)
                    self._check_target(application, version, url)
                    if not self.preview or self.current != str(session):
                        raise InspectionBlocked("listing_changed")
                    self.preview = (application, version, url, page, source)
                    await previous_page.close()
                    if not self.preview or self.current != str(session) or page.is_closed():
                        raise InspectionBlocked("listing_changed")
                    filled = [field for field in report["fields"] if field["fill_status"] == "filled"]
                    attached = {field["document_kind"] for field in report["fields"] if field["fill_status"] == "attached"}
                    self.fill_scope = (filled, self._answer_digest(filled, values),
                                       {kind: digest for kind, digest in documents.items() if kind in attached})
                    self.live_fields = report["fields"]
                    self.report = self._public_report(report)
                    self._update(str(session), "filled_preview")
                    self.supervisor.append_event(AuditEvent(event="browser_filled", workflow_id=str(session), agent="application"))
            except (InspectionBlocked, PlaywrightError, TimeoutError, TemplateError, VaultError, asyncio.CancelledError) as error:
                for tab in (page, previous_page):
                    if tab:
                        try:
                            await tab.close()
                        except PlaywrightError:
                            pass
                if self.current == str(session):
                    self.report = None
                if isinstance(error, asyncio.CancelledError):
                    raise
                raise TemplateError(409, "The local preview could not be prepared. Start a new inspection.") from None
            return self.inspect(application)

    def _target(self, db, application, version):
        row, _ = self.applications._application(db, application, version)
        job, _ = self.applications._job(row)
        if not job or job.status == "expired":
            raise TemplateError(409, "The selected job is unavailable.")
        url = application_link(job)
        if not url:
            raise TemplateError(409, "The selected job has no public HTTPS application link.")
        return url

    def start(self, application: UUID, command: BrowserStart):
        if not command.permitted:
            raise TemplateError(403, "Confirm that the site permits automated inspection.")
        try:
            self.permitted()
        except InspectionBlocked:
            raise TemplateError(403, "Supervisor policy blocks browser inspection.") from None
        if self.task and not self.task.done():
            raise TemplateError(409, "Close the current browser preview before starting another.")
        session = str(uuid4())
        with self.applications._db(write=True) as db:
            url = self._target(db, application, command.expected_version)
            if url != command.expected_link:
                raise TemplateError(409, "The application link changed. Refresh the record and review the link.")
            try:
                inspection_url(url)
            except InspectionBlocked:
                raise TemplateError(403, "This website requires manual browsing.") from None
            if command.dynamic and not dynamic_allowed(url):
                raise TemplateError(403, "This site needs separate permission for dynamic inspection.")
            db.execute("INSERT INTO browser_inspections VALUES (?, ?, 'starting', ?) "
                       "ON CONFLICT(application_id) DO UPDATE SET id=excluded.id, status=excluded.status, updated=excluded.updated",
                       (str(application), session, self._now()))
        self.current, self.report = session, None
        self.task = asyncio.create_task(self._run(application, command.expected_version, session, url, command.dynamic))
        return self.inspect(application)

    async def _run(self, application, version, session, url, dynamic=False):
        status = "failed"
        try:
            async with asyncio.timeout(35) as deadline:
                self._update(session, "inspecting")
                self.supervisor.append_event(AuditEvent(event="browser_started", workflow_id=session, agent="application"))
                def permit():
                    self._check_target(application, version, url)

                source = await render_public_form(url, permit) if dynamic else await asyncio.to_thread(fetch_application, url, permit)
                async with async_playwright() as runtime:
                    browser, page, report = await open_offline_preview(runtime, url, source, permit)
                    try:
                        for field in report["fields"]:
                            field["mapping"], field["standard"] = map_field(field)
                        await asyncio.to_thread(self.applications.map_browser_fields, application, version, report["fields"])
                        permit()
                        self.report = self._public_report(report)
                        self.preview = (application, version, url, page, source)
                        self.rendered_source = dynamic
                        self._update(session, "preview")
                        deadline.reschedule(asyncio.get_running_loop().time() + 300)
                        while self.preview and not self.preview[3].is_closed():
                            await asyncio.sleep(.5)
                            self._check_target(application, version, url)
                        status = "closed"
                    finally:
                        await browser.close()
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except TimeoutError:
            status = "timed_out"
        except InspectionBlocked as reason:
            status = str(reason)
        except (OSError, ssl.SSLError, http.client.HTTPException):
            status = "unavailable"
        except (TemplateError, etree.Error):
            status = "failed"
        except PlaywrightError:
            status = "browser_unavailable"
        finally:
            self.preview = None
            self.fill_scope = None
            self.live_fields = None
            self.rendered_source = False
            if status not in ("closed", "timed_out"):
                self.report = None
            self._update(session, status)
            self.supervisor.append_event(AuditEvent(event="browser_finished", workflow_id=session, agent="application",
                                                    tool_status="succeeded" if status == "closed" else "failed"))

    async def cancel(self, application, session):
        view = self.inspect(application)
        if not view or view["id"] != str(session):
            raise TemplateError(409, "This browser session was replaced.")
        if self.current == str(session):
            await self.close()
            self.report = None
            if view["status"] in ("starting", "inspecting", "preview", "filled_preview"):
                self._update(str(session), "cancelled")
        return self.inspect(application)

    @staticmethod
    def _answer_digest(fields, values):
        data = [values.get(field["control"]) for field in fields]
        return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).digest()

    async def _verify_handoff(self, application, command, url):
        if not command.authorized:
            raise TemplateError(403, "Authorize assisted use of the prepared answers and attachments for this site.")
        fields, digest, documents = self.fill_scope
        version = command.expected_version
        try:
            self._check_target(application, version, url)
            values = await asyncio.to_thread(self.applications.map_browser_fields, application, version,
                                             [field.copy() for field in fields], resolve_values=True)
            if self._answer_digest(fields, values) != digest:
                raise TemplateError(409, "Prepared answers changed. Refresh and review the local preview.")
            for kind, expected in documents.items():
                status, data = await asyncio.to_thread(self.applications.browser_document, application, version, kind)
                if status != "approved" or sha256(data).digest() != expected:
                    raise TemplateError(409, "An attachment approval changed. Refresh and review the local preview.")
            self._check_target(application, version, url)
        except InspectionBlocked:
            raise TemplateError(409, "The session can no longer authorize assisted use.") from None

    async def takeover(self, application, command):
        def target():
            with self.applications._db() as db:
                url = self._target(db, application, command.expected_version)
            if url != command.expected_link:
                raise TemplateError(409, "The application link changed. Refresh the record and review the link.")
            return url
        async with self.fill_lock:
            url = target()
            view = self.inspect(application)
            approved = False
            if view:
                if view["id"] == self.current and self.fill_scope:
                    await self._verify_handoff(application, command, url)
                    approved = True
                await self.cancel(application, view["id"])
                url = target()
                self._update(view["id"], "manual")
        self.supervisor.append_event(AuditEvent(event="browser_handoff", agent="application",
                                                workflow_id=view["id"] if view else None,
                                                approval="approved" if approved else None))
        return {"url": url}

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

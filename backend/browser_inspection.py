from __future__ import annotations

import asyncio
import http.client
import ipaddress
import re
import shutil
import socket
import ssl
from datetime import UTC, datetime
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
from backend.execution import AuditEvent
from backend.job_models import safe_job_url
from backend.resume_templates import TemplateError, VersionGuard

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
                  "optgroup textarea fieldset legend button progress table thead tbody tr th td strong em br").split())
ATTRS = frozenset(("id class for name role type placeholder autocomplete required disabled hidden inert multiple "
                   "aria-label aria-labelledby aria-describedby aria-required aria-hidden aria-disabled aria-valuemax "
                   "data-testid data-step").split())
CONTROLS = ("input,select,textarea,[role=textbox],[role=combobox],[role=listbox],"
            "[role=radio],[role=checkbox]")


class BrowserTarget(VersionGuard):
    expected_link: str = Field(max_length=2048)


class BrowserStart(BrowserTarget):
    permitted: StrictBool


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


def _get(host, address, path, deadline):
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
                secured.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {AGENT}\r\n"
                                "Accept: text/html, text/plain\r\nConnection: close\r\n\r\n".encode("ascii"))
                with http.client.HTTPResponse(secured) as response:
                    response.begin()
                    mime = response.headers.get_content_type()
                    if response.status != 200 or mime not in ("text/html", "text/plain"):
                        return response.status, mime, b""
                    body = response.read(LIMIT + 1)
                    if monotonic() >= deadline:
                        raise TimeoutError
                    if len(body) > LIMIT:
                        raise InspectionBlocked("unsupported")
                    return response.status, mime, body
            finally:
                timer.cancel()


def fetch_application(url, permit):
    parts = urlsplit(inspection_url(url))
    deadline = monotonic() + 12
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
    permit()
    path = parts.path + ("?" + parts.query if parts.query else "")
    status, mime, body = _get(parts.hostname, address, path, deadline)
    if status != 200:
        raise InspectionBlocked({401: "login", 403: "restricted", 404: "expired", 410: "expired",
                                 429: "restricted", 451: "restricted"}.get(status, "manual_navigation" if 300 <= status < 400 else "unavailable"))
    if mime != "text/html" or not body:
        raise InspectionBlocked("unsupported")
    return body


def snapshot(source):
    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    if root.xpath('//iframe[contains(@src,"captcha")] | //*[@id="challenge-form"] | //*[@data-sitekey]'):
        raise InspectionBlocked("captcha")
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
        for attr in list(node.attrib):
            if attr not in ATTRS:
                if attr == "style" and re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", node.attrib[attr], re.I):
                    node.set("hidden", "")
                del node.attrib[attr]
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
        for (const node of nodes.slice(0, 300)) {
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
            const item = {label: (type === 'radio' && context) || label, context, type, required,
                          autocomplete: node.getAttribute('autocomplete') || ''}
            const groupKey = node.name && group && type === 'radio' && context ? node.name : null
            if (groupKey) {
                if (!grouped.has(group)) grouped.set(group, new Map())
                const radios = grouped.get(group)
                if (radios.has(groupKey)) { radios.get(groupKey).required ||= required; continue }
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
    "linkedin": "links", "linkedin profile": "links", "github": "links", "portfolio": "links", "website": "links",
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


async def recognize(page, url, source):
    content = snapshot(source)
    await page.set_content("<!doctype html><meta charset=utf-8><meta http-equiv=Content-Security-Policy "
                           """content="default-src 'none'; form-action 'none'; base-uri 'none'">"""
                           "<title>FRIDAY read-only application preview</title>" + content, timeout=5000)
    text = (await page.locator("body").inner_text(timeout=5000))[:100_000]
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
    platform, selector = PLATFORMS.get(urlsplit(url).hostname, ("generic", ""))
    fields, steps = await inspect_fields(page, selector)
    if not fields:
        raise InspectionBlocked("unsupported")
    return {"platform": platform, "multi_step": steps, "fields": fields}


class BrowserSessions:
    def __init__(self, applications, supervisor):
        self.applications = applications
        self.supervisor = supervisor
        self.task = None
        self.current = None
        self.report = None

    def permitted(self):
        policy, stopped = self.supervisor.policy()
        if stopped or not policy.allow_workspace_reads:
            raise InspectionBlocked("policy_blocked")

    def recover(self):
        with self.applications._db(write=True) as db:
            db.execute("UPDATE browser_inspections SET status='interrupted', updated=? "
                       "WHERE status IN ('starting','inspecting','preview')", (self._now(),))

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
            db.execute("INSERT INTO browser_inspections VALUES (?, ?, 'starting', ?) "
                       "ON CONFLICT(application_id) DO UPDATE SET id=excluded.id, status=excluded.status, updated=excluded.updated",
                       (str(application), session, self._now()))
        self.current, self.report = session, None
        self.task = asyncio.create_task(self._run(application, command.expected_version, session, url))
        return self.inspect(application)

    async def _run(self, application, version, session, url):
        status = "failed"
        try:
            async with asyncio.timeout(35) as deadline:
                self._update(session, "inspecting")
                self.supervisor.append_event(AuditEvent(event="browser_started", workflow_id=session, agent="application"))
                def permit():
                    self.permitted()
                    with self.applications._db() as db:
                        if self._target(db, application, version) != url:
                            raise InspectionBlocked("listing_changed")

                source = await asyncio.to_thread(fetch_application, url, permit)
                self.permitted()
                async with async_playwright() as runtime:
                    executable = shutil.which("chromium")
                    browser = await runtime.chromium.launch(
                        executable_path=executable, headless=False, chromium_sandbox=True, timeout=10000,
                        args=["--proxy-server=http://127.0.0.1:1", "--proxy-bypass-list=<-loopback>"],
                    )
                    try:
                        context = await browser.new_context(offline=True, service_workers="block",
                                                            java_script_enabled=False, accept_downloads=False)
                        await context.route("**/*", lambda route: route.abort())
                        page = await context.new_page()
                        report = await recognize(page, url, source)
                        for field in report["fields"]:
                            field["mapping"], field["standard"] = map_field(field)
                            field.pop("autocomplete")
                        await asyncio.to_thread(self.applications.map_browser_fields, application, version, report["fields"])
                        await page.locator("body").evaluate("body => { body.inert = true }")
                        self.permitted()
                        self.report = report
                        self._update(session, "preview")
                        deadline.reschedule(asyncio.get_running_loop().time() + 300)
                        while not page.is_closed():
                            await asyncio.sleep(.5)
                            self.permitted()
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
            if view["status"] in ("starting", "inspecting", "preview"):
                self._update(str(session), "cancelled")
        return self.inspect(application)

    async def takeover(self, application, command):
        def target():
            with self.applications._db() as db:
                url = self._target(db, application, command.expected_version)
            if url != command.expected_link:
                raise TemplateError(409, "The application link changed. Refresh the record and review the link.")
            return url
        url = target()
        view = self.inspect(application)
        if view:
            await self.cancel(application, view["id"])
            url = target()
            self._update(view["id"], "manual")
        self.supervisor.append_event(AuditEvent(event="browser_handoff", agent="application"))
        return {"url": url}

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

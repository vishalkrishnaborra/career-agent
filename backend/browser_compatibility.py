"""Applicant-side compatibility without running employer scripts alongside private data."""
from __future__ import annotations

import asyncio
import os
import re
import shutil
from urllib.parse import urlsplit

from lxml import etree, html
from playwright.async_api import async_playwright

LIMIT = 2_000_000
CAPTURE_POLICY = "default-src 'none'; script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'; sandbox allow-scripts"


def origin(url):
    parts = urlsplit(url)
    return f"https://{parts.hostname}"


def dynamic_allowed(url):
    origins = {entry.strip() for entry in os.getenv("FRIDAY_BROWSER_DISCOVERY_ORIGINS", "").split(",")}
    return origin(url) in origins


def require_native_policy(source, policies, url, action):
    from backend.browser_inspection import InspectionBlocked

    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    meta = root.xpath("//meta[translate(@http-equiv,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')="
                      "'content-security-policy']/@content")
    for policy in [*policies, *meta]:
        for part in policy.split(","):
            directives = {}
            for directive in part.split(";"):
                tokens = directive.lower().split()
                if tokens:
                    directives.setdefault(tokens[0], tokens[1:])
            forms = directives.get("form-action")
            if (forms is not None and not ("'self'" in forms and origin(url) == origin(action))) or (
                    "sandbox" in directives and "allow-forms" not in directives["sandbox"]):
                raise InspectionBlocked("manual_only")


async def render_public_form(url, permit, *, action=None):
    # Imported here because the pinned retrieval is shared with the static inspector.
    from backend.browser_inspection import InspectionBlocked, fetch_application

    if not dynamic_allowed(url):
        raise InspectionBlocked("dynamic_not_permitted")
    body, policies = await asyncio.to_thread(fetch_application, url, permit, with_policy=True)
    if action:
        require_native_policy(body, policies, url, action)
    root = html.document_fromstring(body, parser=html.HTMLParser(no_network=True))
    if root.xpath("//iframe | //*[@data-sitekey or @id='challenge-form'] | //input[@type='password']"):
        raise InspectionBlocked("manual_only")
    if re.search(r"verify (?:that )?you are human|complete the captcha|sign in to (?:continue|apply)",
                 " ".join(root.xpath("//title/text() | //h1/text()")), re.I):
        raise InspectionBlocked("manual_only")
    async with async_playwright() as runtime:
        async with asyncio.timeout(12):
            browser = await runtime.chromium.launch(
                executable_path=shutil.which("chromium"), headless=True, chromium_sandbox=True, timeout=9000,
                args=["--proxy-server=http://127.0.0.1:1", "--proxy-bypass-list=<-loopback>",
                      "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
                      "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-quic"],
            )
            try:
                context = await browser.new_context(offline=True, service_workers="block", accept_downloads=False)
                await context.route_web_socket("**/*", lambda ws: ws.close())
                page = await context.new_page()
                served = False

                async def route_request(route):
                    nonlocal served
                    request = route.request
                    if served or request.url != url or request.method != "GET" or request.resource_type != "document":
                        await route.abort()
                        return
                    served = True
                    await route.fulfill(body=body, headers={
                        "Content-Type": "text/html",
                        "Content-Security-Policy": ", ".join([*policies, CAPTURE_POLICY]),
                        "Cache-Control": "no-store",
                    })

                await context.route("**/*", route_request)
                await page.goto(url, wait_until="load", timeout=5000)
                # Bounded settling for timers and widget initialization. No app credentials exist here.
                await page.wait_for_timeout(300)
                permit()
                if page.url != url or not served:
                    raise InspectionBlocked("manual_navigation")
                captured = await page.locator("html").evaluate(
                    "(node, limit) => { const result = node.outerHTML; return result.length <= limit ? result : null }", LIMIT)
                if not captured or len(captured.encode()) > LIMIT:
                    raise InspectionBlocked("unsupported")
                return captured.encode()
            finally:
                await browser.close()


def normalize_controls(root):
    """Copy finite ARIA choices and already-loaded tab panels into offline controls."""
    for form in root.xpath("//form"):
        panels = []
        tabs = form.xpath(".//*[@role='tab'][@aria-controls]")
        if 2 <= len(tabs) <= 10:
            for tab in tabs:
                target = form.xpath(".//*[@role='tabpanel' and @id=$target]", target=tab.get("aria-controls"))
                if len(target) != 1 or target[0] in panels or tab.get("aria-disabled") == "true":
                    panels = []
                    break
                panels.append(target[0])
            if panels and len({panel.getparent() for panel in panels}) == 1:
                for index, panel in enumerate(panels, 1):
                    panel.set("data-step", str(index))

    referenced = set(root.xpath("//*[@role='combobox']/@aria-controls"))
    for widget in root.xpath("//*[@role='combobox'][@aria-controls] | //*[@role='listbox']"):
        if widget.tag in ("input", "select") or widget.get("aria-multiselectable") == "true":
            continue
        if widget.get("role") == "combobox":
            lists = root.xpath("//*[@role='listbox' and @id=$target]", target=widget.get("aria-controls"))
            if len(lists) != 1:
                continue
            option_list = lists[0]
        else:
            if widget.get("id") in referenced:
                continue
            option_list = widget
        options = option_list.xpath(".//*[@role='option' and not(@aria-disabled='true')]")
        if not 1 <= len(options) <= 100:
            continue
        select = etree.Element("select")
        for attr in ("id", "name", "aria-label", "aria-labelledby", "aria-required", "aria-disabled", "hidden"):
            if widget.get(attr) is not None:
                select.set(attr, widget.get(attr))
        for item in options:
            label = " ".join(" ".join(item.itertext()).split())
            if label and len(label) <= 400:
                etree.SubElement(select, "option").text = label
        select.tail = widget.tail
        widget.getparent().replace(widget, select)

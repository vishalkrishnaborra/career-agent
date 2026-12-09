import asyncio
import os
import shutil
import ssl
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from backend import browser_inspection as browser
from backend import live_applications as live
from test_resume_preparation import approve_run, plan, wait
from test_resume_tailoring import TOKEN, make_app, review as approve_content, seed, send

HOST = "synthetic-portal.example"
PDF = b"%PDF-1.7 synthetic resume fixture"
LETTER = b"%PDF-1.7 synthetic letter fixture"
FORM = b"""<main><form data-friday-application="1" method="post" enctype="multipart/form-data" action="">
<section data-step="1"><label>Full name<input name="candidate" required></label><button>Next</button></section>
<section data-step="2" hidden><details><summary>Documents</summary>
<label>Resume<input type="file" name="resume" required></label>
<label>Cover letter<input type="file" name="letter" required></label>
</details><button>Apply</button></section></form></main>"""


def get_form(path):
    return FORM


def native_response(path):
    return None


@pytest.fixture
def portal(tmp_path, monkeypatch):
    import json
    records = []
    receipt = str(uuid4())

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, media, data):
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/robots.txt":
                self.reply(200, "text/plain", b"User-agent: *\nDisallow:")
            else:
                self.reply(200, "text/html", get_form(self.path))

        def do_POST(self):
            request_id = self.headers["Idempotency-Key"]
            parts = self.headers["Content-Type"].encode()
            body = self.rfile.read(int(self.headers["Content-Length"]))
            records.append((self.path, request_id, BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + parts + b"\r\n\r\n" + body)))
            if response := native_response(self.path):
                self.reply(*response)
                return
            if self.path.endswith("/uncertain"):
                self.reply(200, "text/html", b"<h1>Thank you</h1>")
                return
            if self.path.endswith("/failed"):
                self.reply(422, "application/json", json.dumps({"request_id": request_id, "status": "rejected"}).encode())
                return
            self.reply(201, "application/json", json.dumps({"request_id": request_id, "receipt_id": receipt}).encode())

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), False)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(cert_file, key_file)
    server.socket = server_tls.wrap_socket(server.socket, server_side=True)
    client_tls = ssl.create_default_context(cafile=str(cert_file))
    monkeypatch.setattr(browser.ssl, "create_default_context", lambda: client_tls)
    create_connection = browser.socket.create_connection

    def local_connection(address, *args, **kwargs):
        if address == ("synthetic-test-address", 443):
            address = ("127.0.0.1", server.server_port)
        return create_connection(address, *args, **kwargs)

    def resolve(host):
        assert host == HOST
        return "synthetic-test-address"

    monkeypatch.setattr(browser.socket, "create_connection", local_connection)
    monkeypatch.setattr(browser, "public_address", resolve)
    monkeypatch.setattr(live, "public_address", resolve)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield records, receipt
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("suffix, expected", [("confirmed", "submitted"), ("uncertain", "uncertain"), ("failed", "failed")])
@pytest.mark.skipif(not shutil.which("chromium") or not os.environ.get("DISPLAY"), reason="Requires visible Chromium")
def test_network_application_dispatch(tmp_path, monkeypatch, portal, suffix, expected):
    records, receipt = portal
    url = f"https://{HOST}/jobs/{suffix}"

    async def exercise():
        app, _, template_id = make_app(tmp_path)
        service = app.state.live_applications
        service.origins = {f"https://{HOST}"}
        documents = {"resume": PDF, "letter": LETTER}
        if expected != "submitted":
            monkeypatch.setattr(service.applications, "browser_document", lambda application, version, kind:
                                ("approved", documents[kind]) if documents[kind] else ("outdated", None))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                client.headers["Authorization"] = "Bearer " + TOKEN
                career = None
                if expected == "submitted":
                    _, career, _ = await seed(client, template_id)
                else:
                    await send(client, "/api/profile", {})
                await send(client, "/api/profile/sensitive", {"personal": {"full_name": "Synthetic Network Candidate"},
                           "confirmed_fields": ["personal.full_name"]}, method="PUT")
                job = await send(client, "/api/jobs/manual", {"title": "Analyst", "company": "Synthetic Portal Employer",
                                 "application_url": url, "description": "Develop Python reports."})
                record = await send(client, "/api/applications", {"job_id": job["id"], "career_id": career["id"] if career else None})
                path = f"/api/applications/{record['id']}"
                if career:
                    workflow = await plan(client, [job["id"]], career["id"])
                    await approve_run(client, workflow)
                    await wait(client, workflow, "completed")
                    result = (await send(client, workflow + "/preparation", method="GET"))["jobs"][0]
                    draft_path = "/api/tailoring/drafts/" + result["draft_id"]
                    draft = await send(client, draft_path, method="GET")
                    await approve_content(client, draft)
                    await send(client, draft_path + "/render/approve", {"expected_version": 1, "render_id": result["resume"]["render_id"]})
                    scopes = {kind: {"draft_id": draft["id"], "version": 1, "render_id": result[kind]["render_id"]}
                              for kind in ("resume", "letter")}
                    await send(client, "/api/tailoring/letter-review", {"decision": "approve", "drafts": [scopes["letter"]]})
                    record = await send(client, path + "/documents", {"expected_version": record["version"], **scopes}, method="PUT")
                    for kind in scopes:
                        status, documents[kind] = service.applications.browser_document(record["id"], record["version"], kind)
                        assert status == "approved" and documents[kind].startswith(b"%PDF")
                command = {"expected_version": record["version"], "expected_link": url}
                run = await send(client, path + "/browser", {**command, "permitted": True}, expected=202)
                for _ in range(180):
                    view = await send(client, path + "/browser", method="GET")
                    if view["status"] not in ("starting", "inspecting"):
                        break
                    await asyncio.sleep(.1)
                assert view["status"] == "preview", view
                await send(client, path + f"/browser/{run['id']}/fill", command)
                endpoint = path + "/execution"
                stage = {**command, "permitted": True}
                review = await send(client, endpoint + "/review", stage)
                assert review["can_submit"] and len(review["items"]) == 3
                assert len(records) == 0
                submit = {**command, "review_id": review["review_id"], "authorize": True}
                await send(client, endpoint, {**submit, "authorize": False}, expected=403)
                if expected == "uncertain":
                    documents["resume"] = None
                    await send(client, endpoint, submit, expected=409)
                    assert not records
                    documents["resume"] = PDF
                    review = await send(client, endpoint + "/review", stage)
                    submit["review_id"] = review["review_id"]
                    await send(client, endpoint, method="DELETE")
                    await send(client, endpoint, submit, expected=409)
                    review = await send(client, endpoint + "/review", stage)
                    submit["review_id"] = review["review_id"]
                    await send(client, "/api/workflows/emergency", {"engaged": True}, expected=204)
                    await send(client, endpoint, submit, expected=409)
                    await send(client, "/api/workflows/emergency", {"engaged": False}, expected=204)
                    review = await send(client, endpoint + "/review", stage)
                    submit["review_id"] = review["review_id"]
                result = await send(client, endpoint, submit)
                assert result["status"] == expected
                assert result["receipt"] == (receipt if expected == "submitted" else None)
                assert len(records) == 1
                received = {part.get_param("name", header="Content-Disposition"): part.get_payload(decode=True)
                            for part in records[0][2].iter_parts()}
                assert received == {"candidate": b"Synthetic Network Candidate", **documents}
                await send(client, endpoint, submit, expected=409)
                await send(client, endpoint + "/review", stage, expected=409)
                assert len(records) == 1
                service.recover()
                assert (await send(client, endpoint, method="GET")) == result
                db = service.applications.path.read_bytes()
                assert b"Synthetic Network Candidate" not in db and PDF not in db and url.encode() not in db
                day = datetime.now(UTC).date().isoformat()
                analytics = await send(client, "/api/analytics", {"start": day, "end": day, "group": "resume"})
                assert analytics["metrics"]["submitted"] == int(expected == "submitted")
                if expected == "submitted":
                    submitted = next(item for item in analytics["groups"] if item["submitted"])
                    assert submitted["key"] == f"{draft['id']} / v1"
                    assert submitted["pending"] == 1 and draft["id"].encode() not in db
                if expected == "uncertain":
                    with service.applications._db(write=True) as connection:
                        connection.execute("UPDATE application_executions SET status='dispatching' WHERE application_id=?",
                                           (record["id"],))
                    service.recover()
                    assert (await send(client, endpoint, method="GET"))["status"] == "uncertain"
                    await send(client, endpoint + "/review", stage, expected=409)

    asyncio.run(exercise())


def test_contract_rejects_consent_hidden_state_and_outbound_actions():
    for text in (b'<p>By submitting you agree to the terms</p>', b'<input type="hidden" name="state">',
                 b'<button formaction="https://elsewhere.example">Submit</button>'):
        with pytest.raises(browser.InspectionBlocked, match="unsupported_portal"):
            live.portal_fields(FORM.replace(b"</form>", text + b"</form>"))

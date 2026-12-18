import asyncio
import sqlite3

import httpx
import pytest

from backend.main import create_app
from backend.profile import ProfileStore
from backend.resume_templates import Conversion, Presentation, Selection, Snapshot, TemplateError, TemplateStore, _convert, resume_name_hint
from backend.template_latex import inspect_source
from backend.vault import VaultError

TOKEN = "synthetic-template-authorization-token"
SECRET = "synthetic-private-candidate-marker"
BASE = "/api/templates"


def test_resume_name_hint_requires_an_explicit_slot_or_formatted_header():
    source = r"""
\begin{document}
\fontsize{10}{11}\selectfont
{\centering
{\fontsize{20}{22}\selectfont\bfseries
\color{heading} Morgan Example\par}
}
\section{Projects}
Project Name
\end{document}
"""
    assert resume_name_hint(Snapshot(name="Synthetic", source=source)) == "Morgan Example"
    assert resume_name_hint(Snapshot(name="Synthetic", source=source.replace(r"\par}", r"}\par"))) == "Morgan Example"
    assert resume_name_hint(Snapshot(name="Synthetic", source="Morgan Example")) is None


def legacy_source(newline="\n"):
    return newline.join((
        r"\documentclass[11pt]{article}",
        r"\usepackage[margin=1.25in]{geometry}",
        r"\usepackage{xcolor}",
        r"\definecolor{Accent}{HTML}{112233}",
        r"\newcommand{\fixedtitle}[1]{\textbf{#1}}",
        r"\begin{document}",
        r"{\Large\bfseries " + SECRET + r"}\par",
        r"\vspace{5pt}",
        r"\section*{Projects}",
        r"\begin{itemize}",
        r"  \item Designed a proof of concept with 25\% less overhead.",
        r"\end{itemize}",
        "",
        r"\section*{Skills}",
        r"\fixedtitle{Technical writing}",
        r"  \end{document}",
        "",
    ))


def selected_name(source):
    return Selection(key="candidate", start=source.index(SECRET), end=source.index(SECRET) + len(SECRET))


def test_guided_conversion_preserves_layout_and_content_byte_for_byte(tmp_path):
    source = legacy_source("\r\n")
    original = inspect_source(source)
    assert not original.issues and not original.ready
    assert len(original.suggestions) == 1 and len(original.headings) == 2
    preview = _convert(Conversion(source=source, selections=[selected_name(source)], auto_items=True, group_headings=True))
    assert SECRET not in preview.source and preview.values["candidate"] == SECRET
    assert preview.inspection["status"] == "ready"
    assert [section["title"] for section in preview.inspection["sections"]] == ["Projects", "Skills"]
    store = TemplateStore(tmp_path)
    template = store.create(Snapshot(
        name="Synthetic Test", source=preview.source, values=preview.values,
        optional_sections=["section-2"], allow_reorder=True, page_limit=2,
    ))
    assert store.preview(template.id, 1, Presentation()) == {"source": source, "page_limit": 2}
    changed = store.preview(template.id, 1, Presentation(
        values={"candidate": "Fictional & Co."}, section_order=["section-2", "section-1"],
    ))["source"]
    assert changed.index(r"\section*{Skills}") < changed.index(r"\section*{Projects}")
    assert r"{\Large\bfseries Fictional \& Co.}\par" in changed
    assert changed.splitlines()[:6] == source.splitlines()[:6]
    shortened = store.preview(template.id, 1, Presentation(included_sections=["section-1"]))["source"]
    assert r"\section*{Skills}" not in shortened
    with pytest.raises(TemplateError, match="optional"):
        store.preview(template.id, 1, Presentation(included_sections=["section-2"]))
    assert TemplateStore(tmp_path).get(template.id).snapshot.source == preview.source


@pytest.mark.parametrize("texture", [
    r"\input{../../outside.tex}",
    r"\openout0=outside.txt \write18{anything}",
    r"\directlua{unsupported}",
    r"\usepackage{../untrusted}",
    r"\catcode37=12",
    r"^^5cinput{elsewhere}",
    r"\begin{filecontents}{bad.txt}\end{filecontents}",
])
def test_blocks_file_and_execution_constructs(texture, tmp_path):
    source = legacy_source().replace(r"\vspace{5pt}", texture)
    assert inspect_source(source).blocked
    store = TemplateStore(tmp_path)
    with pytest.raises(TemplateError, match="blocked"):
        store.create(Snapshot(name="Blocked test", source=source))
    assert not store.path.exists()


def test_slot_placement_unknown_constructs_and_escaping(tmp_path):
    source = legacy_source().replace(r"\begin{document}", "\\newcommand{\\fixedspace}[1]{\\vspace{#1}}\n" + r"\begin{document}")
    for snippet in (
        r"\vspace{<<FRIDAY:size>>}",
        r"\section{<<FRIDAY:heading>>}",
        r"\href{<<FRIDAY:link>>}{Label}",
        r"\fixedspace{<<FRIDAY:macro-arg>>}",
        r"\stepcounter{<<FRIDAY:counter>>}",
        r"\makebox[<<FRIDAY:width>>]{A heading}",
        r"{\large <<FRIDAY incomplete>>}",
    ):
        inspection = inspect_source(source.replace(r"\vspace{5pt}", snippet))
        assert not inspection.ready and not inspection.slots
        assert any(issue.kind == "syntax" for issue in inspection.issues)
    assert not inspect_source("% " + r"\openout0=ignored.txt" + "\n" + source).blocked
    uncertain = source.replace(r"\vspace{5pt}", r"\mysterycommand{content}")
    store = TemplateStore(tmp_path)
    draft = store.create(Snapshot(name="Draft", source=uncertain))
    assert draft.status == "draft" and any("mysterycommand" in item["message"] for item in draft.inspection["issues"])
    with pytest.raises(TemplateError, match="conversion"):
        store.preview(draft.id, 1, Presentation())
    converted = _convert(Conversion(source=source, selections=[selected_name(source)]))
    template = store.create(Snapshot(name="Ready", source=converted.source, values=converted.values))
    composed = store.preview(template.id, 1, Presentation(values={"candidate": r"\input{../x} % _^#&~<>" + "$" + "{}"}))["source"]
    assert r"\textbackslash{}input\{../x\} \% \_\textasciicircum{}\#\&\textasciitilde{}\textless{}\textgreater{}\$\{\}" in composed
    assert not inspect_source(composed).blocked
    with pytest.raises(TemplateError, match="slot"):
        store.preview(template.id, 1, Presentation(values={"other": "No matching layout slot"}))


def test_authenticated_lifecycle_and_encryption(tmp_path):
    async def exercise():
        store = TemplateStore(tmp_path / "independent")
        profile_store = ProfileStore(tmp_path / "unrelated-profile")
        app = create_app(profile_store=profile_store, template_store=store, local_auth_token=TOKEN)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            unauthorized = await client.get(BASE)
            assert unauthorized.status_code == 401 and unauthorized.headers["cache-control"] == "no-store"
            assert not store.path.exists()
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            assert (await client.get(BASE)).json() == []
            assert (await client.post(BASE, content=b"x")).status_code == 415
            oversized = await client.post(BASE + "/inspect", content=b"x" * (2 * 1024 * 1024 + 1),
                                          headers={"content-type": "application/json"})
            assert oversized.status_code == 413
            for origin, allowed in (("http://127.0.0.1:3000", True), ("https://untrusted.example", False)):
                result = await client.get(BASE, headers={"Origin": origin})
                assert (result.headers.get("access-control-allow-origin") == origin) is allowed
            original = await client.post(BASE, json={"name": "../../synthetic-private-test.tex", "source": legacy_source()})
            assert original.status_code == 201
            template = original.json()
            path = BASE + "/" + template["id"]
            assert template["status"] == "draft"
            assert (await client.put(BASE + "/default", json={"template_id": template["id"], "expected_version": 1})).status_code == 409
            example = await client.post(BASE + "/example")
            assert example.status_code == 201 and example.json()["status"] == "ready"
            source = template["snapshot"]["source"]
            conversion = await client.post(BASE + "/convert", json={
                "source": source, "selections": [selected_name(source).model_dump()], "group_headings": True,
            })
            assert conversion.status_code == 200
            saved = {**template["snapshot"], "source": conversion.json()["source"], "values": conversion.json()["values"],
                     "page_limit": 2, "expected_version": 1}
            second = await client.put(path, json=saved)
            assert second.status_code == 200 and second.json()["version"] == 2
            assert (await client.put(path, json=saved)).status_code == 409
            assert (await client.put(BASE + "/default", json={"template_id": template["id"], "expected_version": 2})).status_code == 200
            guarded = {"template_id": template["id"], "expected_version": 2, "only_if_unset": True}
            assert (await client.put(BASE + "/default", json=guarded)).status_code == 409
            locked = await client.put(path + "/lock", json={"locked": True, "expected_version": 2})
            assert locked.json()["locked"] is True
            assert (await client.put(path, json={**saved, "expected_version": 2})).status_code == 409
            assert (await client.post(path + "/versions/1/restore", json={"expected_version": 2})).status_code == 409
            historical = await client.get(path + "/versions/1")
            assert historical.json()["snapshot"]["source"] == source
            preview = await client.post(path + "/preview?version=2", json={"values": {"candidate": "Temporary name"}})
            assert preview.status_code == 200 and "Temporary name" in preview.json()["source"]
            assert "Temporary name" not in (await client.get(path)).text
            copy = await client.post(path + "/duplicate", json={"name": "Copy", "expected_version": 2})
            assert copy.status_code == 201 and copy.json()["version"] == 1 and not copy.json()["locked"]
            assert (await client.put(path + "/lock", json={"locked": False, "expected_version": 2})).status_code == 200
            assert (await client.post(path + "/versions/1/restore", json={"expected_version": 2})).status_code == 409
            assert (await client.put(BASE + "/default", json={"template_id": None})).status_code == 200
            restored = await client.post(path + "/versions/1/restore", json={"expected_version": 2})
            assert restored.status_code == 200
            assert [item["version"] for item in restored.json()["history"]] == [3, 2, 1]
            assert restored.json()["snapshot"]["source"] == source
            assert profile_store.get_profile() is None
            for private_file in store.path.parent.rglob("*"):
                if private_file.is_file():
                    assert SECRET.encode() not in private_file.read_bytes()
                    assert b"synthetic-private-test.tex" not in private_file.read_bytes()

    asyncio.run(exercise())


def test_ciphertexts_bound_to_record_and_version(tmp_path):
    store = TemplateStore(tmp_path)
    a = store.create(Snapshot(name="Template A", source=legacy_source()))
    b = store.create(Snapshot(name="Template B", source=legacy_source()))
    with sqlite3.connect(store.path) as db:
        payload = db.execute("SELECT snapshot FROM template_versions WHERE template_id = ?", (str(a.id),)).fetchone()[0]
        db.execute("UPDATE template_versions SET snapshot = ? WHERE template_id = ?", (payload, str(b.id)))
    with pytest.raises(VaultError):
        store.get(b.id)
    assert store.get(a.id).version == 1

SYNTHETIC_MASTER = r"""\documentclass[10pt,letterpaper]{article}
\usepackage[
  margin=.75in,
]{geometry}
\usepackage{sourcesanspro}
\usepackage{xcolor,hyperref}
\renewcommand{\familydefault}{\sfdefault}
\urlstyle{same}
\hypersetup{pdfstartview=Fit}
\raggedbottom
\hyphenpenalty=10000
\exhyphenpenalty=10000
\emergencystretch=1em
\newcommand{\separator}{\unskip\hspace{.3em}{\color{blue}\textbar}\hspace{.3em}\ignorespaces}
\begin{document}
\noindent\textbf{Synthetic Candidate}\par

\noindent
\fcolorbox{blue}{white}{
\parbox[c][14pt][c]{
\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax
}{
\centering\textbf{Fictional authorization banner}
}
}

\section*{Education}
\begin{itemize}
\item \textbf{Coursework:} Numerical Methods \& Statistics
\end{itemize}
\section*{Technical Skills}
\noindent\textbf{Languages:}
Python \separator
Julia\par
\section*{Experience}
\begin{itemize}
\item Reduced processing time.
\end{itemize}
\section*{Research \& Projects}
\begin{itemize}
\item Built a synthetic simulation.
\end{itemize}
\section*{Certifications}
\begin{itemize}
\item Fictional certificate.
\end{itemize}
\section*{Achievements}
\begin{itemize}
\item Fictional award.
\end{itemize}
\end{document}
"""


def test_category_conversion_round_trip_protects_fixed_text(tmp_path):
    source = SYNTHETIC_MASTER.replace("\n", "\r\n")
    preview = _convert(Conversion(source=source, auto_content=True))
    assert preview.inspection["status"] == "ready"
    assert set(preview.values) == {
        "coursework-1", "skill-1", "skill-2", "experience-1", "project-1", "certification-1", "achievement-1",
    }
    assert "Synthetic Candidate" in preview.source
    assert "Fictional authorization banner" in preview.source
    store = TemplateStore(tmp_path)
    template = store.create(Snapshot(name="Synthetic master conversion", source=preview.source, values=preview.values))
    assert store.preview(template.id, 1, Presentation())["source"] == source
    changed = store.preview(template.id, 1, Presentation(values={"skill-2": "R"}))["source"]
    assert changed == source.replace("Julia", "R")
    assert inspect_source(source.replace("margin=.75in", r"foo=../../private")).blocked

def test_conversion_maps_multiline_project_and_certificate_titles(tmp_path):
    source = SYNTHETIC_MASTER.replace(r"\begin{document}", r"""
\newcommand{\entryline}[2]{\noindent\textbf{#1}\hfill #2\par}
\newcommand{\projectline}[3]{\entryline{#1}{#3}\textit{#2}\par}
\begin{document}""").replace(r"\section*{Research \& Projects}", r"""
\section*{Research \& Projects}
\projectline
  {Sample Simulator}
  {Fixed subtitle}
  {Fixed date}""").replace(r"\section*{Certifications}", r"""
\section*{Certifications}
\entryline{Sample A | Sample B}{Fixed issuer}""")
    converted = _convert(Conversion(source=source, auto_content=True))
    assert {key: value for key, value in converted.values.items() if "-title-" in key} == {
        "project-title-1": "Sample Simulator",
        "certification-title-1": "Sample A",
        "certification-title-2": "Sample B",
    }
    store = TemplateStore(tmp_path)
    template = store.create(Snapshot(name="Synthetic titles", source=converted.source, values=converted.values))
    assert store.preview(template.id, 1, Presentation())["source"] == source


def test_master_action_updates_existing_working_template_without_duplicates(tmp_path):
    from backend.resume_templates import MasterRef, MasterSource, VersionGuard

    store = TemplateStore(tmp_path)
    original = store.save_master(MasterSource(name="Synthetic working template", source=SYNTHETIC_MASTER))
    reference = MasterRef(id=original["id"], version=1)
    first = store.create(Snapshot(name="Older draft", master=reference, source=SYNTHETIC_MASTER))
    current = store.create(Snapshot(name="Current draft", master=reference, source=SYNTHETIC_MASTER))
    prepared = store.working_from_master(original["id"], VersionGuard(expected_version=1))
    assert prepared.id == current.id and prepared.version == 2 and prepared.status == "ready"
    assert not prepared.locked and not prepared.is_default and prepared.page_limit == 1
    assert len(prepared.inspection["slots"]) == 7
    assert store.preview(prepared.id, prepared.version, Presentation())["source"] == SYNTHETIC_MASTER
    assert store.working_from_master(original["id"], VersionGuard(expected_version=1)).version == 2
    assert store.get(first.id).version == 1 and len(store.list()) == 2

from __future__ import annotations

import json
import re
import stat
import zipfile
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from docx import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError
from lxml.etree import XMLParser, XMLSyntaxError, fromstring
from pypdf import PdfReader
from pypdf.errors import PdfReadError


MIN_EXTRACTABLE_CHARACTERS = 30
MAX_EXTRACTED_CHARACTERS = 500_000
MAX_PDF_PAGES = 500
MAX_DOCX_PARTS = 2_000
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024

_EMAIL_RE = re.compile(r"[\w.%+-]+@(?:[\w-]+\.)+[A-Za-z]{2,}", re.IGNORECASE)
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\w)"
)
_LABELLED_PHONE_RE = re.compile(
    r"(?i)\b(?:phone|mobile|telephone|tel)\s*[:\-]\s*([+()\d.\s-]{7,24})"
)
_URL_RE = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_LABEL_RE = re.compile(r"^\s*([^:]{1,40})\s*:\s*(.*?)\s*$")

_HEADINGS: dict[str, str] = {
    "summary": "summary",
    "professional summary": "summary",
    "profile": "summary",
    "career profile": "summary",
    "education": "education",
    "academic background": "education",
    "skills": "skills",
    "technical skills": "skills",
    "core skills": "skills",
    "key skills": "skills",
    "experience": "experience",
    "work experience": "experience",
    "professional experience": "experience",
    "internships": "internship",
    "internship": "internship",
    "research": "research",
    "research experience": "research",
    "projects": "projects",
    "certifications": "certifications",
    "certificates": "certifications",
    "awards": "awards",
    "honors": "awards",
    "languages": "languages",
    "contact": "contact",
    "contact information": "contact",
}

_EDUCATION_LABELS = {
    "university": "university",
    "institution": "university",
    "school": "university",
    "college": "university",
    "degree": "degree",
    "field": "field_of_study",
    "field of study": "field_of_study",
    "major": "field_of_study",
    "graduation date": "graduation_date",
    "gpa": "gpa",
    "grading scale": "grading_scale",
    "coursework": "relevant_coursework",
    "relevant coursework": "relevant_coursework",
}

_EXPERIENCE_LABELS = {
    "organization": "organization",
    "company": "organization",
    "employer": "organization",
    "title": "title",
    "position": "title",
    "role": "title",
    "location": "location",
    "start date": "start_date",
    "end date": "end_date",
    "currently working": "currently_working",
    "summary": "summary",
    "description": "summary",
}


class DocumentExtractionError(ValueError):
    """Raised when a document cannot be read safely."""


@dataclass(frozen=True)
class ExtractedCandidate:
    field: str
    value: str | dict[str, Any]
    evidence: str


@dataclass(frozen=True)
class ExtractionResult:
    text: str
    status: Literal["extracted", "insufficient_text", "encrypted", "truncated"]
    headings: list[str]
    candidates: list[ExtractedCandidate]


def _latex_to_text(source: str) -> str:
    source = re.sub(r"(?<!\\)%[^\n]*", "", source)
    source = re.sub(
        r"\\(?:section|subsection|subsubsection|paragraph|title)\*?\s*\{([^{}]*)\}",
        r"\1\n",
        source,
    )
    source = re.sub(
        r"\\(?:textbf|textit|emph|underline|texttt)\*?\s*\{([^{}]*)\}",
        r"\1",
        source,
    )
    source = re.sub(r"\\href\s*\{[^{}]*\}\s*\{([^{}]*)\}", r"\1", source)
    source = re.sub(r"\\item\b", "- ", source)
    source = re.sub(r"\\(?:begin|end)\s*\{[^{}]*\}", "", source)
    source = source.replace("\\\\", "\n")
    source = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", source)
    return source.replace("{", "").replace("}", "")


def _extract_pdf(
    content: bytes,
) -> tuple[str, Literal["extracted", "encrypted", "truncated"]]:
    if not content.startswith(b"%PDF-"):
        raise DocumentExtractionError("The PDF file is invalid.")
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            return "", "encrypted"
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentExtractionError("The PDF exceeds extraction limits.")
        pages: list[str] = []
        total_characters = 0
        truncated = False
        for page in reader.pages:
            page_text = page.extract_text() or ""
            remaining = MAX_EXTRACTED_CHARACTERS - total_characters
            if len(page_text) > remaining:
                pages.append(page_text[:remaining])
                truncated = True
                break
            pages.append(page_text)
            total_characters += len(page_text)
    except (PdfReadError, OSError, ValueError, KeyError, IndexError) as error:
        raise DocumentExtractionError("The PDF could not be read.") from error
    return "\n\n".join(pages), "truncated" if truncated else "extracted"


def _extract_docx(content: bytes) -> str:
    if not content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        raise DocumentExtractionError("The DOCX file is invalid.")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            parts = archive.infolist()
            if (
                len(parts) > MAX_DOCX_PARTS
                or sum(part.file_size for part in parts)
                > MAX_DOCX_UNCOMPRESSED_BYTES
            ):
                raise DocumentExtractionError("The DOCX contents exceed extraction limits.")
            names = set()
            parser = XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
            for part in parts:
                name = part.filename.rstrip("/")
                folded = name.casefold()
                if (not name or folded in names or "\\" in name or ":" in name
                        or any(component in ("", ".", "..") for component in name.split("/"))
                        or stat.S_ISLNK(part.external_attr >> 16) or part.flag_bits & 1):
                    raise DocumentExtractionError("The DOCX package has unsupported entries.")
                names.add(folded)
                if not part.is_dir() and folded.endswith((".xml", ".rels")):
                    with archive.open(part) as member:
                        if fromstring(member.read(), parser).getroottree().docinfo.doctype:
                            raise DocumentExtractionError("DOCX XML document types are unsupported.")
            if "word/document.xml" not in archive.namelist() or archive.testzip():
                raise DocumentExtractionError("The DOCX file is invalid.")
        document = DocxDocument(BytesIO(content))
        blocks = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    blocks.append(" | ".join(cells))
    except DocumentExtractionError:
        raise
    except (
        zipfile.BadZipFile,
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        RuntimeError,
        XMLSyntaxError,
        PackageNotFoundError,
    ) as error:
        raise DocumentExtractionError("The DOCX file could not be read.") from error
    return "\n".join(blocks)


def _normalize_heading(line: str) -> str | None:
    candidate = line.strip().lstrip("#").strip().rstrip(":").strip()
    normalized = re.sub(r"[^a-z0-9 ]", "", candidate.casefold())
    return _HEADINGS.get(" ".join(normalized.split()))


def _sections(text: str) -> tuple[list[str], list[tuple[str, str, str]]]:
    headings: list[str] = []
    sections: list[tuple[str, str, str]] = []
    active_name: str | None = None
    active_heading = ""
    active_lines: list[str] = []

    def finish_section() -> None:
        if active_name is not None:
            sections.append((active_name, active_heading, "\n".join(active_lines).strip()))

    for line in text.splitlines():
        heading = _normalize_heading(line)
        if heading:
            finish_section()
            active_name = heading
            active_heading = line.strip()
            active_lines = []
            if heading not in headings:
                headings.append(heading)
        elif active_name is not None:
            active_lines.append(line)
    finish_section()
    return headings, sections


def _labelled_values(
    lines: list[str], labels: dict[str, str]
) -> tuple[dict[str, Any], list[str]]:
    values: dict[str, Any] = {}
    evidence: list[str] = []
    for line in lines:
        match = _LABEL_RE.match(line)
        if not match:
            continue
        field = labels.get(match.group(1).strip().casefold())
        value = match.group(2).strip()
        if field and value and field not in values:
            values[field] = value
            evidence.append(line.strip())
    return values, evidence


def _date_value(value: str) -> str | None:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _education_candidate(lines: list[str]) -> tuple[dict[str, Any], str] | None:
    values, evidence = _labelled_values(lines, _EDUCATION_LABELS)
    if "graduation_date" in values:
        parsed_date = _date_value(values["graduation_date"])
        if parsed_date is None:
            values.pop("graduation_date")
        else:
            values["graduation_date"] = parsed_date
    if "gpa" in values:
        match = re.fullmatch(
            r"(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?",
            values["gpa"],
        )
        if match:
            values["gpa"] = float(match.group(1))
            if match.group(2) and "grading_scale" not in values:
                values["grading_scale"] = match.group(2)
        else:
            values.pop("gpa")
    if "relevant_coursework" in values:
        values["relevant_coursework"] = [
            item.strip()
            for item in re.split(r"[,;]", values["relevant_coursework"])
            if item.strip()
        ]
    if not any(key in values for key in ("university", "degree", "field_of_study")):
        return None
    return values, "\n".join(evidence)


def _experience_candidate(
    heading: str, lines: list[str]
) -> tuple[dict[str, Any], str] | None:
    values, evidence = _labelled_values(lines, _EXPERIENCE_LABELS)
    if "organization" not in values:
        return None
    values["kind"] = (
        "internship"
        if heading == "internship"
        else "research"
        if heading == "research"
        else "work"
    )
    for field in ("start_date", "end_date"):
        if field in values:
            parsed_date = _date_value(values[field])
            if parsed_date is None:
                values.pop(field)
            else:
                values[field] = parsed_date
    if "currently_working" in values:
        current = values["currently_working"].casefold()
        if current in {"yes", "true"}:
            values["currently_working"] = True
        elif current in {"no", "false"}:
            values["currently_working"] = False
        else:
            values.pop("currently_working")
    return values, "\n".join(evidence)


def _candidate_records(text: str) -> tuple[list[str], list[ExtractedCandidate]]:
    headings, sections = _sections(text)
    candidates: list[ExtractedCandidate] = []
    seen: set[str] = set()

    def add(field: str, value: str | dict[str, Any], evidence: str) -> None:
        key = json.dumps([field, value], sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            candidates.append(ExtractedCandidate(field, value, evidence))

    for line in text.splitlines():
        for email in _EMAIL_RE.findall(line):
            add("personal.email_addresses", email, line.strip())
        phone_values = [match.group(1).strip().rstrip(" ,;") for match in _LABELLED_PHONE_RE.finditer(line)]
        phone_values.extend(_PHONE_RE.findall(line))
        for phone in phone_values:
            digits = re.sub(r"\D", "", phone)
            if 7 <= len(digits) <= 15:
                add("personal.phone_numbers", phone, line.strip())

        for match in _URL_RE.finditer(line):
            url = match.group(0).rstrip(".,;:!?)]}")
            try:
                parsed = urlsplit(url)
                host = (parsed.hostname or "").casefold().removeprefix("www.")
            except ValueError:
                continue
            path_parts = [part for part in parsed.path.split("/") if part]
            if (
                host == "linkedin.com"
                and len(path_parts) >= 2
                and path_parts[0].casefold() == "in"
            ):
                add("professional.links.linkedin", url, line.strip())
            elif host == "github.com" and len(path_parts) == 1 and path_parts[0] not in {".", ".."}:
                add("professional.links.github", url, line.strip())
            elif re.search(r"\bportfolio\b", line, re.IGNORECASE):
                add("professional.links.portfolio", url, line.strip())

    for heading, heading_line, content in sections:
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if heading == "summary" and lines:
            summary = "\n".join(lines)
            add("professional.summary", summary, f"{heading_line}\n{summary}")
        elif heading == "skills":
            for line in lines:
                for skill in re.split(r"[,;|]", re.sub(r"^[*•-]\s*", "", line)):
                    name = skill.strip()
                    if 1 < len(name) <= 80:
                        add("professional.skills", name, line)
        elif heading == "education":
            education = _education_candidate(lines)
            if education:
                add("professional.education", education[0], education[1])
        elif heading in {"experience", "internship", "research"}:
            experience = _experience_candidate(heading, lines)
            if experience:
                add("professional.experience", experience[0], experience[1])

    return headings, candidates


def extract_document(filename: str, content: bytes) -> ExtractionResult:
    extension = Path(filename).suffix.casefold()
    pdf_status: Literal["extracted", "encrypted", "truncated"] = "extracted"
    try:
        if extension == ".pdf":
            text, pdf_status = _extract_pdf(content)
        elif extension == ".docx":
            text = _extract_docx(content)
        elif extension in {".txt", ".md", ".markdown", ".tex", ".latex"}:
            text = content.decode("utf-8-sig")
            if "\x00" in text:
                raise DocumentExtractionError("The text document is not valid UTF-8 text.")
            if extension in {".tex", ".latex"}:
                text = _latex_to_text(text)
        else:
            raise DocumentExtractionError("This document type is not supported.")
    except UnicodeDecodeError as error:
        raise DocumentExtractionError("Text documents must use UTF-8 encoding.") from error

    if pdf_status == "encrypted":
        return ExtractionResult("", "encrypted", [], [])
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    status: Literal[
        "extracted", "insufficient_text", "encrypted", "truncated"
    ] = pdf_status
    if len(text) > MAX_EXTRACTED_CHARACTERS:
        text = text[:MAX_EXTRACTED_CHARACTERS]
        status = "truncated"
    elif (
        status == "extracted"
        and len(text.strip()) < MIN_EXTRACTABLE_CHARACTERS
    ):
        status = "insufficient_text"
    headings, candidates = _candidate_records(text)
    return ExtractionResult(text, status, headings, candidates)

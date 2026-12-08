from __future__ import annotations

import math
import os
import shutil
import subprocess
import threading
from io import BytesIO
from uuid import uuid4

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, IndirectObject, NameObject, NullObject, NumberObject

from backend.resume_templates import TemplateError

IMAGE = "friday-resume-compiler:1"
MAX_PDF = 4 * 1024 * 1024
_active = threading.Lock()


def compile_latex(source: bytes, *, fixed_frames: tuple[tuple[int, int], ...] = ()) -> bytes:
    docker = shutil.which("docker")
    if not docker:
        raise TemplateError(503, "Isolated LaTeX compilation requires a local Linux Docker engine and the FRIDAY compiler image.")
    host = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
    command = [docker, "--host", host]
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("DOCKER_")}
    name = f"friday-resume-{uuid4().hex}"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # Only the composed source crosses stdin. The compiler has no bind mounts and writes to a bounded tmpfs.
    if not _active.acquire(blocking=False):
        raise TemplateError(409, "A resume is already compiling. Try again after it finishes.")
    try:
        try:
            result = subprocess.run([
                *command, "run", "--interactive", "--rm", "--name", name, "--pull=never",
                "--network=none", "--read-only", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--user=65534:65534", "--pids-limit=16",
                "--memory=256m", "--memory-swap=256m", "--cpus=1", "--log-driver=none",
                "--ipc=none", "--tmpfs=/work:rw,noexec,nosuid,nodev,size=24m,uid=65534,gid=65534,mode=0700",
                IMAGE, *(f"{start}--{end}" for start, end in fixed_frames),
            ], input=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25,
               creationflags=flags, env=environment)
        except subprocess.TimeoutExpired:
            try:
                subprocess.run([*command, "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=5, creationflags=flags, env=environment)
            except (OSError, subprocess.TimeoutExpired):
                pass
            raise TemplateError(504, "LaTeX compilation timed out. Shorten the content or check the template for slow macros.") from None
        except OSError:
            raise TemplateError(503, "The local isolated compiler could not be started.") from None
    finally:
        _active.release()
    if result.returncode == 42:
        raise TemplateError(422, "A template package or class is missing from the offline image. Use a supported package or rebuild the image with the required dependency.")
    if result.returncode == 43:
        raise TemplateError(422, "pdfLaTeX rejected the document. Check template syntax, font and character support, and required package options.")
    if result.returncode == 44:
        raise TemplateError(422, "Text exceeds a LaTeX box. Shorten a resume slot or choose a template with more room.")
    if result.returncode == 45:
        raise TemplateError(504, "LaTeX compilation timed out. Shorten the content or check the template for slow macros.")
    if result.returncode:
        raise TemplateError(503, "The isolated compiler did not finish. Check the local Linux Docker engine, image, and resource limits.")
    return result.stdout


def _local_open_view(action, reader) -> bool:
    if not isinstance(action, DictionaryObject) or set(action) != {"/S", "/D"} or action.get("/S") != "/GoTo":
        return False
    destination = action.get("/D")
    if not isinstance(destination, ArrayObject) or len(destination) < 2:
        return False
    page, view, *coordinates = destination
    lengths = {"/Fit": 0, "/FitB": 0, "/FitH": 1, "/FitV": 1, "/FitBH": 1, "/FitBV": 1, "/FitR": 4, "/XYZ": 3}
    return (isinstance(page, IndirectObject) and any(page == item.indirect_reference for item in reader.pages)
            and isinstance(view, NameObject) and lengths.get(view) == len(coordinates)
            and all(isinstance(value, NullObject) or isinstance(value, (NumberObject, FloatObject))
                    and math.isfinite(float(value)) for value in coordinates))


def validate_pdf(pdf: bytes) -> int:
    if len(pdf) > MAX_PDF or not pdf.startswith(b"%PDF-"):
        raise TemplateError(422, "The compiler output is missing, too large, or invalid.")
    try:
        reader = PdfReader(BytesIO(pdf), strict=True)
        if reader.is_encrypted:
            raise ValueError
        objects = [reader.trailer]
        seen = set()
        remaining = 20_000
        blocked = {
            "/AA", "/JavaScript", "/JS", "/Launch", "/AcroForm", "/EmbeddedFiles",
            "/EF", "/AF", "/RichMedia", "/XFA", "/SubmitForm", "/Movie", "/Sound", "/Rendition",
        }
        while objects:
            value = objects.pop()
            remaining -= 1
            if remaining < 0:
                raise ValueError
            if isinstance(value, IndirectObject):
                key = (value.idnum, value.generation)
                if key not in seen:
                    seen.add(key)
                    objects.append(value.get_object())
            elif isinstance(value, DictionaryObject):
                if blocked.intersection(value) or ("/F" in value and "/Length" in value):
                    raise ValueError
                if "/OpenAction" in value and (value is not reader.root_object or not _local_open_view(value["/OpenAction"], reader)):
                    raise ValueError
                if "/A" in value:
                    action = value["/A"]
                    if (value.get("/Subtype") != "/Link" or not isinstance(action, DictionaryObject)
                            or action.get("/S") != "/URI" or "/Next" in action
                            or not str(action.get("/URI", "")).startswith(("https://", "http://", "mailto:"))):
                        raise ValueError
                objects.extend(value.values())
            elif isinstance(value, ArrayObject):
                objects.extend(value)
        pages = len(reader.pages)
        if pages < 1:
            raise ValueError
        return pages
    except Exception:
        raise TemplateError(422, "The generated PDF could not be validated or contains unsupported PDF features.") from None


def pdf_text(pdf: bytes) -> str:
    """Extract text from a PDF that has already passed validate_pdf."""
    try:
        reader = PdfReader(BytesIO(pdf), strict=True)
        parts = []
        remaining = 256_000
        for page in reader.pages:
            stream = page.get_contents()
            if stream and len(stream.get_data()) > remaining:
                return ""
            if stream:
                remaining -= len(stream.get_data())
            parts.append(page.extract_text() or "")
        return "\n".join(parts)
    except Exception:
        return ""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

MAX_SOURCE_BYTES = 256 * 1024
MAX_SLOTS = 96
KEY = r"[a-z][a-z0-9_-]{0,39}"
SLOT = re.compile(rf"<<FRIDAY:({KEY})>>")
_LEX = re.compile(r"\\(?:[A-Za-z@]+|[^\r\n])|(?P<comment>%[^\r\n]*)")
_DIRECTIVE = re.compile(rf"^[ \t]*%[ \t]*FRIDAY:(sections|end-sections|section[ \t]+({KEY}))[ \t]*(?:\r?\n|\r|$)")
_HEADING = re.compile(r"^[ \t]*\\section\*?[ \t]*\{((?:[^{}\\%\r\n]|\\[&%#_$]){1,100})\}[ \t]*(?:%[^\r\n]*)?(?:\r?\n|\r|$)")
_ITEM = re.compile(r"^[ \t]*\\item[ \t]+(?P<text>[^{}\r\n]+?)[ \t]*(?:\r?\n|\r|$)")
_BANNED = frozenset("""
    input include includeonly openin openout closein closeout read readline write immediate newread newwrite
    shellescape write18 directlua latelua luaexec luadirect special pdfobj pdffiledump pdfximage pdfrefximage
    pdffilesize pdfmdfivesum catcode endlinechar escapechar scantokens csname endcsname everyjob everypar
    everyeof usepackagewithoptions iffileexists inputiffileexists includegraphics graphicspath bibliography
    addbibresource verb verbatim verbinput lstinputlisting minted externaldocument catchfile readfile
    filecontents filecontentsdef embedfile attachfile
""".split())
_MACRO = {"newcommand", "providecommand", "renewcommand"}
_LAYOUT_REDEFINITIONS = {"familydefault", "baselinestretch", "labelitemi", "labelitemii"}
_CLASSES = {"article", "extarticle", "moderncv"}
_PACKAGES = frozenset("""
    geometry xcolor color hyperref enumitem titlesec tabularx array microtype fontenc inputenc
    lmodern sourcesanspro helvet times mathptmx parskip ragged2e babel fancyhdr fontawesome fontawesome5
    amsmath amssymb charter newtxtext newtxmath multicol setspace needspace iftex
""".split())
_ENVIRONMENTS = frozenset("""
    document center flushleft flushright itemize enumerate description tabular tabularx minipage
    multicols samepage quote quotation trivlist adjustwidth
""".split())
_COMMANDS = frozenset("""
    begin end documentclass usepackage RequirePackage geometry hypersetup definecolor color textcolor colorbox
    par noindent indent newline linebreak nopagebreak pagebreak newpage clearpage hfill vfill hfil vfil
    hspace vspace smallskip medskip bigskip rule hrule hrulefill parbox makebox mbox raisebox fbox
    setlength addtolength setcounter newlength newcounter stepcounter
    section subsection subsubsection paragraph title author date maketitle name address phone email social
    moderncvstyle moderncvcolor moderncvicons makecvtitle cvitem cventry
    textbf textmd textit textsl textup textsc textnormal textrm textsf texttt emph underline
    bfseries mdseries itshape slshape upshape scshape rmfamily sffamily ttfamily normalfont
    tiny scriptsize footnotesize small normalsize large Large LARGE huge Huge
    raggedright raggedleft centering justify selectfont fontsize fontfamily fontseries fontshape
    item setlist labelitemi labelitemii labelenumi labelenumii hline cline multicolumn arraybackslash
    pagestyle thispagestyle pagenumbering fancyhf fancyhead fancyfoot thepage
    titlespacing titleformat titlerule textwidth linewidth paperwidth paperheight textheight tabcolsep
    parindent parskip itemsep topsep leftmargin arraystretch headrulewidth footrulewidth
    familydefault sfdefault rmdefault ttdefault baselinestretch
    href url nolinkurl protect LaTeX TeX textendash textemdash textbullet textbackslash
    textasciitilde textasciicircum textbar textless textgreater textunderscore
    quad qquad enspace thinspace ldots dots cdot circ bullet ensuremath
    urlstyle raggedbottom hyphenpenalty exhyphenpenalty emergencystretch unskip ignorespaces
    fcolorbox dimexpr fboxsep fboxrule relax
""".split())
_TEXT_ARGUMENTS = {
    **dict.fromkeys("textbf textmd textit textsl textup textsc textnormal textrm textsf texttt emph underline mbox fbox makebox".split(), {0}),
    "textcolor": {1}, "colorbox": {1}, "href": {1}, "parbox": {1}, "raisebox": {1}, "multicolumn": {2},
}
_ARGUMENT_COUNTS = {
    **dict.fromkeys("documentclass usepackage RequirePackage begin end geometry hypersetup color hspace vspace section subsection subsubsection paragraph title author date moderncvstyle moderncvcolor moderncvicons pagestyle thispagestyle pagenumbering url nolinkurl ensuremath linebreak nopagebreak pagebreak setlist labelenumi labelitemi labelitemii cline fancyhf fancyhead fancyfoot titleformat titlespacing".split(), 1),
    **dict.fromkeys("name phone email social setlength addtolength setcounter rule fontsize".split(), 2),
    "definecolor": 3, "address": 3, "cventry": 6, "cvitem": 2, "newcommand": 2, "providecommand": 2, "renewcommand": 2,
    "titlespacing": 4, "titleformat": 5, "newlength": 1, "newcounter": 1, "stepcounter": 1,
    "urlstyle": 1, "fcolorbox": 3,
    **{command: max(indices) + 1 for command, indices in _TEXT_ARGUMENTS.items()},
}
_ESCAPES = {
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%", "$": r"\$", "&": r"\&",
    "#": r"\#", "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
    "<": r"\textless{}", ">": r"\textgreater{}",
}
_UNESCAPE = re.compile("|".join(re.escape(value) for value in _ESCAPES.values()))
_UNESCAPES = {value: key for key, value in _ESCAPES.items()}


@dataclass(frozen=True)
class Issue:
    kind: str
    line: int
    message: str


@dataclass(frozen=True)
class Span:
    key: str
    start: int
    end: int


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    start: int
    end: int


@dataclass(frozen=True)
class Inspection:
    issues: list[Issue]
    slots: list[Span]
    sections: list[Section]
    region: tuple[int, int, int, int] | None
    suggestions: list[Span]
    headings: list[Span]
    body: tuple[int, int] | None
    protected: list[tuple[int, int]]
    masked: str
    content_suggestions: list[Span] | None = None

    @property
    def blocked(self) -> bool:
        return any(issue.kind == "unsafe" for issue in self.issues)

    @property
    def ready(self) -> bool:
        return bool(self.slots and not self.issues)


def escape_text(value: str) -> str:
    return "".join(_ESCAPES.get(char, char) for char in value)


def literal_text(value: str) -> str | None:
    decoded = _UNESCAPE.sub(lambda match: _UNESCAPES[match[0]], value)
    if not decoded.strip() or len(decoded) > 4000 or any(ord(char) < 32 for char in decoded):
        return None
    return decoded if escape_text(decoded) == value else None


def _arguments(masked: str, start: int, braces: dict[int, int], count: int) -> list[tuple[int, int, bool]]:
    args = []
    cursor = start + (start < len(masked) and masked[start] == "*")
    required = 0
    while required < count and len(args) < 12:
        while cursor < len(masked) and masked[cursor] in " \t\r\n":
            cursor += 1
        if cursor >= len(masked):
            break
        if masked[cursor] == "{" and cursor in braces:
            end = braces[cursor]
            args.append((cursor + 1, end, False))
            cursor = end + 1
            required += 1
        elif masked[cursor] == "[":
            end = cursor + 1
            depth = 1
            while end < len(masked):
                if masked[end] == "]":
                    depth -= 1
                    if not depth:
                        break
                elif masked[end] == "[":
                    depth += 1
                end = braces[end] + 1 if end in braces else end + 1
            if end == len(masked) or masked[end] != "]":
                break
            args.append((cursor + 1, end, True))
            cursor = end + 1
        else:
            break
    return args


def _overlaps(start: int, end: int, protected: list[tuple[int, int]]) -> bool:
    return any(start < high and end > low for low, high in protected)


def _inside(start: int, end: int, body: tuple[int, int] | None) -> bool:
    return body is not None and body[0] <= start < end <= body[1]


_CONTENT_CATEGORIES = {
    "coursework": r"coursework|courses|subjects",
    "skill": r"skills?|competenc(?:y|ies)|tools and technologies",
    "project": r"projects?|portfolio",
    "experience": r"experience|employment|internships?",
    "certification": r"certifications?|credentials|licenses?",
    "achievement": r"achievements?|awards|hono[u]?rs|accomplishments",
}
_PIPE_WRAPPER = re.compile(
    r"\s*\\unskip\s*\\hspace\{[^{}\\]+\}\s*"
    r"\{\s*\\color\{[A-Za-z][A-Za-z0-9-]*\}\s*\\textbar\s*\}\s*"
    r"\\hspace\{[^{}\\]+\}\s*\\ignorespaces\s*"
)
_LITERAL_RUN = re.compile(r"(?:[^\\{}%$&#_^~<>\r\n]|\\[{}%$&#_]|"
                          r"\\(?:textbackslash|textasciitilde|textasciicircum|textless|textgreater)\{\})+")
_LABEL = re.compile(r"\s*(?:\\item[ \t]+|\\noindent[ \t]*)?\\textbf\{([^{}\r\n]+)\}[ \t]*")
_IDENTITY_HEADING = re.compile(r"\b(?:contact|personal details|authorization|authorisation|objective|profile)\b", re.I)
_FIXED_FRAME = re.compile(
    r"^[ \t]*\\noindent[ \t]*\r?\n[ \t]*\\fcolorbox\{[A-Za-z][A-Za-z0-9-]*\}"
    r"\{[A-Za-z][A-Za-z0-9-]*\}\{[ \t]*\r?\n[ \t]*\\parbox(?:\[[a-z0-9.]+(?:pt)?\]){0,3}"
    r"\{\s*\\dimexpr\s*\\textwidth\s*-\s*2\\fboxsep\s*-\s*2\\fboxrule\s*\\relax\s*\}\{"
    r"(?:(?!\r?\n[ \t]*\r?\n|\\par\b|<<FRIDAY)[\s\S]){1,1000}?"
    r"^[ \t]*\}[ \t]*\r?\n[ \t]*\}[ \t]*\r?\n(?=[ \t]*\r?\n)",
    re.MULTILINE,
)


def fixed_frame_ranges(source: str, master: str) -> tuple[tuple[int, int], ...]:
    """Locate unchanged full-width decorative frame paragraphs from the pinned master."""
    frames = {match[0] for match in _FIXED_FRAME.finditer(master)}
    return tuple((source.count("\n", 0, match.start()) + 1, source.count("\n", 0, match.end()) + 1)
                 for match in _FIXED_FRAME.finditer(source) if match[0] in frames)


def _content_spans(source, masked, body, headings, protected, separator_names, title_macros, braces):
    if not body or not headings:
        return []
    separators = re.compile(r"(?<!\\)\||\\(?:" + "|".join(sorted(separator_names | {"textbar"})) + r")(?![A-Za-z@])")
    suggestions, counts = [], {}

    def add(category, start, end):
        local_protected = []
        for token in _LEX.finditer(masked, start, end):
            # Exclude command names from literal matching. Canonical text escapes remain intact.
            if token[0] not in _UNESCAPES and not any(masked.startswith(escape, token.start()) for escape in _UNESCAPES):
                local_protected.append(token.span())
        for match in _LITERAL_RUN.finditer(source, start, end):
            text = match[0].strip(" \t")
            a = match.start() + len(match[0]) - len(match[0].lstrip(" \t"))
            b = a + len(text)
            if (not any(char.isalnum() for char in text) or SLOT.search(text) or literal_text(text) is None
                    or _overlaps(a, b, protected) or _overlaps(a, b, local_protected)):
                continue
            counts[category] = counts.get(category, 0) + 1
            suggestions.append(Span(f"{category}-{counts[category]}", a, b))

    for heading, next_start in zip(headings, [*(item.start for item in headings[1:]), body[1]]):
        title = heading.key.casefold()
        if _IDENTITY_HEADING.search(title):
            continue
        category = next((key for key, pattern in _CONTENT_CATEGORIES.items() if re.search(rf"\b(?:{pattern})\b", title)), None)
        offset = heading.end
        pending = None
        for line in masked[offset:next_start].splitlines(keepends=True):
            start, end = offset, offset + len(line.rstrip("\r\n"))
            offset += len(line)
            label = _LABEL.match(line)
            matched_coursework = bool(label and re.search(r"\b(?:coursework|courses)\b", label[1], re.I))
            pipe = list(separators.finditer(masked, start, end))
            bullet = re.match(r"\s*\\item(?:\[[^\]\r\n]*\])?(?=\s|\\|$)\s*", line)
            command = re.match(r"\s*\\([A-Za-z]+)", line)
            if category in {"project", "certification", "experience", "achievement"} and command and command[1] in title_macros:
                args = _arguments(masked, start + command.end(), braces, 1)
                if args and not args[0][2] and args[0][1] <= next_start:
                    a, b, _ = args[0]
                    if literal_text(source[a:b]) is not None:
                        for separator in separators.finditer(masked, a, b):
                            add(f"{category}-title", a, separator.start())
                            a = separator.end()
                        add(f"{category}-title", a, b)
                pending = None
                continue
            if matched_coursework or pending == "coursework":
                target = "coursework"
            elif (pending == "skill" or category == "skill" and (pipe or label or bullet)
                  or category is None and any(part[0][1:] in separator_names for part in pipe)):
                target = "skill"
            elif bullet and category in _CONTENT_CATEGORIES:
                target = category
            else:
                pending = None
                continue
            text_start = start + (label.end() if label and (matched_coursework or target == "skill") else bullet.end() if bullet else 0)
            before = len(suggestions)
            for separator in pipe:
                if separator.start() >= text_start:
                    add(target, text_start, separator.start())
                    text_start = separator.end()
            add(target, text_start, end)
            continuation = bool(pipe and not masked[pipe[-1].end():end].strip())
            pending = target if (label and len(suggestions) == before) or continuation else None
    return suggestions[:MAX_SLOTS]


def inspect_source(source: str) -> Inspection:
    issues: list[Issue] = []
    slots: list[Span] = []
    sections: list[Section] = []
    headings: list[Span] = []
    suggestions: list[Span] = []
    protected: list[tuple[int, int]] = []
    body = region = None
    offsets = [0]
    lines = source.splitlines(keepends=True)
    if len(lines) > 3500:
        return Inspection([Issue("unsafe", 1, "The template has too many source lines.")], [], [], None, [], [], None, [], "")
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def report(kind: str, offset: int, message: str) -> None:
        # Keep the API bounded while ensuring blocked input cannot be hidden by earlier issues.
        issue = Issue(kind, bisect_right(offsets, offset), message)
        if len(issues) < 50:
            issues.append(issue)
        elif kind == "unsafe" and not any(existing.kind == "unsafe" for existing in issues):
            issues[-1] = issue

    if not source or any(ord(char) < 32 and char not in "\r\n\t" or 0x7F <= ord(char) < 0xA0 for char in source):
        report("unsafe", 0, "Use plain UTF-8 LaTeX source without control characters.")
    if "^^" in source:
        report("unsafe", source.index("^^"), "TeX character-code notation is unsupported.")
    mask = list(source)
    for token in _LEX.finditer(source):
        if token.group("comment"):
            start, end = token.span()
            mask[start:end] = " " * (end - start)
            protected.append((start, end))
    masked = "".join(mask)
    commands = list(_LEX.finditer(masked))
    if len(commands) > 4500 or masked.count("{") > 6000:
        return Inspection([Issue("unsafe", 1, "The template exceeds the static syntax inspection limit.")], [], [], None, [], [], None, [], "")
    braces: dict[int, int] = {}
    opened: list[int] = []
    position = 0
    for token in commands:
        for index in range(position, token.start()):
            if masked[index] == "{":
                opened.append(index)
            elif masked[index] == "}":
                if opened:
                    braces[opened.pop()] = index
                else:
                    report("syntax", index, "Unexpected closing brace.")
        position = token.end()
    for index in range(position, len(masked)):
        if masked[index] == "{":
            opened.append(index)
        elif masked[index] == "}":
            if opened:
                braces[opened.pop()] = index
            else:
                report("syntax", index, "Unexpected closing brace.")
    if opened:
        report("syntax", opened[-1], "Unclosed brace.")

    body_start = None
    env_stack: list[tuple[str, int]] = []
    nested: list[tuple[int, int]] = []
    declared: dict[str, tuple[int, set[int]]] = {}
    separator_names: set[str] = set()
    title_macros: set[str] = set()
    heading_macros: set[str] = set()
    class_count = 0
    for token in commands:
        name = token[0][1:]
        if not name or not name[0].isalpha() and name != "@":
            continue
        if name.casefold() in _BANNED or name.casefold().startswith(("pdfextension", "shell", "openout", "directlua")):
            report("unsafe", token.start(), f"Blocked LaTeX command \\{name}.")
            continue
        count, text_arguments = declared.get(name, (_ARGUMENT_COUNTS.get(name, 0), _TEXT_ARGUMENTS.get(name, set())))
        args = _arguments(masked, token.end(), braces, count)
        required = [(a, b) for a, b, optional in args if not optional]
        first = masked[slice(*required[0])].strip() if required else ""
        environment_arguments = {"minipage": 2, "tabular": 2, "tabularx": 3, "multicols": 2, "adjustwidth": 3}
        if name == "begin" and first in environment_arguments:
            args = _arguments(masked, token.end(), braces, environment_arguments[first])
            required = [(a, b) for a, b, optional in args if not optional]
        if name in _MACRO and body_start is None:
            target = re.fullmatch(r"\\([A-Za-z]+)", first)
            if name == "renewcommand":
                if not target or target[1] not in _LAYOUT_REDEFINITIONS or len(required) != 2 or any(optional for _, _, optional in args):
                    report("unsupported", token.start(), "Only fixed layout commands may be redefined.")
            elif (target and target[1] not in _COMMANDS | _MACRO and target[1] not in declared
                    and target[1].casefold() not in _BANNED and len(required) >= 2):
                body_text = masked[slice(*required[1])]
                options = [masked[start:end].strip() for start, end, optional in args if optional]
                count = int(options[0]) if options and re.fullmatch(r"[0-9]", options[0]) else 0
                wrapper = r"\\(?:textbf|textit|textsc|textsf|textnormal|emph|mbox)\s*\{\s*#1\s*\}"
                editable = {0} if count == 1 and len(options) == 1 and re.fullmatch(
                    rf"\s*(?:\\item\s*)?(?:{wrapper}|\\textcolor\s*\{{[A-Za-z][A-Za-z0-9-]*\}}\s*\{{\s*{wrapper}\s*\}})\s*",
                    body_text,
                ) else set()
                if len(options) == 1 and body_text.count("#1") == 1:
                    if count == 2 and re.match(r"\s*\\noindent\s*\\textbf\s*\{\s*#1\s*\}\s*\\hfill\b", body_text):
                        heading_macros.add(target[1])
                        title_macros.add(target[1])
                    elif count == 3:
                        forwarded = re.match(r"\s*\\([A-Za-z]+)\s*\{\s*#1\s*\}\s*\{\s*#3\s*\}", body_text)
                        if forwarded and forwarded[1] in heading_macros:
                            title_macros.add(target[1])
                    if target[1] in title_macros:
                        editable = {0}
                declared[target[1]] = (count, editable)
                if not options and _PIPE_WRAPPER.fullmatch(body_text):
                    separator_names.add(target[1])
            else:
                report("unsupported", token.start(), "Use a simple named macro with an explicit definition.")
        elif name not in _COMMANDS and name not in declared:
            report("unsupported", token.start(), f"Unsupported LaTeX command \\{name}.")
        index = 0
        for start, end, optional in args:
            if optional or index not in text_arguments:
                protected.append((start, end))
            index += int(not optional)
        if name == "documentclass":
            class_count += 1
            if first not in _CLASSES:
                report("unsupported", token.start(), "Use a supported built-in document class.")
        if name in ("usepackage", "RequirePackage") and (
            not first or not {part.strip() for part in first.split(",")} <= _PACKAGES
        ):
            report("unsupported", token.start(), "This package declaration includes an unsupported package.")
        if name in ("documentclass", "usepackage", "RequirePackage"):
            for a, b, optional in args:
                if re.search(r"[/\\]|\.\.", masked[a:b]):
                    report("unsafe", a, "Package or class paths are blocked.")
        if name in ("href", "url", "nolinkurl") and not re.fullmatch(r"(?:https://|mailto:|tel:)[^{}\\\s]+", first):
            report("unsupported", token.start(), "Use a literal HTTPS, mailto, or telephone link destination.")
        if name == "urlstyle" and first not in {"same", "rm", "sf", "tt"}:
            report("unsupported", token.start(), "Use a built-in URL font style.")
        if name in ("begin", "end"):
            if first.casefold() in _BANNED:
                report("unsafe", token.start(), "File-backed or executable environments are blocked.")
            elif first not in _ENVIRONMENTS:
                report("unsupported", token.start(), "Unsupported LaTeX environment.")
            if name == "begin":
                if first == "document":
                    if body_start is not None or env_stack:
                        report("syntax", token.start(), "Use one top-level document environment.")
                    elif required:
                        body_start = required[0][1] + 1
                env_stack.append((first, token.start()))
            elif not env_stack or env_stack[-1][0] != first:
                report("syntax", token.start(), "Environment closing tag does not match.")
            else:
                environment, start = env_stack.pop()
                if environment == "document" and body_start is not None:
                    body = (body_start, token.start())
                elif required:
                    nested.append((start, required[0][1] + 1))
    if class_count != 1 or body is None or env_stack:
        report("syntax", 0, "Include one document class and a balanced document environment.")

    seen = set()
    for match in SLOT.finditer(masked):
        start, end = match.span()
        key = match[1]
        if key in seen or len(seen) >= MAX_SLOTS:
            report("syntax", start, "Slot names must be unique, with at most 64 slots.")
        elif (not _inside(start, end, body) or _overlaps(start, end, protected)
              or re.search(r"\\[A-Za-z@]*\Z", masked[max(0, start - 80):start])):
            report("syntax", start, "Place slots in document text, separated from commands and layout arguments.")
        else:
            slots.append(Span(key, start, end))
        seen.add(key)
    for marker in re.finditer(r"<<FRIDAY", masked):
        if SLOT.match(masked, marker.start()) is None:
            report("syntax", marker.start(), "Malformed content slot.")

    directives: list[tuple[str, str | None, int, int]] = []
    for line, start in zip(lines, offsets):
        end = start + len(line)
        top_level = _inside(start, end, body) and not _overlaps(start, end, nested) and not any(
            opening < start < closing for opening, closing in braces.items()
        )
        marker = _DIRECTIVE.fullmatch(line)
        if marker:
            if top_level:
                directives.append((marker[1], marker[2], start, end))
            else:
                report("syntax", start, "Keep section markers on their own lines at document level.")
        elif top_level and (heading := _HEADING.fullmatch(line)):
            headings.append(Span(literal_text(heading[1].strip()) or heading[1].strip(), start, end))
        elif _inside(start, end, body) and (item := _ITEM.fullmatch(line)):
            a, b = start + item.start("text"), start + item.end("text")
            if not _overlaps(a, b, protected) and literal_text(source[a:b]) is not None:
                suggestions.append(Span(f"item-{len(suggestions) + 1}", a, b))
    if directives:
        first, last = directives[0], directives[-1]
        entries = directives[1:-1]
        keys = [row[1] for row in entries]
        if (first[0] != "sections" or last[0] != "end-sections" or not entries or len(entries) > 24
                or None in keys or len(set(keys)) != len(keys) or source[first[3]:entries[0][2]].strip()):
            report("syntax", first[2], "Use one section group with unique IDs and up to 24 section markers.")
        else:
            region = first[2], first[3], entries[0][2], last[3]
            for (_, key, _, start), next_marker in zip(entries, [*entries[1:], last]):
                end = next_marker[2]
                heading = _HEADING.match(source[start:end].splitlines(keepends=True)[0]) if end > start else None
                sections.append(Section(key or "", heading[1].strip() if heading else key or "", start, end))
    unavailable = [*protected, *((slot.start, slot.end) for slot in slots)]
    return Inspection(issues, slots, sections, region, suggestions[:MAX_SLOTS], headings, body, protected, masked,
                      _content_spans(source, masked, body, headings, unavailable, separator_names, title_macros, braces))


def compose(source: str, analysis: Inspection, content: dict[str, str], order: list[str], included: set[str]) -> str:
    def fill(start: int, end: int) -> str:
        parts = []
        for slot in analysis.slots:
            if start <= slot.start and slot.end <= end:
                parts.extend((source[start:slot.start], escape_text(content[slot.key])))
                start = slot.end
        parts.append(source[start:end])
        return "".join(parts)

    if analysis.region is None:
        return fill(0, len(source))
    sections = {section.key: section for section in analysis.sections}
    start, gap_start, gap_end, end = analysis.region
    return fill(0, start) + fill(gap_start, gap_end) + "".join(
        fill(sections[key].start, sections[key].end) for key in order if key in included
    ) + fill(end, len(source))

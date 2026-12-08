"""Fill a network-isolated form snapshot using confirmed application data."""
from collections import Counter
from datetime import date
import re

from playwright.async_api import Error as PlaywrightError


_DIRECT = {
    "full_name": {"full name", "legal name"},
    "preferred_name": {"preferred name"},
    "email": {"email", "e-mail", "email address", "contact email"},
    "phone": {"phone", "phone number", "telephone", "contact phone"},
    "country_of_residence": {"country of residence", "current country of residence"},
    "work_authorization": {"are you authorized to work in this country", "are you legally authorized to work in this country"},
    "sponsorship": {"do you require sponsorship", "will you require sponsorship"},
}
_COMPONENTS = {
    "address": {"residential address": "address_line1", "street address": "address_line1"},
    "education": {"school": "university", "university": "university", "degree": "degree", "graduation date": "graduation_date"},
    "experience": {"employer": "organization"},
    "links": {"linkedin": "linkedin", "linkedin profile": "linkedin", "linkedin url": "linkedin",
              "github": "github", "github link": "github", "github url": "github",
              "portfolio": "portfolio", "portfolio url": "portfolio"},
}
_DOCUMENTS = {"resume": "resume", "résumé": "resume", "cv": "resume", "resume/cv": "resume",
              "resume / cv": "resume", "upload resume": "resume", "attach resume": "resume",
              "cover letter": "letter", "upload cover letter": "letter"}


def _label(value):
    return " ".join(value.casefold().strip(" *?:").split())


def _single_value(field, value):
    label = _label(field["label"])
    standard = field["standard"]
    if not field["explicit"]:
        return None
    if standard in _DIRECT and label in _DIRECT[standard]:
        return value if isinstance(value, (str, bool)) else None
    component = _COMPONENTS.get(standard, {}).get(label)
    if component:
        # A street-address control must not silently drop a confirmed second line.
        if standard == "address":
            return value.get(component) if isinstance(value, dict) and not value.get("address_line2") else None
        if isinstance(value, list) and len(value) == 1:
            choices = value[0].get(component, [])
            return choices[0] if len(choices) == 1 else None
    if field["mapping"] == "screening" and isinstance(value, str):
        return value
    return None


def _control(page, index):
    return page.locator(f'[data-friday-control="{index}"]')


async def _set_value(page, field, value):
    kind = field["type"]
    if field["custom_validation"]:
        return False
    control = _control(page, field["control"])
    if kind == "radio":
        if not field["context"] or len(field["members"]) < 2:
            return False
        answer = "yes" if value is True else "no" if value is False else _label(value)
        candidates = [member["index"] for member in field["members"] if _label(member["label"]) == answer]
        if len(candidates) != 1:
            return False
        return await _control(page, candidates[0]).evaluate("""node => {
            if (!node.matches('input[type=radio]:enabled')) return false
            node.checked = true
            if (node.validity.valid) return true
            node.checked = false
            return false
        }""")
    if kind == "checkbox":
        if type(value) is not bool or field["required"] and not value:
            return False
        return await control.evaluate("""(node, checked) => {
            if (!node.matches('input[type=checkbox]:enabled')) return false
            node.checked = checked
            return node.validity.valid
        }""", value)
    if kind == "select-one":
        answer = "yes" if value is True else "no" if value is False else _label(value)
        return await control.evaluate(r"""(node, answer) => {
            if (!node.matches('select:enabled') || node.multiple) return false
            const normalized = text => text.toLowerCase().trim().replace(/\s+/g, ' ')
            const options = [...node.options].filter(option =>
                !option.matches(':disabled') && !option.hidden && normalized(option.label) === answer)
            if (options.length !== 1) return false
            node.selectedIndex = options[0].index
            if (node.validity.valid) return true
            node.selectedIndex = -1
            return false
        }""", answer)
    if kind not in ("text", "email", "tel", "url", "number", "date", "textarea") or not isinstance(value, str):
        return False
    if kind == "date":
        try:
            if date.fromisoformat(value).isoformat() != value:
                return False
        except ValueError:
            return False
    if not value or len(value) > 5000 or (kind != "textarea" and any(char in value for char in "\r\n")):
        return False
    return await control.evaluate("""(node, value) => {
        if (!node.matches('input:enabled,textarea:enabled') || node.readOnly) return false
        if ((node.maxLength >= 0 && value.length > node.maxLength) ||
            (node.minLength >= 0 && value.length < node.minLength)) return false
        node.value = value
        if (node.value === value && node.validity.valid) return true
        node.value = ''
        return false
    }""", value)


async def _attach(page, field, kind, document):
    control = _control(page, field["control"])
    accepts = await control.evaluate("""node => node.matches('input[type=file]:enabled') && (
        !node.accept || node.accept.split(',').some(item => ['.pdf','application/pdf'].includes(item.trim().toLowerCase()))
    )""")
    if not accepts:
        return "unsupported_file"
    status, data = await document(kind)
    if status != "approved":
        return "document_" + status
    await control.set_input_files({"name": "resume.pdf" if kind == "resume" else "cover-letter.pdf",
                                   "mimeType": "application/pdf", "buffer": data}, timeout=2000)
    return "attached"


async def fill_preview(page, report, values, document):
    fields = report["fields"]
    files = Counter(_DOCUMENTS.get(_label(field["label"])) for field in fields if field["type"] == "file")
    # Keep every action local, even when the original uses implicit submission.
    await page.locator("body").evaluate("""body => {
        body.prepend(Object.assign(document.createElement('h1'), {textContent: 'FRIDAY local preview'}))
        for (const node of body.querySelectorAll('button,input[type=submit],input[type=image],input[type=reset]')) node.disabled = true
        for (const select of body.querySelectorAll('select')) select.selectedIndex = -1
    }""")
    for field in fields:
        result = field["availability"]
        try:
            if field["mapping"] == "document":
                kind = _DOCUMENTS.get(_label(field["label"]))
                result = await _attach(page, field, kind, document) if field["explicit"] and kind and files[kind] == 1 else "ambiguous"
                if result == "attached":
                    field["document_kind"] = kind
            elif field["control"] in values:
                value = _single_value(field, values[field["control"]])
                result = ("filled" if await _set_value(page, field, value) else "validation_required") if value is not None else "ambiguous"
        except PlaywrightError:
            result = "field_error"
        finally:
            field["fill_status"] = result
    await page.locator("body").evaluate("body => { body.inert = true }")
    filled = sum(field["fill_status"] in ("filled", "attached") for field in fields)
    remaining_steps = report["multi_step"] and not report["step_count"]
    report["completion"] = {
        "filled": filled,
        "remaining_steps": remaining_steps,
        "unresolved": [index for index, field in enumerate(fields) if field["fill_status"] not in ("filled", "attached")],
        "required_unresolved": sum(field["required"] and field["fill_status"] not in ("filled", "attached") for field in fields),
    }

"""The names a project.yml may use: pubdoc's exporters, checkers and
places. Templates are not among them: a layout's template is a directory of
the repository that uses it.

A project only picks and configures these; what each one does lives in
pubdoc. Checkers and places are declared before they are implemented, so a
project can name the review steps and places it will use: `pubdoc check`
says which are not implemented yet, and does not fail for them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Plugin:
    summary: str
    implemented: bool = False


# Exporters render a part without a template: name -> the formats it makes.
EXPORTERS: dict[str, tuple[str, ...]] = {
    "linkedin": ("text",),
}

# pubdoc builds Typst templates: each makes a PDF.
TEMPLATE_FORMATS = ("pdf",)

CHECKERS: dict[str, Plugin] = {
    "build": Plugin("every variant and layout of the doc builds, with no missing font or reference", True),
    "links": Plugin("every https link answers, and every {pub} role names a publet", True),
    "spelling": Plugin("codespell finds nothing, the project's words.txt aside", True),
    "private-info": Plugin("no private information in a public render"),
}

PLACES: dict[str, Plugin] = {
    "storage": Plugin("storage.sustenaut.eu, with a link in the doc's versions"),
    "pub": Plugin("pub.sustenaut.eu"),
}


def formats(layout: dict) -> tuple[str, ...]:
    """The formats a layout's template or exporter can make."""
    if "template" in layout:
        return TEMPLATE_FORMATS
    return EXPORTERS.get(layout.get("exporter", ""), ())

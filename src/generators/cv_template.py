"""Shared CV template injection helpers.

One place owns header rendering so the AI generation path and the CLI
package path cannot drift: conditional LinkedIn/GitHub links, URL
normalisation, PDF metadata, and the no-hyphenation ATS guard.
"""

import re

# Inserted into every CV preamble. Hyphenation splits compound words at
# line breaks and PDF text extraction then glues them back without the
# hyphen (Container-Umgebungen -> ContainerUmgebungen), which breaks
# exact-match ATS keyword search. Disable it and let lines stretch.
ATS_TEX_GUARD = (
    "\\hyphenpenalty=10000\n"
    "\\exhyphenpenalty=10000\n"
    "\\sloppy\n"
    "\\emergencystretch=3em\n"
    "\\spaceskip=3.8pt plus 1.2pt minus 0pt\\relax\n"
    "\\xspaceskip=3.8pt plus 1.2pt minus 0pt\\relax\n"
)

ARCHETYPE_HEADLINES = {
    "cv_template_backend.tex": "Backend Engineer | Python, FastAPI, APIs",
    "cv_template_data.tex": "Data Engineer | Streaming, ETL, Apache Flink",
    "cv_template_cpp.tex": "C++ Software Engineer | Embedded Linux, Automotive",
    "cv_template_devsecops.tex": "DevOps Engineer | Linux, Docker, CI/CD",
    "cv_template.tex": "Software Engineer",
}


def normalize_profile_url(url: str) -> str:
    """Strip scheme/www/trailing slash so templates can prefix https://."""
    value = str(url or "").strip()
    value = re.sub(r"^https?://", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^www\.", "", value, flags=re.IGNORECASE)
    return value.rstrip("/")


_LATEX_ESCAPE_MAP = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_LATEX_ESCAPE_RE = re.compile(r"[\\{}&%$#_~^]")


def _escape_latex(value: str) -> str:
    """Escape plain text for LaTeX in a single pass without double-escaping braces."""
    return _LATEX_ESCAPE_RE.sub(lambda m: _LATEX_ESCAPE_MAP[m.group(0)], str(value or ""))


def inject_contact_links(content: str, linkedin: str, github: str) -> str:
    """Fill LinkedIn/GitHub placeholders, omitting links the user lacks.

    Supports the current {{USER_LINKS_LINE}} placeholder and the legacy
    per-link \\href{https://{{USER_LINKEDIN}}}{{{USER_LINKEDIN}}} form
    used by private templates, including separator cleanup when a link
    is missing.
    """
    linkedin = normalize_profile_url(linkedin)
    github = normalize_profile_url(github)

    if "{{USER_LINKS_LINE}}" in content:
        links = [
            rf"\href{{https://{url}}}{{{_escape_latex(url)}}}"
            for url in (linkedin, github)
            if url
        ]
        line = r" \quad|\quad ".join(links)
        content = content.replace("{{USER_LINKS_LINE}}", line)

    for placeholder, url in (
        ("{{USER_LINKEDIN}}", linkedin),
        ("{{USER_GITHUB}}", github),
    ):
        if placeholder not in content:
            continue
        if url:
            content = content.replace(placeholder, _escape_latex(url))
            continue
        # Remove the whole \href{https://{{...}}}{{{...}}} construct,
        # then any separator or line break it leaves behind.
        href_re = re.compile(
            r"\\href\{https?://" + re.escape(placeholder) + r"\}\{"
            + re.escape(placeholder) + r"\}"
        )
        content = href_re.sub("", content)
        content = content.replace(placeholder, "")

    # Clean separators orphaned by removed links.
    content = re.sub(r"(\\quad\|\s*\\quad\s*){2,}", r"\\quad|\\quad ", content)
    content = re.sub(r"^\s*\\quad\|\s*\\quad\s*", "", content, flags=re.MULTILINE)
    content = re.sub(r"\\quad\|\s*\\quad\s*(\\\\|\n\s*\n)", r"\1", content)
    content = re.sub(r"[ \t]+\\\\", r"\\\\", content)
    return content


def inject_pdf_metadata(content: str, name: str, title: str) -> str:
    """Fill metadata placeholders or add a hypersetup block if absent."""
    content = content.replace("{{PDF_AUTHOR}}", _escape_latex(name))
    content = content.replace("{{PDF_TITLE}}", _escape_latex(title))
    if "pdftitle" in content or not name:
        return content
    setup = (
        "\\hypersetup{pdftitle={"
        + _escape_latex(title or name)
        + "}, pdfauthor={"
        + _escape_latex(name)
        + "}}\n"
    )
    if r"\begin{document}" in content:
        return content.replace(r"\begin{document}", setup + r"\begin{document}", 1)
    return content


def ensure_ats_tex_guard(content: str) -> str:
    """Add the no-hyphenation guard to a CV tex source if missing.

    Idempotent: a source that already carries the spacing guard only
    gains the hyphenation lines, never a second copy of the guard.
    """
    if r"\hyphenpenalty" in content:
        return content
    if r"\begin{document}" not in content:
        return content
    guard = ATS_TEX_GUARD
    if r"\spaceskip" in content:
        guard = "\\hyphenpenalty=10000\n\\exhyphenpenalty=10000\n"
    return content.replace(r"\begin{document}", guard + r"\begin{document}", 1)

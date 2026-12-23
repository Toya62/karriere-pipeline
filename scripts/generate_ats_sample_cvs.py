"""Generate deterministic EN/DE sample CVs from fake test data and prove PDF text extraction.

Uses the shipped CV template, the real generator helpers (headline, dates,
contact injection, ATS guard) and the ATS ship gate. No LLM is called and no
real personal data is used: the profile is tests/fixtures/ats_visibility/sample_profile.json.

Example (with Tectonic and pdftotext on PATH):
    python scripts/generate_ats_sample_cvs.py --out-dir tests/fixtures/ats_visibility
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.generators.application import _load_template  # noqa: E402
from src.generators.ats_validation import validate_cv_pdf  # noqa: E402
from src.generators.compiler import compile_single_tex, find_latex_compiler  # noqa: E402
from src.generators.cv_template import (  # noqa: E402
    ARCHETYPE_HEADLINES,
    ensure_cv_headline,
    normalize_cv_dates,
    resolve_cv_headline,
)

SAMPLE_PROFILE_PATH = ROOT / "tests" / "fixtures" / "ats_visibility" / "sample_profile.json"
TEMPLATE_NAME = "cv_template_devsecops.tex"

SAMPLE_BODIES = {
    "en": r"""
\section{Professional Summary}
Cloud Engineer with hands-on experience in Python, FastAPI, Docker, Kubernetes, Terraform, AWS, Linux and CI/CD. Builds reliable REST APIs and automated pipelines.

\section{Technical Skills}
\begin{itemize}
  \item \textbf{Languages}: Python, SQL, Bash, C++
  \item \textbf{Backend}: FastAPI, Flask, REST APIs, GraphQL, Microservices, PostgreSQL, Redis
  \item \textbf{DevOps \& Cloud}: Docker, Kubernetes, Terraform, GitLab CI, Jenkins, CI/CD, Linux, Git, AWS, S3, Lambda, IAM, CloudWatch
  \item \textbf{Observability \& Security}: Prometheus, Grafana, Splunk, ELK, OWASP, SIEM, Firewalls
\end{itemize}

\section{Work Experience}
\textbf{Nordlicht Systems GmbH}, Berlin, Germany | \textit{Cloud Engineer} | Jan 2023 -- Present\\[2pt]
\begin{itemize}
  \item \textbf{Backend}: Built FastAPI services with PostgreSQL and Redis in Docker on AWS.
  \item \textbf{Infrastructure}: Deployed Kubernetes workloads with Terraform and GitLab CI pipelines.
  \item \textbf{Observability}: Added Prometheus and Grafana monitoring for CI/CD deployments.
\end{itemize}
\vspace{3pt}

\textbf{Hanseatic Data Labs}, Hamburg, Germany | \textit{Junior Software Engineer} | Jun 2021 -- Dec 2022\\[2pt]
\begin{itemize}
  \item \textbf{APIs}: Developed REST APIs with Python, Flask and SQL.
  \item \textbf{Testing}: Wrote automated tests and documented deployment steps.
\end{itemize}
\vspace{3pt}

\section{Selected Projects}
\needspace{3\baselineskip}
\textbf{Open Deployment Toolkit} | github.com/test-candidate/deploy-toolkit\\
Python, Docker, Terraform, CI/CD\\
Small toolkit that packages services and runs automated deployment checks.

\section{Education}
\textbf{Technische Universität Musterstadt}, Berlin, Germany | \textit{M.Sc. Computer and Systems Engineering} | Oct 2021 -- Feb 2025\\[2pt]
\begin{itemize}
  \item \textbf{Thesis}: Evaluation of container orchestration strategies.
  \item \textbf{Coursework}: Distributed Systems, Software Architecture.
\end{itemize}
\vspace{3pt}

\textbf{Muster University}, Berlin, Germany | \textit{B.Tech Computer Science and Engineering} | Aug 2017 -- Jun 2021

\section{Certifications}
\begin{itemize}
  \item AWS Certified Cloud Practitioner (active)
\end{itemize}

\section{Languages}
English: C1 (Fluent) | German: B2 (Active Development)
""",
    "de": r"""
\section{Profil}
Cloud Engineer mit praktischer Erfahrung in Python, FastAPI, Docker, Kubernetes, Terraform, AWS, Linux und CI/CD. Entwickelt zuverlässige REST APIs und automatisierte Pipelines.

\section{Technische Kenntnisse}
\begin{itemize}
  \item \textbf{Sprachen}: Python, SQL, Bash, C++
  \item \textbf{Backend}: FastAPI, Flask, REST APIs, GraphQL, Microservices, PostgreSQL, Redis
  \item \textbf{DevOps \& Cloud}: Docker, Kubernetes, Terraform, GitLab CI, Jenkins, CI/CD, Linux, Git, AWS, S3, Lambda, IAM, CloudWatch
  \item \textbf{Monitoring \& Sicherheit}: Prometheus, Grafana, Splunk, ELK, OWASP, SIEM, Firewalls
\end{itemize}

\section{Berufserfahrung}
\textbf{Nordlicht Systems GmbH}, Berlin, Deutschland | \textit{Cloud Engineer} | Jan 2023 -- heute\\[2pt]
\begin{itemize}
  \item \textbf{Backend}: FastAPI Services mit PostgreSQL und Redis in Docker auf AWS betrieben.
  \item \textbf{Infrastruktur}: Kubernetes Arbeitslasten mit Terraform und GitLab CI Pipelines ausgerollt.
  \item \textbf{Monitoring}: Prometheus und Grafana Überwachung für CI/CD Deployments eingerichtet.
\end{itemize}
\vspace{3pt}

\textbf{Hanseatic Data Labs}, Hamburg, Deutschland | \textit{Junior Software Engineer} | Jun 2021 -- Dez 2022\\[2pt]
\begin{itemize}
  \item \textbf{APIs}: REST APIs mit Python, Flask und SQL entwickelt.
  \item \textbf{Testing}: Automatisierte Tests geschrieben und Deployment Schritte dokumentiert.
\end{itemize}
\vspace{3pt}

\section{Ausgewählte Projekte}
\needspace{3\baselineskip}
\textbf{Open Deployment Toolkit} | github.com/test-candidate/deploy-toolkit\\
Python, Docker, Terraform, CI/CD\\
Kleines Toolkit, das Services paketiert und automatisierte Deployment Prüfungen ausführt.

\section{Ausbildung}
\textbf{Technische Universität Musterstadt}, Berlin, Deutschland | \textit{M.Sc. Computer and Systems Engineering} | Okt 2021 -- Feb 2025\\[2pt]
\begin{itemize}
  \item \textbf{Masterarbeit}: Bewertung von Container Orchestrierungsstrategien.
  \item \textbf{Vertiefungsfächer}: Verteilte Systeme, Software Architektur.
\end{itemize}
\vspace{3pt}

\textbf{Muster University}, Berlin, Deutschland | \textit{B.Tech Computer Science and Engineering} | Aug 2017 -- Jun 2021

\section{Zertifizierungen}
\begin{itemize}
  \item AWS Certified Cloud Practitioner (aktiv)
\end{itemize}

\section{Sprachen}
Englisch: C1 (Fließend) | Deutsch: B2 (aktiv in Entwicklung)
""",
}


def build_sample_tex(language: str, profile: dict) -> tuple[str, str]:
    """Build a sample CV LaTeX source with the real generator helpers."""
    position = "Cloud Engineer (m/w/d)" if language == "de" else "Cloud Engineer"
    fallback = ARCHETYPE_HEADLINES.get(TEMPLATE_NAME, "Software Engineer")
    headline, _ = resolve_cv_headline(position, fallback)
    loaded = _load_template(
        TEMPLATE_NAME, profile, user_id=42, language=language, headline=headline
    )
    marker = "\n\\section{"
    head = loaded[: loaded.index(marker)]
    tex = head + "\n" + SAMPLE_BODIES[language].lstrip("\n") + "\n\\end{document}\n"
    tex = ensure_cv_headline(tex, headline)
    tex = normalize_cv_dates(tex, language)
    return tex, headline


def extract_text(pdf_path: Path, out_txt: Path) -> str:
    """Extract PDF text with pdftotext when available, else pdfplumber."""
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        result = subprocess.run(
            [pdftotext, str(pdf_path), "-"], capture_output=True, text=True, check=True
        )
        text = result.stdout
        out_txt.write_text(text, encoding="utf-8")
        return text
    from src.generators.ats_validation import extract_pdf_text

    text, _ = extract_pdf_text(str(pdf_path))
    out_txt.write_text(text, encoding="utf-8")
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=str(SAMPLE_PROFILE_PATH.parent),
        help="Directory for sample_cv_{de,en}.{tex,pdf,txt}",
    )
    parser.add_argument("--keep-tex", action="store_true", help="Keep generated .tex sources")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    profile = json.loads(SAMPLE_PROFILE_PATH.read_text(encoding="utf-8"))
    compiler_type, compiler_bin = find_latex_compiler()
    if not compiler_bin:
        print("No LaTeX compiler (tectonic/xelatex) found on PATH.", file=sys.stderr)
        return 2

    for language in ("de", "en"):
        tex, headline = build_sample_tex(language, profile)
        tex_path = out_dir / f"sample_cv_{language}.tex"
        tex_path.write_text(tex, encoding="utf-8")
        expectations = {
            "name": profile["personal_info"]["name"],
            "email": profile["personal_info"]["email"],
            "phone": profile["personal_info"]["phone"],
            "location": profile["personal_info"]["location"],
            "headline": headline,
            "language": language,
            "keywords": [],
            "max_pages": 2,
        }
        pdf_path = compile_single_tex(
            str(tex_path),
            compiler_type=compiler_type,
            compiler_bin=compiler_bin,
            ats_expectations=expectations,
            raise_on_error=True,
        )
        if not pdf_path:
            print(f"Compilation/ATS gate failed for {language}", file=sys.stderr)
            return 1
        txt_path = out_dir / f"sample_cv_{language}.txt"
        text = extract_text(Path(pdf_path), txt_path)
        errors = validate_cv_pdf(pdf_path, **expectations)
        print(f"[{language}] pdf={pdf_path} chars={len(text)} headline={headline!r} ats_errors={errors}")
        if not args.keep_tex:
            for suffix in (".tex", ".aux", ".log", ".out", ".toc"):
                artifact = tex_path.with_suffix(suffix)
                if artifact.exists():
                    artifact.unlink()
        if errors:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

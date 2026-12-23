# Application Templates

ATS-friendly LaTeX templates that compile with Tectonic (XeLaTeX).
These are the shipped fallback templates. A private `templates/`
directory, when present, takes precedence; keep its structure in sync
with the rules below or generated CVs will fail the ATS ship gate.

Private `templates/` sync checklist (server-side, not in this repo):

1. Keep the `\begin{center}` header in the document body with
   `{{USER_NAME}}`, `{{USER_HEADLINE}}`, `{{USER_STREET}}`,
   `{{USER_ZIP_CITY}}`, `{{USER_PHONE}}`, `{{USER_EMAIL}}` and
   `{{USER_LINKS_LINE}}{{USER_DOB_LINE}}`; `\pagestyle{empty}` and no
   `fancyhdr` page header/footer.
2. Keep the section order and headings below (Profil, Technische
   Kenntnisse, Berufserfahrung, Ausgewählte Projekte, Ausbildung,
   Zertifizierungen, Sprachen; English equivalents for EN CVs).
3. Replace old `MM.YYYY` dates in role/education lines with short
   localised Month Year (`Jan 2020 -- Mär 2023`, `Jan 2023 -- heute`).
   The generator also normalises dates and the header headline at
   compile time, but mixed formats already present in fixed template
   text must be converted as well.
4. Keep single-column LaTeX: no `tabular`/`tabularx`/`longtable`,
   `multicols`, `minipage`, `\includegraphics`, TikZ, icon packages,
   `\hfill`, `\textcolor{white}`, `\phantom` or hidden text.

---

## Files & Archetypes

Each archetype has its own summary, skills, roles and project focus.
They share one structure and preamble.

| File | Purpose / Archetype |
|------|---------------------|
| `cv_template.tex` | General software engineering |
| `cv_template_backend.tex` | Backend & platform engineering (FastAPI, REST/GraphQL, Python backend, microservices) |
| `cv_template_cpp.tex` | C++, systems, embedded Linux, automotive & ECU diagnostics |
| `cv_template_data.tex` | Data engineering & real-time streaming (PyFlink, Apache Flink, Kafka, ETL/ELT pipelines) |
| `cv_template_devsecops.tex` | DevSecOps, cloud security, Docker, Kubernetes, Terraform & CI/CD platform ops |
| `cl_template_de.tex` | German cover letter (Anschreiben), strictly 1 page |
| `cl_template_en.tex` | English cover letter, strictly 1 page |
| `cl_template.tex` | German cover letter base (same as `cl_template_de.tex`) |

---

## CV structure (do not reorder)

1. Header: name, target-role headline, street and city, phone, email,
   LinkedIn/GitHub links (omitted when the user has none), Geb. date
2. `Profil` (Professional Summary)
3. `Technische Kenntnisse` (Technical Skills), directly after Profil
4. `Berufserfahrung` (Work Experience), page 1
5. `Ausgewählte Projekte` (Selected Projects), page 2 after `\clearpage`
6. `Ausbildung` (Education)
7. `Zertifizierungen` (Certifications), its own section
8. `Sprachen` (Languages), its own section

Role, education and project lines are left-aligned, one line each:

```latex
\textbf{Company}, City | \textit{Job Title} | Jan 2020 -- Mär 2023\\[2pt]
```

One date format everywhere: short localised Month Year. English CVs
use English month names (`Jan 2020 -- Mar 2023`, `Oct 2021 -- Present`),
German CVs use German month names (`Jan 2020 -- Mär 2023`,
`Okt 2021 -- heute`). Numeric and mixed formats (`01.2023`, `2019-01`,
`01/2019`, `January '19`) are rejected by the ship gate. The only
allowed `DD.MM.YYYY` value is the date of birth in the header
(`Geb. 01.01.1990` / `Born 01.01.1990`).

The headline under the name (`{{USER_HEADLINE}}`) is the exact job
title from the posting. Gender markers such as `(m/w/d)` are stripped;
missing or junk titles (all caps, internal codes) fall back to the
archetype headline. Only the target-role headline changes; past job
titles in work history are never edited and no seniority is added.

Never use `\hfill` for dates or locations. Right-aligned dates extract
out of order in ATS parsers and can be assigned to the wrong role.

---

## Critical LaTeX rules

### No hyphenation

The preamble sets `\hyphenpenalty=10000` and `\exhyphenpenalty=10000`.
Hyphenated compounds glue together in PDF text extraction
(`Container-Umgebungen` becomes `ContainerUmgebungen`) and break
exact-match ATS keyword search. Never remove these lines. The body is `\raggedright` for the same
reason, and suspended-hyphen compounds (`Backend- und API-...`) are
banned in content because extraction glues them into one word.

### Fonts and encoding

Use `\usepackage{fontspec}` with Tectonic/XeLaTeX. Never `inputenc`
or T1 `fontenc`; they corrupt `ß` into `SS` in the text layer.

### Skills are bullet lines, not tables

```latex
\begin{itemize}
  \item \textbf{DevOps \& Cloud}: Docker, Kubernetes, Terraform
\end{itemize}
```

No tabularx skill tables. Table cells extract in column order and
detach categories from their skills.

### Placeholders

Header fields are injected by the generator: `{{USER_NAME}}`,
`{{USER_HEADLINE}}`, `{{USER_STREET}}`, `{{USER_ZIP_CITY}}`,
`{{USER_PHONE}}`, `{{USER_EMAIL}}`, `{{USER_LINKS_LINE}}`,
`{{USER_DOB_LINE}}`, `{{PDF_TITLE}}`, `{{PDF_AUTHOR}}`.
Missing LinkedIn/GitHub links are omitted, never emitted as empty
`\href{https://}{}`. A CV that still contains `{{...}}` placeholders
or Example entries is refused at compile time.

### Degree names

Use exact certificate names. Never rename a degree to a different
degree title, in the CV, cover letter, or form answers.

### German level, fixed string

```text
Deutsch: B2 (aktiv in Entwicklung)    % German CV
German:  B2 (Active Development)      % English CV
```

### Certifications

Own section, every active certification from the profile. Expired
certifications are marked with the expiry year, for example
`CEH -- Certified Ethical Hacker (abgelaufen 2023)`.

---

## ATS ship gate

Before compilation, CV `.tex` sources containing placeholder markers or
layout hazards (tables, multi-column, graphics/icons, white or hidden
text, `\hfill`, fancy headers) are refused. After compilation, the CV
PDF text layer is extracted and checked before the CV may ship:
candidate name, email, phone, location, the exact headline, the section
headings above in reading order, at least one localised Month Year date,
no mixed date formats outside the header date of birth, max 2 pages, and
no template placeholders. A failed check fails the generation; it is not
a warning.

## Keyword coverage warning

After generation, the CV text is compared with the posting using a
deterministic extractor (no LLM, no keyword insertion). Target band is
roughly 25-35 matched distinct terms; when the posting has fewer than 25
extractable terms, the minimum scales down to the number of terms in the
posting. Below the minimum the UI/API returns a
visible warning naming the top missing terms and any missing terms that
are backed by the candidate profile; above 35 it returns a stuffing
warning. Coverage problems or check failures are always shown as a
visible warning, never a silent pass. Coverage is a warning only and
never blocks the ship gate.

## ATS checklist for the German market

- [ ] Single-column layout only
- [ ] No tables, graphics, icons, coloured text blocks, or white/hidden text
- [ ] Headline under the name uses the exact cleaned posting job title
- [ ] Skills directly after Profil; certifications and languages separate
- [ ] Left-aligned role lines with `Jan 2020 -- Mär 2023` (localised Month Year) dates
- [ ] No hyphenation; check extracted text for glued compound words
- [ ] Hyperlinks styled black with the URL visible as text
- [ ] PDF title and author metadata set
- [ ] File named `company_position_cv.pdf` (portal length limits)
- [ ] Cover letter 1 page, CV max 2 pages

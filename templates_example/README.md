# Application Templates

ATS-friendly LaTeX templates that compile with Tectonic (XeLaTeX).
These are the shipped fallback templates. A private `templates/`
directory, when present, takes precedence; keep its structure in sync
with the rules below or generated CVs will fail the ATS ship gate.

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
\textbf{Company}, City | \textit{Job Title} | 01.2023 -- heute\\[2pt]
```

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

After compilation, the CV PDF text layer is extracted and checked
before the CV may ship: candidate name, email, phone, the section
headings above, at least one `MM.YYYY` date, every ATS keyword the
generator claimed to use, max 2 pages, and no template placeholders.
A failed check fails the generation; it is not a warning.

## ATS checklist for the German market

- [ ] Single-column layout only
- [ ] No tables, graphics, icons, or coloured text blocks
- [ ] Headline under the name naming the target role
- [ ] Skills directly after Profil; certifications and languages separate
- [ ] Left-aligned role lines with `MM.YYYY -- MM.YYYY` dates
- [ ] No hyphenation; check extracted text for glued compound words
- [ ] Hyperlinks styled black with the URL visible as text
- [ ] PDF title and author metadata set
- [ ] File named `company_position_cv.pdf` (portal length limits)
- [ ] Cover letter 1 page, CV max 2 pages

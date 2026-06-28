# fb2-fixer

Repair and verify FB2 e-books so they pass the **litres.ru** cloud uploader.

Some FB2 books are rejected by LitRes ("Ошибка") while others upload fine ("Ок").
The cause is almost always schema-level metadata problems — plus one rule the FB2
schema can't express (emoji in metadata). This tool diagnoses those issues, repairs
them in place (preserving each book's own content), and can pre-flight any file
before you upload.

Works on both `.fb2` and `.fb2.zip`, and is series/author-agnostic — it never
rewrites a book's author, title, genres, annotation, or body text.

## Usage

```bash
pip install -r requirements.txt          # one-time: installs lxml (schema check)

python fix_books.py SOURCE TARGET        # verify all, convert bad -> TARGET
python fix_books.py --source IN --target OUT
python fix_books.py SOURCE --check-only  # verify + log only, write nothing
python fix_books.py SOURCE TARGET -r --log report.txt --strict
python fix_books.py                      # defaults: ./books -> ./fixed-books
```

- The **source** folder is scanned for `.fb2` / `.fb2.zip` files (recursively with
  `-r`); the **target** folder receives **only** the repaired files (output format
  and filename preserved). Good files are left untouched.
- A **log** (default `./fix-report.log`) lists the exact issues found per file.
- `--check-only` (alias `--validate`) verifies without writing and exits non-zero
  if any file has issues.
- The FB2 2.0 schema cross-check needs `lxml`; without it the heuristic checks
  still run.

## What it fixes

| Issue | Fix |
|-------|-----|
| `<date value="…">` holds a timestamp (invalid `xs:date`) | truncate to `YYYY-MM-DD`, keep timestamp in the element text |
| `<binary id>` not a valid `xs:ID` (uuid-style, starts with a digit) | rename images to `cover` / `cover1` / `cover2`, repoint hrefs |
| `<document-info>` missing `<id>` / `<version>` | add them (fresh UUID + `1.0`) |
| element order / missing `<last-name>` / `<genre>` not first | reorder to FB2 schema order |
| emoji / non-BMP char in `<description>` metadata | strip from metadata only (body emoji is kept) |

See [FINDINGS.md](FINDINGS.md) for the full investigation behind each rule.

## Tests

```bash
python -m unittest test_fix_books -v
```

29 tests driven by the sample books in `./books`; no third-party deps (schema
tests skip if `lxml` is absent).

## Layout

```
fix_books.py        the tool (repair + verify + logging)
test_fix_books.py   unittest suite
schema/             bundled FB2 2.0 XSD (offline schema validation)
books/              synthetic, anonymised sample books (SeriesA_*, SeriesB_*)
fixed-books/        default output folder (populated when you run the tool)
requirements.txt    lxml (only needed for --validate / schema cross-check)
FINDINGS.md         rationale: the LitRes rules and how the tool models them
```

The sample books are generated placeholder content — no real/copyrighted text or
cover art — that reproduce the LitRes accept/reject scenarios for the tests.

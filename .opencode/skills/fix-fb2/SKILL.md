---
name: fix-fb2
description: Correct FB2 e-book files so they pass the LitRes uploader, using the fix_books.py tool in this repository. Use when asked to fix, repair, validate, pre-flight, or batch-correct .fb2 or .fb2.zip files, or when a LitRes upload is rejected with "Ошибка".
---

# Fix FB2 files

Goal: make every book upload, without rewriting its author, title, series,
genres, annotation, or body text.

## 1. Check before changing anything

```bash
python fix_books.py SOURCE --check-only --log fix-report.log
```

`SOURCE` is any folder, default `./books`. Add `-r` for sub-folders. Exit code
is non-zero when any file is `BAD` or `ERROR`. Read the log for the exact issues
per file; do not infer the verdict from the console summary alone.

## 2. Repair the bad files

```bash
python fix_books.py SOURCE TARGET -r --log fix-report.log
```

Only `BAD` files are written to `TARGET` (default `./fixed-books`), keeping each
file's format (`.fb2` / `.fb2.zip`) and filename. Good files are not copied.
`PARTIAL` means a fix ran but issues remain.

## 3. Verify the output

```bash
python fix_books.py TARGET --check-only -r --log verify-report.log
```

Every written file must report `OK`. A `PARTIAL` or `ERROR` file is a manual
follow-up, not a success. After changing `fix_books.py`, run
`python -m unittest test_fix_books -v` (29 tests) and confirm `OK`.

## What the tool repairs

| Issue | Fix |
|-------|-----|
| `<date value="…">` holds a timestamp | truncate to `YYYY-MM-DD`, keep the text |
| `<binary id>` not a valid `xs:ID` | rename to `cover` / `cover1` / `cover2`, repoint hrefs |
| `<document-info>` missing `<id>` / `<version>` | add a fresh UUID and `1.0` |
| element order, missing `<last-name>`, `<genre>` not first | reorder / insert to FB2 schema order |
| emoji / non-BMP char in `<description>` | strip from metadata only, keep body emoji |

`--strict` also reports genre-enumeration notes. LitRes tolerates those, so they
are not blockers; do not use `--strict` to decide pass/fail.

## Hard rules

- Never edit body prose or the author, title, series, genres, or annotation text.
- Keep the cover JPEG bytes unchanged; only ids and hrefs move.
- Do not hand-fix what the tool already fixes. If a file stays `PARTIAL`, open
  the XML inside the zip, make the smallest metadata change the log names, then
  re-run step 1.
- Report per-file status and list every `PARTIAL` / `ERROR` file with its
  remaining issue. Never claim a book is fixed without step 3 passing.

Rationale and the LitRes investigation behind each rule: `FINDINGS.md`.

# Why LitRes rejects some FB2 books — and what fix_books.py does

LitRes validates an uploaded FB2 against the **FB2 2.0 schema**, plus one rule
the schema can't express (emoji in metadata). A book is rejected ("Ошибка") if
any of the issues below are present; clear them and it uploads ("Ок").

These rules were reverse-engineered by diffing books that uploaded successfully
against books that were rejected, across two unrelated series, then confirmed by
validating every file against the official FB2 XSD. The sample fixtures in
`books/` (`SeriesA_*`, `SeriesB_*`) are **synthetic, anonymised** files that
reproduce each scenario for the test-suite.

## The blocking issues

1. **`<date value="…">` must be a valid `xs:date`** (`YYYY-MM-DD`). The rejected
   books carried a full timestamp in the `value` attribute
   (`value="2026-05-17 00:00"`), which is not a valid `xs:date`. This was the
   single most common cause. Fix: truncate the attribute to its date part and
   keep the timestamp in the element text (what the accepted books do).

2. **Every `<binary id>` must be a valid `xs:ID`** — an NCName, so it must start
   with a letter/underscore. uuid-style ids that start with a digit
   (`9f91a5c5….jpg`) are invalid. Covers *and* inline body images are affected.
   Fix: rename images to `cover` / `cover1` / `cover2` (the cover keeps its name
   if already valid, e.g. `cover`), and repoint every `<image>` href — including
   the half-broken `#a<uuid>` references some exports leave behind (where the
   href got an `a` prefix to become a valid NCName but the `<binary id>` did not).

3. **No emoji / non-BMP (4-byte UTF-8) characters in `<description>`.** LitRes
   stores metadata (annotation, title, …) in a 3-byte UTF-8 column that cannot
   hold 4-byte characters. An emoji in the **annotation** fails the upload; an
   emoji in the **book body** is fine. This is invisible to the XSD — emoji are
   valid XML — so it took a body-vs-metadata comparison to find. Fix: strip
   non-BMP characters from `<description>` only; the body is left untouched.

## Secondary schema issues (also fixed)

- `<document-info>` missing the required `<id>` / `<version>` → add them.
- `<document-info>` children out of schema order (e.g. `program-used` after
  `date`) → reorder.
- an author with a `<home-page>`/`<email>` but no `<last-name>` → insert an empty
  `<last-name/>`.
- `<genre>` not first in `<title-info>` → move genres to the front.

## Non-issues (NOT changed — accepted books have these too)

- Extended/site-specific genre codes that aren't in the stock FB2 enumeration —
  LitRes accepts them, so the schema cross-check ignores those "genre
  enumeration" notes (that's why it runs in "LitRes mode" by default).
- A cover legitimately named `cover` (no extension).
- `<a>` links inside the annotation.
- Emoji in the book **body**.

## How the tool models this

`fix_books.py` runs fast heuristic checks for every issue above (no
dependencies), and — when `lxml` is installed — also cross-checks against the
bundled FB2 2.0 XSD in `schema/` to catch anything unforeseen, plus the emoji
lint the XSD can't. Run on a mixed batch, its verdict reproduced the real
accept/reject result exactly, which is what gives confidence it models LitRes's
behaviour. After a fix, each file is re-checked; anything still failing is
flagged rather than silently shipped.

The fix is **in place and series-agnostic** — it never rewrites a book's author,
title, series, genres, annotation text, or body. See `README.md` for usage and
`test_fix_books.py` for the regression tests that guard each rule.

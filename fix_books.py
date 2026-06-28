#!/usr/bin/env python3
"""
fix_books.py — Repair (and validate) FB2 books rejected by the LitRes cloud.

Some books were rejected by the litres.ru cloud ("Ошибка") while others from the
same series uploaded fine ("Ок"). Validating every book against the official
FB2 2.0 XSD (and ignoring the genre-enumeration warnings that the GOOD books
also produce — LitRes accepts those extended genres) showed the good books had
zero errors while the rejected ones had real schema violations.

ROOT CAUSE (most common): the <date> elements carry a *timestamp* in their value
attribute (value="2026-05-17 00:00"), which is not a valid xs:date. LitRes
validates uploads against the FB2 schema and rejects the malformed date. Other
violations seen in rejected books:
  * <document-info> missing the required <id> / <version>.
  * <document-info> author with a <home-page> but no preceding <last-name>.
  * <document-info> children out of schema order (program-used after date).
  * <genre> not first in <title-info>.
  * a cover named "<uuid>.jpg" whose id is not a valid xs:ID (starts with a
    digit), and/or a coverpage <image> href that doesn't match the <binary> id.

THE FIX is a series-agnostic, in-place normaliser. It does NOT transplant a
template — every book keeps its OWN author, title, series, genres, annotation
and body. It only:
  1. truncates every <date value="..."> to a valid xs:date (YYYY-MM-DD), keeping
     the human-readable timestamp in the element text;
  2. gives every image a clean, valid, unique xs:ID — the coverpage image
     becomes "cover<ext>" and any further inline images become "cover1<ext>",
     "cover2<ext>", ... — and keeps every <image> href in sync (including the
     half-broken "#a<uuid>" refs some exports leave behind);
  3. reorders <title-info> and <document-info> children into FB2 schema order,
     inserts an empty <last-name/> where an author has a home-page but no last
     name, and adds <id> (fresh UUID) + <version>1.0 to <document-info> if
     missing.
The book body and the cover JPEG bytes are left untouched.

Universal CLI — scans a SOURCE folder of .fb2 and .fb2.zip files, writes the
repaired *bad* files to a TARGET folder (preserving each file's format and name),
and always writes a log describing the issues found per source file:

    python fix_books.py SOURCE TARGET          # verify all, convert bad -> TARGET
    python fix_books.py --source IN --target OUT
    python fix_books.py SOURCE --check-only     # verify + log only, write nothing
    python fix_books.py SOURCE TARGET --recursive --log report.txt --strict
    python fix_books.py                         # defaults: ./books -> ./fixed-books

Defaults: SOURCE=./books, TARGET=./fixed-books, log=./fix-report.log. The TARGET
folder receives ONLY converted files. The schema cross-check needs lxml
("pip install lxml"); without it the heuristic checks still run.
"""
import argparse
import glob
import os
import re
import sys
import uuid
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(ROOT, "books")
OUT_DIR = os.path.join(ROOT, "fixed-books")
SCHEMA = os.path.join(ROOT, "schema", "FictionBook.xsd")

# FB2 schema child order for the two metadata containers we touch.
TITLE_ORDER = ["genre", "author", "book-title", "annotation", "keywords",
               "date", "coverpage", "lang", "src-lang", "translator", "sequence"]
DOCINFO_ORDER = ["author", "program-used", "date", "src-url", "src-ocr",
                 "id", "version", "history"]


# --------------------------------------------------------------------------- #
# FB2 reading helpers
# --------------------------------------------------------------------------- #
def read_fb2_bytes(path):
    """Return (inner_name, bytes) from a .fb2 file or the .fb2 inside a .fb2.zip."""
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".fb2"))
            return name, zf.read(name)
    with open(path, "rb") as fh:
        return os.path.basename(path), fh.read()


def grab(pattern, text, default=None, flags=re.S):
    m = re.search(pattern, text, flags)
    if not m:
        return default
    return m.group(1) if m.groups() else m.group(0)


def iter_top_elements(inner):
    """Yield (tag, raw_text) for each top-level element in a container's inner
    XML. Assumes no element nests another of the same name (true for FB2
    description children), so a non-recursive scan is sufficient."""
    i, n = 0, len(inner)
    while i < n:
        m = re.search(r"<([\w:-]+)", inner[i:])
        if not m:
            break
        name = m.group(1)
        start = i + m.start()
        gt = inner.index(">", start)
        if inner[gt - 1] == "/":          # self-closing <tag .../>
            end = gt + 1
        else:
            close = f"</{name}>"
            end = inner.index(close, gt + 1) + len(close)
        yield name, inner[start:end]
        i = end


# --------------------------------------------------------------------------- #
# Normalisation steps
# --------------------------------------------------------------------------- #
def normalize_date(date_el):
    """Truncate <date value="..."> to a valid xs:date; keep the element text."""
    def fix_attr(m):
        dm = re.match(r"(\d{4}-\d{2}-\d{2})", m.group(1))
        return f'value="{dm.group(1)}"' if dm else m.group(0)
    return re.sub(r'value="([^"]*)"', fix_attr, date_el, count=1)


def fix_author(author_el):
    """Insert an empty <last-name/> when an author has a home-page/email but no
    last name (FB2 requires first-name + last-name in that branch)."""
    if "<last-name" in author_el or "<nickname" in author_el:
        return author_el
    # place <last-name/> right after the <first-name>...</first-name> (and
    # after <middle-name> if present).
    anchor = re.search(r"</middle-name>|</first-name>", author_el)
    if not anchor:
        return author_el
    pos = anchor.end()
    return author_el[:pos] + "<last-name/>" + author_el[pos:]


def reorder_container(text, tag, order, add_id_version=False):
    """Reorder the children of the <tag> element in `text` into `order`.
    Preserves unknown children (appended after), keeps each element verbatim
    except dates (normalised) and authors (last-name inserted)."""
    m = re.search(rf"([ \t]*)<{tag}\b[^>]*>(.*?)</{tag}>", text, re.S)
    if not m:
        return text
    parent_indent = m.group(1)
    inner = m.group(2)
    child_indent = (re.search(r"\n([ \t]+)<", inner) or [None, parent_indent + "  "])[1]

    groups, leftover = {}, []
    for name, raw in iter_top_elements(inner):
        if name == "date":
            raw = normalize_date(raw)
        elif name == "author":
            raw = fix_author(raw)
        (groups.setdefault(name, []) if name in order else leftover).append(
            (name, raw) if name not in order else raw
        )

    if add_id_version:
        if "id" not in groups:
            groups["id"] = [f"<id>{uuid.uuid4()}</id>"]
        if "version" not in groups:
            groups["version"] = ["<version>1.0</version>"]

    emitted = []
    for name in order:
        for raw in groups.get(name, []):
            emitted.append(child_indent + raw)
    for _name, raw in leftover:
        emitted.append(child_indent + raw)

    new_inner = "\n" + "\n".join(emitted) + "\n" + parent_indent
    new_block = f"{parent_indent}<{tag}>{new_inner}</{tag}>"
    return text[:m.start()] + new_block + text[m.end():]


def is_valid_xsid(value):
    """xs:ID must be an NCName: start with a letter/underscore, then
    letters/digits/'.'/'-'/'_'. (uuid-style ids starting with a digit fail.)"""
    return re.fullmatch(r"[A-Za-z_][\w.\-]*", value) is not None


def ext_of(binary_id):
    m = re.search(r"(\.[A-Za-z0-9]+)$", binary_id)
    return m.group(1) if m else ".jpg"


def rename_binary(text, old, new):
    """Rename <binary id="old"> to new and repoint every href that pointed at it.

    Handles two href shapes: an exact "#old", and the half-broken "#a<old>" that
    some exports leave behind (the href got an 'a' prefix to become a valid
    NCName but the matching <binary id> did not)."""
    text = text.replace(f'id="{old}"', f'id="{new}"')
    text = text.replace(f'#{old}"', f'#{new}"')
    text = text.replace(f'#a{old}"', f'#{new}"')
    return text


def fix_images(text):
    """Give every image a clean, valid, unique xs:ID and keep refs in sync.

    The coverpage image becomes "cover<ext>" and any further images become
    "cover1<ext>", "cover2<ext>", ... in document order. Renaming every image
    (not only the invalid ones) keeps multi-image books deterministic, e.g. a
    book with a cover plus two inline pictures ends up cover.jpg / cover1.jpg /
    cover2.png. The image bytes and content-types are untouched."""
    binary_ids = re.findall(r'<binary\b[^>]*\bid="([^"]+)"', text)
    if not binary_ids:
        return text
    cover_ref = grab(r'<coverpage>\s*<image\b[^>]*l:href="#([^"]+)"', text)
    cover_id = cover_ref if cover_ref in binary_ids else None

    renames = []
    if cover_id:
        renames.append((cover_id, "cover" + ext_of(cover_id)))
    n = 0
    for bid in binary_ids:
        if bid == cover_id:
            continue
        n += 1
        renames.append((bid, f"cover{n}{ext_of(bid)}"))

    for old, new in renames:
        if old != new:
            text = rename_binary(text, old, new)

    # cosmetic: write the cover <binary> tag id-first, like the good books.
    text = re.sub(
        r'<binary\b[^>]*\bid="cover\.jpg"[^>]*>',
        '<binary id="cover.jpg" content-type="image/jpg">',
        text, count=1,
    )
    return text


def description_nonbmp(text):
    """Return the sorted set of non-BMP (4-byte / emoji) characters that appear
    inside <description>. LitRes stores metadata in a 3-byte UTF-8 column and
    rejects books that carry such characters in the annotation/title, even
    though they are valid XML (so the XSD never flags them). Characters in the
    book <body> are fine — they are stored elsewhere."""
    desc = grab(r"<description>.*?</description>", text) or ""
    return sorted({ch for ch in desc if ord(ch) > 0xFFFF})


def strip_nonbmp_description(text):
    """Remove non-BMP characters from <description> only (body left untouched)."""
    desc = grab(r"<description>.*?</description>", text)
    if not desc:
        return text
    cleaned = "".join(ch for ch in desc if ord(ch) <= 0xFFFF)
    return text.replace(desc, cleaned, 1) if cleaned != desc else text


def fix_text(text):
    text = fix_images(text)
    text = strip_nonbmp_description(text)
    # Reorder only within <description> (title-info first, then document-info).
    desc = grab(r"<description>.*?</description>", text)
    if desc:
        new_desc = reorder_container(desc, "title-info", TITLE_ORDER)
        new_desc = reorder_container(new_desc, "document-info", DOCINFO_ORDER,
                                     add_id_version=True)
        text = text.replace(desc, new_desc, 1)
    return text


# --------------------------------------------------------------------------- #
# Diagnosis (no lxml dependency)
# --------------------------------------------------------------------------- #
def is_genre_enum_note(message):
    """The genre enumeration warnings appear in the GOOD books too — LitRes
    accepts these extended genre codes, so they are not real blockers."""
    return "enumeration" in message and "genre" in message


def diagnose(text):
    """Return a list of human-readable LitRes-blocking issues found in `text`.
    Covers every blocker observed in practice; needs no lxml."""
    issues = []
    for v in re.findall(r'<date\b[^>]*\bvalue="([^"]*)"', text):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            issues.append(f'<date value="{v}"> is not a valid xs:date '
                          f'(timestamp in the value attribute)')
    for b in re.findall(r'<binary\b[^>]*\bid="([^"]+)"', text):
        if not is_valid_xsid(b):
            issues.append(f'<binary id="{b}"> is not a valid xs:ID '
                          f'(must start with a letter/underscore)')
    cover_ref = grab(r'<coverpage>\s*<image\b[^>]*l:href="#([^"]+)"', text)
    if cover_ref and not re.search(rf'<binary\b[^>]*\bid="{re.escape(cover_ref)}"', text):
        issues.append(f'coverpage references #{cover_ref} but there is no matching <binary>')
    di = grab(r"<document-info>.*?</document-info>", text) or ""
    if "<id>" not in di:
        issues.append("<document-info> is missing <id>")
    if "<version>" not in di:
        issues.append("<document-info> is missing <version>")
    for author in re.findall(r"<author>.*?</author>", di, re.S):
        if ("<home-page" in author or "<email" in author) and "<last-name" not in author:
            issues.append("a <document-info> author has <home-page>/<email> but no <last-name>")
            break
    ti_first = grab(r"<title-info\b[^>]*>\s*<([\w:-]+)", text)
    if ti_first and ti_first != "genre":
        issues.append(f"<title-info> starts with <{ti_first}>, but <genre> must come first")
    for ch in description_nonbmp(text):
        issues.append(f"non-BMP char U+{ord(ch):04X} in <description> metadata "
                      f"(LitRes rejects emoji in metadata)")
    return issues


def needs_fix(text):
    return bool(diagnose(text))


# --------------------------------------------------------------------------- #
# Schema cross-check (optional — only when lxml + the bundled XSD are available)
# --------------------------------------------------------------------------- #
def load_schema():
    try:
        from lxml import etree
    except ImportError:
        print("note: lxml not installed — schema cross-check disabled "
              "(heuristic checks still run). `pip install lxml` to enable.")
        return None
    if not os.path.exists(SCHEMA):
        print(f"note: FB2 schema not found at {SCHEMA} — schema cross-check disabled.")
        return None
    return etree.XMLSchema(etree.parse(SCHEMA))


def schema_issues(raw_bytes, schema, strict):
    """Return non-genre-enum FB2-schema errors for raw FB2 bytes (lxml required)."""
    from lxml import etree
    try:
        doc = etree.fromstring(raw_bytes)
    except etree.XMLSyntaxError as e:
        return [f"not well-formed XML: {e}"]
    schema.validate(doc)
    out = []
    for e in schema.error_log:
        if not strict and is_genre_enum_note(e.message):
            continue
        out.append(f"line {e.line}: {e.message[:200]}")
    return out


# --------------------------------------------------------------------------- #
# Universal source -> target conversion + logging
# --------------------------------------------------------------------------- #
def collect_books(folder, recursive):
    """All .fb2 and .fb2.zip files in `folder` (optionally recursive)."""
    out = []
    if recursive:
        for root, _dirs, files in os.walk(folder):
            for fn in files:
                low = fn.lower()
                if low.endswith(".fb2") or low.endswith(".fb2.zip"):
                    out.append(os.path.join(root, fn))
    else:
        out += glob.glob(os.path.join(folder, "*.fb2"))
        out += glob.glob(os.path.join(folder, "*.fb2.zip"))
    return sorted(set(out))


def write_output(src_path, target_dir, fb2_name, fixed_text):
    """Write the fixed book to target_dir, preserving the input format
    (.fb2 -> .fb2, .fb2.zip -> .fb2.zip) and the original filename."""
    os.makedirs(target_dir, exist_ok=True)
    out_path = os.path.join(target_dir, os.path.basename(src_path))
    data = fixed_text.encode("utf-8")
    if src_path.lower().endswith(".zip"):
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
            zout.writestr(fb2_name, data)
    else:
        with open(out_path, "wb") as fh:
            fh.write(data)
    return out_path


def process_file(path, target, schema, strict, check_only):
    name = os.path.basename(path)
    try:
        fb2_name, raw = read_fb2_bytes(path)
        text = raw.decode("utf-8")
    except Exception as e:  # noqa: BLE001
        return {"name": name, "status": "ERROR", "issues": [f"cannot read: {e}"],
                "out": None, "remaining": []}

    issues = diagnose(text)
    # if the heuristics find nothing, let the schema catch anything unforeseen
    if schema is not None and not issues:
        issues = [f"schema: {s}" for s in schema_issues(raw, schema, strict)]

    if not issues:
        return {"name": name, "status": "OK", "issues": [], "out": None, "remaining": []}
    if check_only:
        return {"name": name, "status": "BAD", "issues": issues, "out": None, "remaining": []}

    fixed = fix_text(text)
    remaining = diagnose(fixed)
    if schema is not None:
        remaining += schema_issues(fixed.encode("utf-8"), schema, strict)
    out = write_output(path, target, fb2_name, fixed)
    status = "FIXED" if not remaining else "PARTIAL"
    return {"name": name, "status": status, "issues": issues, "out": out,
            "remaining": remaining}


def write_log(log_path, source, target, results, check_only, schema_on, strict):
    from datetime import datetime
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    lines = [
        "FB2 -> LitRes fix report",
        f"Generated:  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Source:     {os.path.abspath(source)}",
        f"Target:     {'(check-only, nothing written)' if check_only else os.path.abspath(target)}",
        f"Mode:       {'verify only' if check_only else 'verify + convert'}"
        f"   |   schema cross-check: {'on' if schema_on else 'off'}"
        f"   |   genre-enum notes: {'shown' if strict else 'ignored'}",
        "=" * 78,
    ]
    for r in results:
        lines.append("")
        lines.append(f"[{r['status']}] {r['name']}")
        if r["issues"]:
            for i in r["issues"]:
                lines.append(f"    - {i}")
        else:
            lines.append("    no issues")
        if r["out"]:
            lines.append(f"    -> written: {os.path.basename(r['out'])}")
        if r["remaining"]:
            lines.append("    !! STILL FAILING after fix (needs manual attention):")
            for i in r["remaining"]:
                lines.append(f"       - {i}")
    lines.append("")
    lines.append("=" * 78)
    summary = "  ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    lines.append(f"Summary: {len(results)} file(s)   {summary}")
    content = "\n".join(lines) + "\n"
    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write(content)


def run(source, target, log_path, check_only, strict, recursive):
    if not os.path.isdir(source):
        print(f"Source folder not found: {source}")
        return 2
    schema = load_schema()
    books = collect_books(source, recursive)
    if not books:
        print(f"No .fb2 / .fb2.zip files found in {source}")
        return 1

    print(f"Scanning {len(books)} file(s) in {os.path.abspath(source)}"
          f"{' (recursive)' if recursive else ''}\n")
    results = []
    for path in books:
        r = process_file(path, target, schema, strict, check_only)
        results.append(r)
        extra = ""
        if r["status"] in ("FIXED", "PARTIAL"):
            extra = f"  ({len(r['issues'])} issue(s))"
        elif r["status"] == "BAD":
            extra = f"  ({len(r['issues'])} issue(s) — not fixed, check-only)"
        print(f"  {r['status']:8s}{r['name']}{extra}")

    write_log(log_path, source, target, results, check_only, schema is not None, strict)

    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("\n" + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if not check_only:
        print(f"Converted files -> {os.path.abspath(target)}")
    print(f"Log written     -> {os.path.abspath(log_path)}")
    bad = sum(counts.get(s, 0) for s in ("ERROR", "PARTIAL", "BAD"))
    return 1 if bad else 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None):
    try:  # avoid crashes printing unicode on a legacy Windows code page
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(
        description="Universal FB2 repair/verify tool for LitRes uploads. "
                    "Scans a source folder of .fb2 / .fb2.zip files, writes the "
                    "repaired bad ones to a target folder, and logs the issues.")
    parser.add_argument("source", nargs="?", default="books",
                        help="source folder of .fb2 / .fb2.zip files to verify & convert "
                             "(default: ./books)")
    parser.add_argument("target", nargs="?", default="fixed-books",
                        help="target folder; receives ONLY the converted (fixed) files "
                             "(default: ./fixed-books)")
    parser.add_argument("--source", dest="source_opt", metavar="DIR",
                        help="source folder (overrides the positional argument)")
    parser.add_argument("--target", dest="target_opt", metavar="DIR",
                        help="target folder (overrides the positional argument)")
    parser.add_argument("--log", metavar="FILE",
                        help="log file path (default: ./fix-report.log)")
    parser.add_argument("--check-only", "--validate", action="store_true", dest="check_only",
                        help="verify and log only; do not write any files")
    parser.add_argument("--strict", action="store_true",
                        help="also report the genre-enumeration notes that LitRes tolerates")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="recurse into sub-folders of the source")
    args = parser.parse_args(argv)

    source = args.source_opt or args.source
    target = args.target_opt or args.target
    log_path = args.log or os.path.join(os.getcwd(), "fix-report.log")
    return run(source, target, log_path, args.check_only, args.strict, args.recursive)


if __name__ == "__main__":
    sys.exit(main())

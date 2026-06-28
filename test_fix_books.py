#!/usr/bin/env python3
"""
Test suite for fix_books.py, driven by the fixtures in ./books.

Those fixtures are synthetic, anonymised FB2 files that reproduce the real-world
LitRes accept/reject scenarios:
  - Accepted (no issues): Series A 2,3,5,6,7,9,10,11
  - Rejected (issues):    Series A 1,4,8  and  Series B 13,14,15

The tests assert that the utility's diagnosis matches that verdict, that the fix
clears every issue while preserving the book's content (annotation, body prose,
image bytes, author/series), and that the universal source->target CLI behaves
(format preserved, target gets only bad files, log written, check-only writes
nothing).

Run:
    python -m unittest test_fix_books -v
    # or, if pytest is installed:  pytest test_fix_books.py -v

No third-party deps required. The FB2-schema cross-check tests are skipped
automatically when lxml is not installed.
"""
import base64
import contextlib
import importlib.util
import io
import os
import re
import tempfile
import unittest
import zipfile

import fix_books as fb


def quiet_run(*args, **kwargs):
    """Call fb.run while swallowing its console output (keeps test output clean)."""
    with contextlib.redirect_stdout(io.StringIO()):
        return fb.run(*args, **kwargs)


def write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)

# --- emoji referenced by codepoint to keep this file/console encoding-safe ---
HEART = chr(0x1F496)       # appears in a Series B chapter BODY    -> allowed
BOOK_EMOJI = chr(0x1F4D5)  # appears in Series B 14/15 ANNOTATION  -> blocked

HAS_LXML = importlib.util.find_spec("lxml") is not None
SCHEMA = fb.load_schema() if (HAS_LXML and os.path.exists(fb.SCHEMA)) else None


# --------------------------------------------------------------------------- #
# Helpers / book classification
# --------------------------------------------------------------------------- #
ALL_BOOKS = fb.collect_books(fb.SRC_DIR, recursive=False)


def book_num(path):
    return int(re.search(r"_(\d+)", os.path.basename(path)).group(1))


def is_series_a(path):
    return "SeriesA" in os.path.basename(path)


GOOD = [p for p in ALL_BOOKS if is_series_a(p) and book_num(p) in {2, 3, 5, 6, 7, 9, 10, 11}]
BAD = [p for p in ALL_BOOKS if (is_series_a(p) and book_num(p) in {1, 4, 8})
       or not is_series_a(p)]


def text_of(path):
    _name, raw = fb.read_fb2_bytes(path)
    return raw.decode("utf-8")


def find_bad(token):
    return next(p for p in BAD if token in os.path.basename(p))


def images(text):
    out = {}
    for m in re.finditer(r'<binary[^>]*\bid="([^"]+)"[^>]*>(.*?)</binary>', text, re.S):
        out[m.group(1)] = base64.b64decode(re.sub(r"\s", "", m.group(2)))
    return out


def annotation(text):
    m = re.search(r"<annotation>.*?</annotation>", text, re.S)
    return m.group(0) if m else ""


def body_prose(text):
    """Body up to the first <binary>, with image hrefs masked so that the
    intended reference renames don't count as prose differences."""
    body = text[text.find("<body"):text.find("<binary")]
    return re.sub(r'l:href="#[^"]+"', "#IMG", body)


def hrefs(text):
    return re.findall(r'l:href="#([^"]+)"', text)


def first_group(pattern, text):
    m = re.search(pattern, text, re.S)
    return m.group(1) if m else None


# --------------------------------------------------------------------------- #
# Sanity: the test fixtures themselves
# --------------------------------------------------------------------------- #
class TestFixtures(unittest.TestCase):
    def test_books_folder_populated(self):
        self.assertTrue(ALL_BOOKS, "no .fb2/.fb2.zip files found in ./books")

    def test_classification_covers_everything(self):
        self.assertEqual(len(GOOD) + len(BAD), len(ALL_BOOKS))
        self.assertEqual(len(BAD), 6)
        self.assertEqual(len(GOOD), 8)


# --------------------------------------------------------------------------- #
# Diagnosis matches the real upload verdict
# --------------------------------------------------------------------------- #
class TestDiagnosis(unittest.TestCase):
    def test_good_books_have_no_issues(self):
        for p in GOOD:
            with self.subTest(book=os.path.basename(p)):
                self.assertEqual(fb.diagnose(text_of(p)), [])

    def test_bad_books_have_issues(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                self.assertTrue(fb.diagnose(text_of(p)))

    def test_series_a_1_and_4_have_genre_order_issue(self):
        for token in ("SeriesA_01", "SeriesA_04"):
            p = find_bad(token)
            issues = " ".join(fb.diagnose(text_of(p)))
            self.assertIn("<genre> must come first", issues)

    def test_series_b_14_15_have_metadata_emoji(self):
        for token in ("SeriesB_14", "SeriesB_15"):
            p = find_bad(token)
            self.assertIn(0x1F4D5, [ord(c) for c in fb.description_nonbmp(text_of(p))])

    def test_series_b_13_has_no_metadata_emoji(self):
        p = find_bad("SeriesB_13")
        self.assertEqual(fb.description_nonbmp(text_of(p)), [])


# --------------------------------------------------------------------------- #
# Fixing clears all issues
# --------------------------------------------------------------------------- #
class TestFixClearsIssues(unittest.TestCase):
    def test_fix_makes_diagnosis_empty(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                self.assertEqual(fb.diagnose(fb.fix_text(text_of(p))), [])

    def test_fix_is_idempotent(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                once = fb.fix_text(text_of(p))
                twice = fb.fix_text(once)
                self.assertEqual(fb.diagnose(twice), [])
                self.assertEqual(once, twice)

    @unittest.skipUnless(SCHEMA is not None, "lxml/schema not available")
    def test_fixed_books_are_schema_clean(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                errs = fb.schema_issues(fb.fix_text(text_of(p)).encode("utf-8"), SCHEMA, False)
                self.assertEqual(errs, [], errs)

    @unittest.skipUnless(SCHEMA is not None, "lxml/schema not available")
    def test_good_books_are_schema_clean(self):
        for p in GOOD:
            with self.subTest(book=os.path.basename(p)):
                _name, raw = fb.read_fb2_bytes(p)
                self.assertEqual(fb.schema_issues(raw, SCHEMA, False), [])


# --------------------------------------------------------------------------- #
# Content preservation
# --------------------------------------------------------------------------- #
class TestContentPreserved(unittest.TestCase):
    def test_image_bytes_preserved(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                o, f = text_of(p), fb.fix_text(text_of(p))
                self.assertEqual(sorted(images(f).values()), sorted(images(o).values()))

    def test_body_prose_preserved(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                o, f = text_of(p), fb.fix_text(text_of(p))
                self.assertEqual(body_prose(f), body_prose(o))

    def test_annotation_preserved_except_emoji(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                o, f = text_of(p), fb.fix_text(text_of(p))
                expected = "".join(ch for ch in annotation(o) if ord(ch) <= 0xFFFF)
                self.assertEqual(annotation(f), expected)

    def test_body_emoji_preserved(self):
        # the body emoji lives in a Series B chapter body and must survive the fix
        for token in ("SeriesB_13", "SeriesB_14", "SeriesB_15"):
            p = find_bad(token)
            fixed = fb.fix_text(text_of(p))
            body = fixed[fixed.find("</description>"):]
            self.assertIn(HEART, body)

    def test_metadata_book_specific_preserved(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                o, f = text_of(p), fb.fix_text(text_of(p))
                self.assertEqual(first_group(r"<book-title>(.*?)</book-title>", o),
                                 first_group(r"<book-title>(.*?)</book-title>", f))
                self.assertEqual(first_group(r'<sequence[^>]*number="(\d+)"', o),
                                 first_group(r'<sequence[^>]*number="(\d+)"', f))
                ti_o = first_group(r"<title-info>(.*?)</title-info>", o)
                ti_f = first_group(r"<title-info>(.*?)</title-info>", f)
                self.assertEqual(first_group(r"<first-name>(.*?)</first-name>", ti_o),
                                 first_group(r"<first-name>(.*?)</first-name>", ti_f))
                self.assertEqual(first_group(r"<last-name>(.*?)</last-name>", ti_o),
                                 first_group(r"<last-name>(.*?)</last-name>", ti_f))


# --------------------------------------------------------------------------- #
# Images: valid ids, resolvable refs, cover/cover1/cover2 naming
# --------------------------------------------------------------------------- #
class TestImages(unittest.TestCase):
    def test_all_binary_ids_valid_and_refs_resolve(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                f = fb.fix_text(text_of(p))
                ids = set(images(f))
                for b in ids:
                    self.assertTrue(fb.is_valid_xsid(b), f"invalid id {b}")
                for h in hrefs(f):
                    self.assertIn(h, ids, f"unresolved href #{h}")

    def test_series_b_15_multi_image_naming(self):
        p = find_bad("SeriesB_15")
        ids = list(images(fb.fix_text(text_of(p))))
        self.assertEqual(ids, ["cover.jpg", "cover1.jpg", "cover2.png"])

    def test_dates_are_valid_xsdate_after_fix(self):
        for p in BAD:
            with self.subTest(book=os.path.basename(p)):
                f = fb.fix_text(text_of(p))
                for v in re.findall(r'<date\b[^>]*\bvalue="([^"]*)"', f):
                    self.assertRegex(v, r"^\d{4}-\d{2}-\d{2}$")


# --------------------------------------------------------------------------- #
# Pure-function unit tests
# --------------------------------------------------------------------------- #
class TestHelpers(unittest.TestCase):
    def test_is_valid_xsid(self):
        for ok in ("cover", "cover.jpg", "a3182e224-1.png", "_x", "img1"):
            self.assertTrue(fb.is_valid_xsid(ok), ok)
        for bad in ("9f91a5c5-x.jpg", "1abc", "911846ae.jpg", ""):
            self.assertFalse(fb.is_valid_xsid(bad), bad)

    def test_normalize_date_truncates_value_keeps_text(self):
        self.assertEqual(
            fb.normalize_date('<date value="2025-08-20 08:29">2025-08-20 08:29</date>'),
            '<date value="2025-08-20">2025-08-20 08:29</date>')

    def test_normalize_date_leaves_valid_value(self):
        s = '<date value="2025-08-20">2025-08-20 08:29</date>'
        self.assertEqual(fb.normalize_date(s), s)

    def test_ext_of(self):
        self.assertEqual(fb.ext_of("cover.jpg"), ".jpg")
        self.assertEqual(fb.ext_of("x.png"), ".png")
        self.assertEqual(fb.ext_of("cover"), ".jpg")

    def test_strip_nonbmp_description_only(self):
        text = (f"<description><title-info><book-title>T{BOOK_EMOJI}</book-title>"
                f"</title-info></description><body><p>keep {HEART}</p></body>")
        out = fb.strip_nonbmp_description(text)
        self.assertNotIn(BOOK_EMOJI, out)
        self.assertIn(HEART, out)  # body emoji untouched


# --------------------------------------------------------------------------- #
# Universal source -> target CLI behaviour
# --------------------------------------------------------------------------- #
class TestRunCLI(unittest.TestCase):
    def test_collect_books_picks_both_formats(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.fb2"), "w").close()
            open(os.path.join(d, "b.fb2.zip"), "w").close()
            open(os.path.join(d, "c.txt"), "w").close()
            got = {os.path.basename(p) for p in fb.collect_books(d, False)}
            self.assertEqual(got, {"a.fb2", "b.fb2.zip"})

    def test_convert_writes_only_bad_files_and_log(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "out")
            log = os.path.join(d, "report.log")
            rc = quiet_run(fb.SRC_DIR, target, log, check_only=False, strict=False, recursive=False)
            written = set(os.listdir(target))
            self.assertEqual(written, {os.path.basename(p) for p in BAD})
            self.assertTrue(os.path.exists(log))
            self.assertEqual(rc, 0)  # every bad file fixed cleanly
            # log mentions an OK file and a fixed file
            with open(log, encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("[FIXED]", content)
            self.assertIn("[OK]", content)

    def test_check_only_writes_nothing_and_flags_failures(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "out")
            log = os.path.join(d, "report.log")
            rc = quiet_run(fb.SRC_DIR, target, log, check_only=True, strict=False, recursive=False)
            self.assertFalse(os.path.isdir(target) and os.listdir(target))
            self.assertTrue(os.path.exists(log))
            self.assertEqual(rc, 1)  # bad files present

    def test_output_format_preserved_for_both_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "src")
            os.makedirs(src)
            # a bad .fb2.zip kept as-is
            zip_book = find_bad("SeriesB_14")
            zname = os.path.basename(zip_book)
            with open(zip_book, "rb") as fh:
                write_bytes(os.path.join(src, zname), fh.read())
            # a bad book provided as a BARE .fb2
            _n, raw = fb.read_fb2_bytes(find_bad("SeriesB_15"))
            write_bytes(os.path.join(src, "bare15.fb2"), raw)

            target = os.path.join(d, "out")
            log = os.path.join(d, "r.log")
            quiet_run(src, target, log, False, False, False)

            outs = set(os.listdir(target))
            self.assertIn(zname, outs)                 # .fb2.zip preserved
            self.assertIn("bare15.fb2", outs)          # .fb2 preserved
            # the .fb2 output is a real (uncompressed) fb2, the .zip is a zip
            with open(os.path.join(target, "bare15.fb2"), "rb") as fh:
                self.assertTrue(fh.read().lstrip().startswith(b"<?xml"))
            self.assertTrue(zipfile.is_zipfile(os.path.join(target, zname)))

    def test_recursive_finds_nested_books(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "a", "b")
            os.makedirs(sub)
            _n, raw = fb.read_fb2_bytes(find_bad("SeriesB_15"))
            write_bytes(os.path.join(sub, "nested.fb2"), raw)
            flat = fb.collect_books(d, recursive=False)
            deep = fb.collect_books(d, recursive=True)
            self.assertEqual(flat, [])
            self.assertEqual([os.path.basename(p) for p in deep], ["nested.fb2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""Release files: the .publiccheck scan (words, rules, personal paths) inside binaries, zip / apk / tar archives,
and notes from CHANGELOG.md. Made-up names only."""
import bz2
import gzip
import hashlib
import io
import json
import lzma
import os
import random
import re
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish_public as pp  # noqa: E402

# Made-up name, built at run time so this file holds no blocked word itself.
FAKE = "Zed" + "Fakeperson"
CHECKS = [(FAKE, re.compile(FAKE, re.I))]  # the old call form: a list of (label, regex)
BS = "\\"
PDB = "E" + ":" + BS + "Someplace" + BS + "obj" + BS + "Release" + BS + "app.pdb"
HOME = "C" + ":" + BS + "Users" + BS + "SOMEUSER" + BS + "src"


NOISE = random.Random(3).randbytes


def checks():
    return pp.Checks.of(words=[FAKE])


def zipped(files):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, d in files.items():
            zf.writestr(n, d)
    return bio.getvalue()


class ReleaseAssetTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="relassets_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path(self, name, data):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def changelog(self, text):
        os.makedirs(os.path.join(self.dir, "copy"), exist_ok=True)
        with open(os.path.join(self.dir, "copy", "CHANGELOG.md"), "w", encoding="utf-8") as f:
            f.write(text)
        return os.path.join(self.dir, "copy")

    def test_clean_exe_passes(self):
        exe = self.path("app.exe", b"MZ\0\0" + "Keeping awake".encode("utf-16-le"))
        self.assertEqual(pp.scan_release_files([exe], CHECKS), [])

    def test_name_in_utf16_string_of_exe_blocks(self):
        exe = self.path("app.exe", b"MZ\0\0" + ("Copyright " + FAKE).encode("utf-16-le"))
        self.assertEqual(len(pp.scan_release_files([exe], CHECKS)), 1)

    def test_name_at_an_odd_offset_in_utf16_blocks(self):
        exe = self.path("app.exe", b"MZ\0" + ("Copyright " + FAKE).encode("utf-16-le"))
        self.assertEqual(len(pp.scan_release_files([exe], CHECKS)), 1)

    def test_name_inside_a_zipped_licence_blocks(self):
        z = os.path.join(self.dir, "app.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("app.exe", b"MZ\0\0clean")
            zf.writestr("LICENSE", "Copyright 2026 %s\n" % FAKE)
        found = pp.scan_release_files([z], CHECKS)
        self.assertTrue(any("app.zip/LICENSE" in f for f in found), found)

    def test_name_in_a_zipped_file_name_blocks(self):
        z = os.path.join(self.dir, "app.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("%s/app.exe" % FAKE, b"MZ\0\0clean")
        found = pp.scan_release_files([z], CHECKS)
        self.assertTrue(any("file names" in f for f in found), found)

    def test_allow_lines_are_respected(self):
        exe = self.path("app.exe", ("by " + FAKE).encode("utf-8"))
        self.assertEqual(pp.scan_release_files([exe], CHECKS, allow=("by " + FAKE,)), [])

    def test_missing_file_stops(self):
        with self.assertRaises(pp.Fail):
            pp.scan_release_files([os.path.join(self.dir, "nope.zip")], CHECKS)


    def test_new_checks_form_finds_the_word_split_by_utf16(self):
        exe = self.path("app.exe", b"MZ\0\0" + ("Copyright " + FAKE).encode("utf-16-le"))
        found = pp.scan_release_files([exe], checks())
        self.assertTrue(any(FAKE in f for f in found), found)

    def test_personal_path_in_exe_utf8_and_utf16(self):
        for data in (b"MZ\x90\0" + PDB.encode() + b"\0", b"MZ\x90" + PDB.encode("utf-16-le"),
                     b"MZ\0\0" + HOME.encode("utf-16-le") + b"\0\0",
                     b"MZ\0\0" + HOME.replace(BS, BS + BS).encode("utf-16-le")):
            exe = self.path("app.exe", data)
            found = pp.scan_release_files([exe], checks())
            self.assertTrue(any("personal path" in f for f in found), (data, found))

    def test_word_inside_an_apk(self):
        apk = self.path("app.apk", zipped({"AndroidManifest.xml": b"\0\1bin", "classes.dex":
                                           b"dex\n035\0" + ("by " + FAKE).encode("utf-8") + b"\0"}))
        found = pp.scan_release_files([apk], checks())
        self.assertTrue(any("app.apk/classes.dex" in f for f in found), found)

    def test_nested_zip(self):
        inner = zipped({"README.txt": "made by %s\n" % FAKE})
        z = self.path("outer.zip", zipped({"inner.zip": inner}))
        found = pp.scan_release_files([z], checks())
        self.assertTrue(any("outer.zip/inner.zip/README.txt" in f for f in found), found)

    def test_tar_gz(self):
        bio = io.BytesIO()
        with tarfile.open(fileobj=bio, mode="w:gz") as tf:
            data = ("path " + HOME + "\n").encode()
            info = tarfile.TarInfo("pkg/notes.txt")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        t = self.path("app.tar.gz", bio.getvalue())
        found = pp.scan_release_files([t], checks())
        self.assertTrue(any("notes.txt" in f and "personal path" in f for f in found), found)

    def test_plain_gz(self):
        g = self.path("log.gz", gzip.compress(("by " + FAKE).encode()))
        self.assertTrue(pp.scan_release_files([g], checks()))

    def test_clean_archives_pass(self):
        apk = self.path("app.apk", zipped({"a.txt": "hello", "b.bin": bytes(range(256)) * 50}))
        self.assertEqual(pp.scan_release_files([apk], checks()), [])

    # 3 Dec 2026: an archive that opens is scanned by its names and files, not by its compressed bytes
    # (deflate output gave 3 chance path hits on every Relay pack); one that does not open is reported.
    def test_clean_zip_gives_no_finding(self):
        z = self.path("clean.zip", zipped({"a.txt": "hello\n", "dir/b.py": "x = 1\n"}))
        self.assertEqual(pp.scan_release_files([z], checks()), [])

    def test_compressed_bytes_are_not_scanned_as_text(self):
        parts = pp._archive_parts("p.zip", zipped({"a.txt": "hello\n" * 50}))
        self.assertNotIn("p.zip", [n for n, _ in parts])
        self.assertIn("p.zip (file names)", [n for n, _ in parts])

    def test_word_inside_a_member_is_found(self):
        z = self.path("w.zip", zipped({"docs/readme.md": "made by %s\n" % FAKE}))
        found = pp.scan_release_files([z], checks())
        self.assertTrue(any("w.zip/docs/readme.md" in f for f in found), found)

    def test_word_in_a_member_name_is_found(self):
        z = self.path("n.zip", zipped({"%s-notes/readme.md" % FAKE: "clean\n"}))
        found = pp.scan_release_files([z], checks())
        self.assertTrue(any("n.zip (file names)" in f for f in found), found)

    def test_word_in_a_nested_zip_member_name_is_found(self):
        inner = zipped({"%s.txt" % FAKE: "clean\n"})
        z = self.path("o.zip", zipped({"inner.zip": inner}))
        found = pp.scan_release_files([z], checks())
        self.assertTrue(any("o.zip/inner.zip (file names)" in f for f in found), found)

    def test_word_in_zip_comment_or_prefix_is_found(self):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("a.txt", "clean\n")
            zf.comment = ("by " + FAKE).encode()
        found = pp.scan_release_files([self.path("c.zip", bio.getvalue())], checks())
        self.assertTrue(any("c.zip (outside the compressed data)" in f for f in found), found)
        sfx = ("MZ stub by " + FAKE + "\n").encode() + zipped({"a.txt": "clean\n"})
        found = pp.scan_release_files([self.path("s.exe", sfx)], checks())
        self.assertTrue(any("s.exe (outside the compressed data)" in f for f in found), found)

    def test_corrupt_zip_keeps_the_raw_scan_and_is_reported(self):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("a.txt", "zzzz by %s\n" % FAKE)
        data = bytearray(bio.getvalue())
        data[data.index(b"zzzz")] = ord("y")              # the stored data no longer matches its CRC
        found = pp.scan_release_files([self.path("bad.zip", bytes(data))], checks())
        self.assertTrue(any("bad.zip could not be read as a zip" in f for f in found), found)
        self.assertTrue(any(f.startswith("release file bad.zip matches") for f in found), found)

    def test_truncated_zip_is_reported(self):
        data = zipped({"a.txt": "clean\n"})[:-30]           # the end record is cut off
        found = pp.scan_release_files([self.path("cut.zip", data)], checks())
        self.assertTrue(any("cut.zip could not be opened" in f for f in found), found)

    def test_corrupt_gz_is_reported(self):
        data = gzip.compress(b"clean text\n" * 20)[:-12]
        found = pp.scan_release_files([self.path("bad.gz", data)], checks())
        self.assertTrue(any("bad.gz could not be gunzipped" in f for f in found), found)

    # Round 3 (2026-12-03): every byte but each entry's compressed data is scanned; problems block.
    def found(self, name, data):
        return pp.scan_release_files([self.path(name, data)], checks())

    def assertWord(self, found, where):
        self.assertTrue(any(where in f and FAKE in f for f in found), found)

    def assertProblem(self, found, text):
        self.assertTrue(any(text in f for f in found), found)

    def test_word_in_a_member_comment_is_found(self):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
            i = zipfile.ZipInfo("a.txt")
            i.comment = ("by " + FAKE).encode()
            zf.writestr(i, "clean\n")
        self.assertWord(self.found("mc.zip", bio.getvalue()), "mc.zip (outside the compressed data)")

    def test_word_in_a_member_extra_field_is_found(self):
        word = FAKE.encode()
        for name, wide in (("me.zip", False), ("mw.zip", True)):
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
                i = zipfile.ZipInfo("a.txt")
                body = FAKE.encode("utf-16-le") if wide else word
                i.extra = struct.pack("<HH", 0xCAFE, len(body)) + body
                zf.writestr(i, "clean\n")
            self.assertWord(self.found(name, bio.getvalue()), name + " (outside the compressed data)")

    def test_bytes_after_the_end_record_are_found(self):
        data = zipped({"a.txt": "clean\n"}) + ("trailer by " + FAKE).encode()
        found = self.found("t.zip", data)
        self.assertTrue(any(FAKE in f for f in found), found)

    def test_bytes_between_members_are_found(self):
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w", method) as zf:
                zf.writestr("a.txt", "clean\n")
                zf.fp.write(("gap by " + FAKE).encode())
                zf.start_dir = zf.fp.tell()             # the next entry goes after the gap, the gap stays
                zf.writestr("b.txt", "clean\n")
            self.assertIn(FAKE.encode(), bio.getvalue())
            self.assertWord(self.found("g.zip", bio.getvalue()), "g.zip (outside the compressed data)")

    def test_entry_header_that_disagrees_with_the_directory_blocks(self):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("a.txt", "clean text\n")
        data = bytearray(bio.getvalue())
        data[18:22] = struct.pack("<I", 3)                # the entry header now says 3 packed bytes
        self.assertProblem(self.found("x.zip", bytes(data)), "x.zip could not be read as a zip")

    def test_junk_after_a_compressed_stream_is_found(self):
        tail = ("junk by " + FAKE).encode()
        for name, packed in (("j.bz2", bz2.compress(b"clean\n" * 20)), ("j.xz", lzma.compress(b"clean\n" * 20)),
                             ("j.gz", gzip.compress(b"clean\n" * 20))):
            found = self.found(name, packed + tail)
            self.assertWord(found, name + " (outside the compressed data)")
            self.assertProblem(found, "bytes after its compressed data")

    def test_a_second_joined_stream_is_unpacked(self):
        for name, pack in (("m.gz", gzip.compress), ("m.bz2", bz2.compress), ("m.xz", lzma.compress)):
            data = pack(b"clean\n" * 20) + pack(("made by " + FAKE + "\n").encode())
            found = self.found(name, data)
            self.assertWord(found, name + " (")
            self.assertFalse(any("bytes after" in f for f in found), found)

    def test_nesting_deeper_than_the_limit_blocks(self):
        data = zipped({"deep.txt": "clean\n"})
        for _ in range(pp.MAX_NEST + 1):
            data = zipped({"in.zip": data})
        self.assertProblem(self.found("n5.zip", data), "nested deeper than %d levels" % pp.MAX_NEST)
        shallow = zipped({"in.zip": zipped({"deep.txt": "by %s\n" % FAKE})})
        found = self.found("n2.zip", shallow)
        self.assertWord(found, "n2.zip/in.zip/deep.txt")
        self.assertFalse(any("nested deeper" in f for f in found), found)

    def test_size_limits_block_and_never_crash(self):
        with mock.patch.object(pp, "RELEASE_MAX_MEMBER", 4000):
            self.assertProblem(self.found("big.zip", zipped({"a.bin": NOISE(5000)})), "the limit for one file")
        with mock.patch.object(pp, "RELEASE_MAX_TOTAL", 6000):
            data = zipped({"a.bin": NOISE(4000), "b.bin": NOISE(4000)})
            self.assertProblem(self.found("tot.zip", data), "the limit for one release file")
        with mock.patch.object(pp, "RATIO_FLOOR", 1000):
            self.assertProblem(self.found("bomb.zip", zipped({"z.bin": b"\0" * 400000})), "times its packed size")
            self.assertProblem(self.found("bomb.gz", gzip.compress(b"\0" * 400000)), "times its packed size")
        with mock.patch.object(pp, "RELEASE_MAX_FILE", 100):
            self.assertProblem(self.found("huge.bin", b"x" * 200), "huge.bin is larger than")
            self.assertProblem(pp.release_blob_findings("huge.bin", b"x" * 200, checks()), "huge.bin is larger than")

    def test_word_in_utf16_big_endian_is_found(self):
        for pad in (b"", b"!"):
            data = pad + ("made by " + FAKE).encode("utf-16-be")
            self.assertWord(self.found("be.bin", data), "be.bin")
            self.assertWord(self.found("bez.zip", zipped({"note.bin": data})), "bez.zip/note.bin")

    def test_archive_kinds_the_tool_cannot_open_block(self):
        kinds = {"a.7z": b"7z\xbc\xaf\x27\x1c", "a.rar": b"Rar!\x1a\x07\x00", "a.cab": b"MSCF",
                 "a.msi": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a.zst": b"\x28\xb5\x2f\xfd"}
        for name, magic in kinds.items():
            self.assertProblem(self.found(name, magic + NOISE(64)), "cannot be read, so it was not checked")
        iso = bytearray(NOISE(0x8100))
        iso[0x8001:0x8006] = b"CD001"
        self.assertProblem(self.found("a.iso", bytes(iso)), "this kind of archive (iso)")
        inner = self.found("w.zip", zipped({"in.7z": kinds["a.7z"] + NOISE(64)}))
        self.assertProblem(inner, "w.zip/in.7z: this kind of archive (7z)")

    def test_plain_files_are_not_called_unreadable(self):
        for name, data in (("a.py", b"x = 1\n"), ("a.ico", b"\0\0\1\0" + NOISE(64)),
                           ("a.json", b"{}"), ("a.ps1", "\ufeffWrite-Host hi\n".encode("utf-8"))):
            self.assertEqual(self.found(name, data), [], name)

    # Round 4 (2026-12-03): unused bytes in an entry's data, a second archive behind the zip, tighter magic.
    @staticmethod
    def swell(data, extra):
        """A one-entry zip whose entry's packed size is raised by len(extra) in both headers, extra placed there."""
        data = bytearray(data)
        n, e = struct.unpack("<HH", data[26:30])
        csize = struct.unpack("<I", data[18:22])[0]
        end = 30 + n + e + csize
        data[18:22] = struct.pack("<I", csize + len(extra))
        eocd = data.rfind(b"PK\x05\x06")
        cd = struct.unpack("<I", data[eocd + 16:eocd + 20])[0]
        data[cd + 20:cd + 24] = struct.pack("<I", csize + len(extra))
        data[eocd + 16:eocd + 20] = struct.pack("<I", cd + len(extra))
        return bytes(data[:end]) + extra + bytes(data[end:])

    def test_unused_bytes_in_an_entry_s_data_block_for_every_method(self):
        tail = (" tail by " + FAKE).encode()
        for method in (zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, zipfile.ZIP_STORED):
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w", method) as zf:
                zf.writestr("a.txt", "clean text\n" * 20)
            data = self.swell(bio.getvalue(), tail)
            with zipfile.ZipFile(io.BytesIO(data)) as zf:      # an ordinary reader still opens it
                self.assertEqual(zf.read("a.txt"), b"clean text\n" * 20)
            found = self.found("u%d.zip" % method, data)
            self.assertWord(found, "u%d.zip/a.txt (bytes in its packed data after the end of it)" % method)
            self.assertProblem(found, "u%d.zip/a.txt has %d bytes in its packed data after the end of it"
                               % (method, len(tail)))

    def test_a_stored_entry_shorter_than_its_size_blocks(self):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("a.txt", "clean text\n")
        data = bytearray(bio.getvalue())
        data[22:26] = struct.pack("<I", 500)                  # the entry header now says 500 unpacked bytes
        eocd = data.rfind(b"PK\x05\x06")
        cd = struct.unpack("<I", data[eocd + 16:eocd + 20])[0]
        data[cd + 24:cd + 28] = struct.pack("<I", 500)
        self.assertProblem(self.found("short.zip", bytes(data)), "short.zip could not be read as a zip")

    def test_a_second_archive_behind_a_zip_blocks(self):
        first = zipped({"a.txt": ("made by %s\n" % FAKE) * 30})
        self.assertNotIn(FAKE.encode(), first)                # the word is only in deflated form
        found = self.found("two.zip", first + zipped({"b.txt": "clean\n"}))
        self.assertProblem(found, "two.zip: a second archive is hidden in it")
        fake_end = b"PK\x05\x06" + bytes(18)                 # an empty end record: readers see an empty zip
        found = self.found("fake.zip", first + fake_end)
        self.assertProblem(found, "fake.zip: a second archive is hidden in it")
        for magic in (gzip.compress(b"clean\n"), bz2.compress(b"clean\n"), lzma.compress(b"clean\n"),
                      b"7z\xbc\xaf\x27\x1c" + bytes(8)):
            data = zipped({"a.txt": "clean\n"})
            self.assertProblem(self.found("t.zip", data + magic), "t.zip: a second archive is hidden in it")
            self.assertProblem(self.found("s.exe", b"MZ stub " + magic + data), "s.exe: a second archive is hidden")

    def test_a_plain_self_extractor_stub_still_passes(self):
        stub = b"MZ\x90\x00" + bytes(60) + b"This program cannot be run in DOS mode.\r\n" + NOISE(0)
        data = stub + zipped({"a.txt": "clean\n", "b/c.txt": "clean too\n"})
        self.assertEqual(self.found("sfx.exe", data), [])
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:      # data descriptors are its own records
            with zf.open("s.txt", "w") as f:
                f.write(b"clean\n" * 50)
        self.assertEqual(self.found("dd.zip", bio.getvalue()), [])
        # a stub that itself holds a zip signature (real self-extractors often do) blocks, by rule
        self.assertProblem(self.found("sig.exe", b"MZ look for PK\x05\x06 here " + data[len(stub):]),
                           "sig.exe: a second archive is hidden in it")

    def test_zip64_end_records_are_its_own(self):
        bio = io.BytesIO()
        with mock.patch.object(zipfile, "ZIP_FILECOUNT_LIMIT", 3):      # 5 entries then need the zip64 end records
            with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
                for k in range(5):
                    zf.writestr("f%d.txt" % k, "clean\n")
        self.assertIn(b"PK\x06\x06", bio.getvalue())
        self.assertEqual(self.found("z64.zip", bio.getvalue()), [])
        self.assertProblem(self.found("z64t.zip", bio.getvalue() + b"PK\x06\x07" + bytes(16)),
                           "a second archive is hidden in it")

    def test_text_that_only_looks_like_gz_or_bz2_is_plain(self):
        for name, data in (("g.txt", b"\x1f\x8b not a gzip file\n"), ("b.txt", b"BZh9 is not a bzip2 file\n"),
                           ("c.txt", b"BZh notes\n")):
            self.assertEqual(self.found(name, data), [], name)
        for name, data in (("g.gz", gzip.compress(("by %s\n" % FAKE).encode())),
                           ("b.bz2", bz2.compress(("by %s\n" % FAKE).encode())),
                           ("e.bz2", bz2.compress(b""))):
            self.assertEqual(pp._archive_kind(data), name.split(".")[1], name)
        self.assertWord(self.found("g.gz", gzip.compress(("by %s\n" % FAKE).encode())), "g.gz (gunzipped)")
        self.assertWord(self.found("b.bz2", bz2.compress(("by %s\n" % FAKE).encode())), "b.bz2 (bunzipped)")

    def test_cab_magic_is_kept_strict_even_on_text(self):
        # cab readers do not check the reserved bytes after MSCF, so text starting with MSCF still blocks (safe side)
        self.assertProblem(self.found("m.txt", b"MSCF is a text line\n"), "this kind of archive (cab)")
        self.assertProblem(self.found("m.cab", b"MSCF" + bytes(4) + NOISE(40)), "this kind of archive (cab)")

    def test_a_gzip_trailer_that_does_not_match_blocks(self):
        g = gzip.compress(b"clean text\n" * 20)
        self.assertProblem(self.found("crc.gz", g[:-8] + b"12345678"), "crc.gz could not be gunzipped")

    def test_notes_come_from_changelog_with_sha256(self):
        copy = self.changelog("﻿# Changelog\n\n## v0.2.0 - 2026-12-03\n\n- New thing.\n\n## v0.1.0\n\n- Old.\n")
        asset = self.path("app.zip", b"data")
        notes, generate = pp.release_notes(copy, "v0.2.0", [asset])
        self.assertFalse(generate)
        self.assertIn("- New thing.", notes)
        self.assertNotIn("- Old.", notes)
        self.assertIn(hashlib.sha256(b"data").hexdigest() + "  app.zip", notes)

    def test_notes_carry_the_build_line_the_public_update_check_reads(self):
        relay = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "relay")
        if not os.path.isfile(os.path.join(relay, "update_notice.py")):
            self.skipTest("this repo has no update check")
        sys.path.insert(0, relay)
        self.addCleanup(sys.path.remove, relay)
        import update_notice
        stamp = json.dumps({"version": "20261228.220000", "label": "5.3-public", "edition": "public"})
        packs = [self.path(n + ".zip", zipped({n + "/Relay/pack_version.json": stamp})) for n in ("RelayPack", "RelayPack-mac")]
        copy = self.changelog("# Changelog\n\n## v5.3\n\n- New thing.\n")
        notes, _ = pp.release_notes(copy, "v5.3", packs)
        self.assertEqual(notes.count("Relay 5.3, build 20261228.220000\n\n"), 1)
        folder = Path(self.dir) / "installed"
        folder.mkdir()
        (folder / "pack_version.json").write_text(json.dumps({"version": "20261201.000000", "edition": "public"}))
        reply = lambda request, timeout: io.BytesIO(json.dumps({"body": notes}).encode())
        update_notice.check_public(folder, folder / "data", opener=reply)
        seen = json.loads((folder / "data" / update_notice.RELEASE_FILE).read_text(encoding="utf-8"))
        self.assertEqual((seen["label"], seen["version"], seen["whats_new"]), ("5.3", "20261228.220000", ["New thing."]))
        self.assertEqual(pp.build_lines([self.path("other.zip", zipped({"a.txt": "x"}))]), [])

    def test_version_prefix_does_not_match_a_longer_version(self):
        copy = self.changelog("# Changelog\n\n## v0.1.10\n\n- Ten.\n\n## v0.1.1\n\n- One.\n")
        notes, _ = pp.release_notes(copy, "v0.1.1", [])
        self.assertIn("- One.", notes)
        self.assertNotIn("- Ten.", notes)

    def test_notes_refuse_a_version_missing_from_changelog(self):
        copy = self.changelog("# Changelog\n\n## v0.1.0\n\n- Old.\n")
        with self.assertRaises(pp.Fail):
            pp.release_notes(copy, "v0.2.0", [])

    def test_no_changelog_falls_back_to_github_notes(self):
        os.makedirs(os.path.join(self.dir, "copy"))
        asset = self.path("app.zip", b"data")
        notes, generate = pp.release_notes(os.path.join(self.dir, "copy"), "v0.2.0", [asset])
        self.assertTrue(generate)
        self.assertIn(hashlib.sha256(b"data").hexdigest(), notes)


if __name__ == "__main__":
    unittest.main()

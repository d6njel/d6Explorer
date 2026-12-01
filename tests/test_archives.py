import io
import os
import shutil
import stat
import subprocess
import tarfile
import threading
import unittest
import zipfile
from unittest import mock

from tests.base import SafeTestCase

from d6explorer.core import archives
from d6explorer.core.archives import (CompressJob, ExtractJob, archive_kind, base_name, check_entries,
                                      first_volume, list_archive, parse_lsar, parse_slt)


class Resolver:
    def __init__(self, conflict="skip", passwords=(), confirm=True):
        self.conflict, self.passwords, self.confirm = conflict, list(passwords), confirm
        self.questions = []

    def __call__(self, question):
        self.questions.append(question)
        if question.kind == "conflict":
            return {"action": self.conflict}
        if question.kind == "password":
            return self.passwords.pop(0) if self.passwords else None
        return self.confirm


def run(job, **answers):
    job.resolver = Resolver(**answers)
    return job.run_sync()


class ArchiveTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.make_tree({"in": {"foo": {"a.txt": "AAA", "unter": {"b.txt": "BBB"}}, "lose.txt": "L"}, "out": {}})
        self.src, self.out = self.tmp / "in", self.tmp / "out"

    def seven(self, name, *items, options=()):
        archive = self.tmp / name
        subprocess.run([archives.seven_tool(), "a", *options, str(archive), "--", *items], cwd=self.src, check=True,
                       capture_output=True)
        return str(archive)

    def tar(self, name, mode="w", members=("foo",)):
        archive = self.tmp / name
        with tarfile.open(archive, mode, format=tarfile.GNU_FORMAT) as handle:
            for member in members:
                handle.add(self.src / member, arcname=member)
        return str(archive)

    def assert_clean(self):
        self.assertEqual([n for n in os.listdir(self.out) if n.startswith((".d6x-", ".d6part-"))], [])

    def test_formats_here_and_subfolder(self):
        cases = [self.seven("foo.zip", "foo"), self.seven("foo.7z", "foo"), self.tar("foo.tar"),
                 self.tar("foo.tar.gz", "w:gz"), self.tar("foo.tar.xz", "w:xz"), self.tar("foo.tar.bz2", "w:bz2")]
        for archive in cases:
            for mode in ("here", "subfolder"):
                with self.subTest(archive=os.path.basename(archive), mode=mode):
                    shutil.rmtree(self.out)
                    self.out.mkdir()
                    result = run(ExtractJob([archive], str(self.out), mode))
                    self.assertTrue(result.ok, (result.errors, result.details))
                    self.assertEqual(os.listdir(self.out), ["foo"], "kein foo/foo")
                    self.assertEqual(self.read(self.out / "foo" / "unter" / "b.txt"), "BBB")
                    self.assert_clean()

    def test_subfolder_names(self):
        archive = self.seven("paket.zip", "foo", "lose.txt")
        self.assertTrue(run(ExtractJob([archive], str(self.out), "subfolder")).ok)
        self.assertTrue(run(ExtractJob([archive], str(self.out), "subfolder")).ok)
        self.assertEqual(sorted(os.listdir(self.out)), ["paket", "paket (2)"])
        self.assertEqual(self.read(self.out / "paket (2)" / "lose.txt"), "L")
        self.assertEqual(base_name("/x/foto.tar.gz"), "foto")
        self.assertEqual(base_name("/x/film.part01.rar"), "film")
        self.assertEqual(base_name("/x/a.7z.001"), "a")

    @unittest.skipUnless(shutil.which("xz"), "xz fehlt")
    def test_single_file_compressor(self):
        subprocess.run(f"xz -c '{self.src}/lose.txt' > '{self.tmp}/lose.txt.xz'", shell=True, check=True)
        result = run(ExtractJob([str(self.tmp / "lose.txt.xz")], str(self.out), "here"))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.out / "lose.txt"), "L")

    def _zip(self, name, entries):
        archive = self.tmp / name
        with zipfile.ZipFile(archive, "w") as handle:
            for entry in entries:
                handle.writestr(entry, "boese")
        return str(archive)

    def test_traversal_rejected(self):
        for number, entry in enumerate(("../boese.txt", "a/../../boese.txt", str(self.tmp / "boese.txt"),
                                        "..\\boese.txt", "C:\\boese.txt")):
            archive = self._zip(f"t{number}.zip", ["ok.txt", entry])
            result = run(ExtractJob([archive], str(self.out), "here"))
            self.assertFalse(result.ok, entry)
            self.assertIn("unsichere Pfade", result.errors[0], entry)
            self.assertEqual(os.listdir(self.out), [], entry)
        self.assertFalse((self.tmp / "boese.txt").exists())
        self.assertEqual(sorted(n for n in os.listdir(self.tmp) if not n.endswith(".zip")), ["in", "out"])

    def test_traversal_inside_tar_gz_rejected(self):
        archive = self.tmp / "t.tar.gz"
        with tarfile.open(archive, "w:gz") as handle:
            info = tarfile.TarInfo("../boese.txt")
            info.size = 1
            handle.addfile(info, io.BytesIO(b"x"))
        result = run(ExtractJob([str(archive)], str(self.out), "here"))
        self.assertIn("unsichere Pfade", result.errors[0])
        self.assertEqual(os.listdir(self.out), [])
        self.assertFalse((self.tmp / "boese.txt").exists())

    def _links(self, name, links, files=()):
        archive = self.tmp / name
        with tarfile.open(archive, "w:gz" if name.endswith("gz") else "w", format=tarfile.GNU_FORMAT) as handle:
            for entry, target in links:
                info = tarfile.TarInfo(entry)
                info.type, info.linkname = tarfile.SYMTYPE, target
                handle.addfile(info)
            for entry in files:
                info = tarfile.TarInfo(entry)
                info.size, info.mode = 1, 0o6755
                handle.addfile(info, io.BytesIO(b"x"))
        return str(archive)

    def test_dangerous_links_removed(self):
        for name in ("l.tar", "l.tar.gz"):
            shutil.rmtree(self.out)
            self.out.mkdir()
            archive = self._links(name, [("d/etc", "/etc"), ("d/hoch", "../.."), ("d/gut", "datei")], ["d/datei"])
            job = ExtractJob([archive], str(self.out), "here")
            result = run(job)
            self.assertTrue(result.ok, (result.errors, result.details))
            self.assertEqual(sorted(os.listdir(self.out / "d")), ["datei", "gut"])
            self.assertEqual(os.readlink(self.out / "d" / "gut"), "datei")
            self.assertEqual(len(job.warnings), 2, job.warnings)
            self.assertIn("unsichere", result.summary)
            self.assertEqual(os.stat(self.out / "d" / "datei").st_mode & (stat.S_ISUID | stat.S_ISGID), 0)
            self.assert_clean()

    def test_writing_through_link_rejected(self):
        archive = self._links("w.tar", [("dir", str(self.tmp))], ["dir/eingeschleust"])
        result = run(ExtractJob([archive], str(self.out), "here"))
        self.assertIn("unsichere Pfade", result.errors[0])
        self.assertFalse((self.tmp / "eingeschleust").exists())

    def test_reused_top_folder_cannot_link_to_siblings(self):
        archive = self._links("foo.tar", [("foo/raus", "../foo/../x")], ["foo/x"])
        result = run(ExtractJob([archive], str(self.out), "subfolder"))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(os.listdir(self.out / "foo"), ["x"])

    def test_zip_symlink_to_outside_removed(self):
        os.symlink("/etc", self.src / "foo" / "etc")
        archive = self.seven("s.zip", "foo", options=["-snl"])
        result = run(ExtractJob([archive], str(self.out), "here"))
        self.assertTrue(result.ok, result.errors)
        self.assertFalse(os.path.lexists(self.out / "foo" / "etc"))

    def test_password(self):
        archive = self.seven("e.7z", "foo", options=["-pgeheim", "-mhe=on"])
        job = ExtractJob([archive], str(self.out), "here")
        result = run(job, passwords=["falsch", "falsch", "falsch", "falsch"])
        self.assertFalse(result.ok)
        self.assertIn("Falsches Passwort", result.errors[0])
        self.assertEqual(len(job.resolver.questions), 3)
        self.assertEqual(os.listdir(self.out), [])
        job = ExtractJob([archive], str(self.out), "here")
        result = run(job, passwords=["falsch", "geheim"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual([q.data["wrong"] for q in job.resolver.questions], [False, True])
        self.assertEqual(self.read(self.out / "foo" / "a.txt"), "AAA")

    def test_password_zip_and_dialog_cancel(self):
        archive = self.seven("e.zip", "lose.txt", options=["-pgeheim"])
        self.assertTrue(run(ExtractJob([archive], str(self.out)), passwords=[]).cancelled)
        self.assertEqual(os.listdir(self.out), [])
        result = run(ExtractJob([archive], str(self.out)), passwords=["geheim"])
        self.assertTrue(result.ok, result.errors)
        job = ExtractJob([archive], str(self.out), password="geheim", kind="rar")
        self.assertTrue(run(job, conflict="replace").ok, job.errors)

    def test_unar_wrong_password(self):
        archive = self.seven("u.zip", "lose.txt", options=["-pgeheim"])
        job = ExtractJob([archive], str(self.out), kind="rar")
        result = run(job, passwords=["nein", "nein", "nein"])
        self.assertIn("Falsches Passwort", result.errors[0])
        self.assertEqual(os.listdir(self.out), [])

    def test_damaged_and_not_an_archive(self):
        good = self.seven("g.7z", "foo")
        with open(good, "rb") as handle:
            (self.tmp / "kaputt.7z").write_bytes(handle.read()[:60])
        (self.tmp / "unsinn.zip").write_text("kein Archiv")
        for name in ("kaputt.7z", "unsinn.zip", "fehlt.zip"):
            result = run(ExtractJob([str(self.tmp / name)], str(self.out)))
            self.assertFalse(result.ok, name)
            self.assertRegex(result.errors[0], "beschädigt|nicht unterstützt|nicht gefunden", name)
            self.assert_clean()
        self.assertEqual(os.listdir(self.out), [])

    def test_conflict_asks_and_skip_keeps_content(self):
        archive = self.seven("k.zip", "foo")
        self.make_tree({"foo": {"a.txt": "BESTAND"}}, self.out)
        job = ExtractJob([archive], str(self.out), "here")
        self.assertTrue(run(job, conflict="skip").ok)
        self.assertEqual(self.read(self.out / "foo" / "a.txt"), "BESTAND")
        self.assertEqual(job.resolver.questions[0].kind, "conflict")
        self.assert_clean()

    def test_cancel_leaves_no_staging(self):
        (self.src / "gross.bin").write_bytes(os.urandom(1 << 20) * 40)
        archive = self.seven("c.7z", "gross.bin")
        job = ExtractJob([archive], str(self.out))
        original = job._run_seven

        def slow(*args, **kwargs):
            threading.Timer(0.02, job.cancel).start()
            return original(*args, **kwargs)

        job._run_seven = slow
        result = run(job)
        self.assertTrue(result.cancelled)
        self.assertEqual(os.listdir(self.out), [])

    def test_unar_command_for_rar(self):
        self.assertEqual(archive_kind("/x/A.RAR"), "rar")
        self.assertEqual(archive_kind("/x/a.part1.rar"), "rar")
        self.assertEqual(archive_kind("/x/a.7z"), "7z")
        self.assertIsNone(archive_kind("/x/a.docx"))
        self.make_tree({"f.part1.rar": "x", "f.part2.rar": "x"})
        self.assertEqual(first_volume(str(self.tmp / "f.part2.rar")), str(self.tmp / "f.part1.rar"))
        job = ExtractJob([str(self.tmp / "f.part2.rar"), str(self.tmp / "f.part1.rar")], str(self.out))
        self.assertEqual(job.archives, [str(self.tmp / "f.part1.rar")])
        calls = []

        def fake_run(args, on_line):
            calls.append(args)
            return 0, ""

        job._run = fake_run
        job._staging = str(self.out)
        job._run_unar(job.archives[0], str(self.out), "pw", 1)
        self.assertEqual(os.path.basename(calls[0][0]), "unar")
        self.assertEqual(calls[0][1:], ["-o", str(self.out), "-D", "-f", "-p", "pw", job.archives[0]])

    def test_unar_path_real(self):
        archive = self.seven("r.zip", "foo")
        result = run(ExtractJob([archive], str(self.out), "subfolder", kind="rar"))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(os.listdir(self.out), ["r"])
        self.assertEqual(self.read(self.out / "r" / "foo" / "unter" / "b.txt"), "BBB")

    def test_parsers(self):
        info = parse_lsar('{"lsarContents":[{"XADFileName":"a","XADFileSize":3,"XADIsEncrypted":1},'
                          '{"XADFileName":"l","XADIsLink":1,"XADLinkDestination":"/etc"}]}')
        self.assertTrue(info.encrypted and info.entries[1].is_link)
        self.assertEqual(info.total_size, 3)
        info = parse_slt("Path = d\nFolder = +\nSize = 0\n\nPath = d/f\nSize = 7\nAttributes = A -rw-r--r--\n",
                         "x.7z")
        self.assertEqual(info.top_level_names, ["d"])
        check_entries(info)

    def test_missing_tool_message(self):
        with mock.patch.object(archives.proc, "which", return_value=None):
            with self.assertRaises(archives.ArchiveError) as caught:
                list_archive(str(self.tmp / "x.rar"))
        self.assertEqual(str(caught.exception), archives.helpers.install_hint("lsar"))

    def test_compress_roundtrip(self):
        os.symlink("a.txt", self.src / "foo" / "verweis")
        for fmt in ("zip", "7z", "tar.gz", "tar.xz"):
            with self.subTest(fmt):
                sources = [str(self.src / "foo"), str(self.src / "lose.txt")]
                result = run(CompressJob(sources, str(self.out), "-paket", fmt))
                self.assertTrue(result.ok, (result.errors, result.details))
                target = self.tmp / f"x-{fmt.replace('.', '-')}"
                target.mkdir()
                extracted = run(ExtractJob([str(self.out / f"-paket.{fmt}")], str(target)))
                self.assertTrue(extracted.ok, extracted.errors)
                self.assertEqual(self.read(target / "foo" / "unter" / "b.txt"), "BBB")
                self.assertEqual(self.read(target / "lose.txt"), "L")
                self.assertEqual(os.readlink(target / "foo" / "verweis"), "a.txt")
        self.assert_clean()

    def test_compress_conflict_password_and_errors(self):
        sources = [str(self.src / "lose.txt")]
        (self.out / "p.7z").write_text("bestand")
        self.assertTrue(run(CompressJob(sources, str(self.out), "p", "7z"), confirm=False).cancelled)
        self.assertTrue(run(CompressJob(sources, str(self.out), "p", "7z", "geheim")).ok)
        self.assertEqual(self.read(self.out / "p.7z"), "bestand")
        with self.assertRaises(archives.PasswordRequired):
            list_archive(str(self.out / "p (2).7z"))
        self.assertFalse(run(CompressJob(sources, str(self.out), "t", "tar.gz", "pw")).ok)
        self.assertFalse(run(CompressJob(sources, str(self.out), "a/b", "zip")).ok)
        result = run(CompressJob([str(self.src / "gibtsnicht")], str(self.out), "n", "zip"))
        self.assertFalse(result.ok)
        self.assertFalse((self.out / "n.zip").exists())
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()

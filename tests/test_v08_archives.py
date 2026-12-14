from pathlib import Path
import tempfile
import stat
import unittest
import zipfile
from openremote_agent.config import Config
from openremote_agent.engine import Agent

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.root=self.base/"sandbox"
        self.agent=Agent(Config("test",self.root,self.base/"state",role="operator"))
    def tearDown(self):
        self.agent.close()
        self.temp.cleanup()
    def test_roundtrip(self):
        a=self.agent
        (self.root/"sub").mkdir()
        (self.root/"sub/data.bin").write_bytes(bytes(range(256))*100)
        (self.root/"text.txt").write_text("hello")
        r=a.archive_create("bundle.zip",["sub/data.bin","text.txt"])
        self.assertTrue(r["created"])
        self.assertEqual(len(a.archive_list("bundle.zip")["entries"]),2)
        self.assertEqual(a.archive_extract("bundle.zip","out")["phase"],"dry_run")
        self.assertFalse((self.root/"out").exists())
        self.assertEqual(a.archive_extract("bundle.zip","out",False)["files_written"],2)
        self.assertEqual((self.root/"out/sub/data.bin").read_bytes(),
                         (self.root/"sub/data.bin").read_bytes())
        with self.assertRaises(FileExistsError):
            a.archive_extract("bundle.zip","out",False)
        with self.assertRaises(FileExistsError):
            a.archive_create("bundle.zip",["text.txt"])
        self.assertFalse(any(x.name.startswith(".openremote-zip-") for x in self.root.iterdir()))
    def test_reject_unsafe_entries(self):
        a=self.agent
        cases=[("../escape",None),("/escape",None),("a/../escape",None),("C:/escape",None),
               ("badlink",stat.S_IFLNK|0o777)]
        for idx,(name,mode) in enumerate(cases):
            path=f"bad{idx}.zip"
            with zipfile.ZipFile(self.root/path,"w") as z:
                info=zipfile.ZipInfo(name)
                if mode:
                    info.create_system=3
                    info.external_attr=mode<<16
                z.writestr(info,"malicious")
            with self.assertRaises(ValueError):
                a.archive_extract(path,"out",False)
            self.assertFalse((self.root/"out").exists())
        self.assertFalse((self.base/"escape").exists())
    def test_conflict_links_and_limits(self):
        a=self.agent
        with zipfile.ZipFile(self.root/"conflict.zip","w") as z:
            z.writestr("a","x")
            z.writestr("a/b","y")
        with self.assertRaises(ValueError):
            a.archive_list("conflict.zip")
        (self.root/"link").symlink_to(self.base,target_is_directory=True)
        with self.assertRaises((ValueError,OSError)):
            a.archive_create("bad.zip",["link/file"])
        self.assertFalse((self.root/"bad.zip").exists())
        with self.assertRaises((ValueError,OSError)):
            a.archive_extract("conflict.zip","link/out",False)
        with zipfile.ZipFile(self.root/"too-many.zip","w") as z:
            for i in range(257):z.writestr(str(i),"x")
        with self.assertRaises(ValueError):
            a.archive_list("too-many.zip")

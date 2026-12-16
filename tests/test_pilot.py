import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import readme_reality

ROOT = Path(__file__).resolve().parents[1]
COMMAND = "python -m unittest discover -s tests -v"
OPEN = "<!-- readme-reality-check:quickstart begin -->"
CLOSE = "<!-- readme-reality-check:quickstart end -->"


def hashes(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


class RealityTest(unittest.TestCase):
    def pilot(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ready = Path(tmp.name)
        shutil.copy2(ROOT/"readme_reality.py",ready)
        shutil.copytree(ROOT/"fixture",ready/"fixture")
        return ready

    def invoke(self, tool, profile="patchproof"):
        env = dict(os.environ, README_REALITY_QA_SECRET="must-not-appear")
        process = subprocess.run([sys.executable,"-B",str(tool/"readme_reality.py"),"--profile",profile,"--json"],
                                 cwd=tool,text=True,capture_output=True,env=env,timeout=70)
        self.assertNotIn("must-not-appear",process.stdout + process.stderr)
        return process.returncode,json.loads(process.stdout)

    def test_archived_patchproof_clean_pass_and_checkout_unchanged(self):
        tool = self.pilot()
        original=hashes(tool)
        code, report=self.invoke(tool)
        self.assertEqual(code,0)
        self.assertEqual(report["verdict"],"pass")
        self.assertEqual(report["readme_sha256"], original["fixture/README.md"])
        self.assertEqual(report["source_version"]["archive_sha256"],"65eb80a9bf4cd3018684f7a738477f5b42408a7cb4c7e1675d700cd8cf787443")
        self.assertEqual([(s["id"],s["verdict"],s["exit_code"]) for s in report["stages"]],
                         [("demo","pass",0),("tests","pass",0)])
        self.assertTrue(all(s["network_isolated"] for s in report["stages"]))
        self.assertGreater(report["stages"][0]["generated"]["bytes"],150)
        self.assertIn("Ran 5 tests",report["stages"][1]["output"])
        self.assertEqual(original,hashes(tool))

    def test_pinned_known_failure_is_not_mislabeled_as_blocked(self):
        tool = self.pilot()
        original=hashes(tool)
        code, report=self.invoke(tool,"patchproof-known-fail")
        self.assertEqual(code,1)
        self.assertEqual(report["verdict"],"failed")
        self.assertEqual([s["verdict"] for s in report["stages"]],["pass","failed"])
        self.assertEqual(report["stages"][-1]["exit_code"],1)
        self.assertIn("test_intentional_failure_for_reporting",report["stages"][-1]["output"])
        self.assertEqual(original,hashes(tool))

    def test_altered_second_line_blocks_before_first_stage(self):
        tool = self.pilot()
        readme=tool/"fixture"/"README.md"
        readme.write_text(readme.read_text().replace(COMMAND,COMMAND+" --failfast",1))
        code, report = self.invoke(tool)
        self.assertEqual(code,2)
        self.assertEqual(report["verdict"],"blocked")
        self.assertEqual(report["stages"],[])
        self.assertIn("allowlist",report["reason"])

    def test_external_fences_and_inert_markers_are_ignored(self):
        tool = self.pilot()
        readme=tool/"fixture"/"README.md"
        lines = f'```markdown\n{OPEN}\npython -c "raise SystemExit(98)"\n{CLOSE}\n```\n'
        readme.write_text(lines + readme.read_text() + "\n```sh\nfalse\n```\n")
        code, report = self.invoke(tool)
        self.assertEqual(code,0)
        self.assertEqual(report["readme_sha256"],hashlib.sha256(readme.read_bytes()).hexdigest())
        self.assertEqual(len(report["stages"]),2)

    def test_unknown_marker_blocks_and_no_fixture_runs(self):
        tool = self.pilot()
        readme=tool/"fixture"/"README.md"
        readme.write_text(readme.read_text()+f"\n{CLOSE}\n")
        code, report = self.invoke(tool)
        self.assertEqual(code,2)
        self.assertEqual(report["stages"],[])
        self.assertIn("marker",report["reason"])

    def test_changed_runtime_fingerprint_never_executes(self):
        tool = self.pilot()
        file=tool/"fixture"/"runtime"/"patchproof.py"
        file.write_bytes(file.read_bytes()+b"\n# changed even when safe\n")
        code, report = self.invoke(tool)
        self.assertEqual(code,2)
        self.assertEqual(report["stages"],[])
        self.assertIn("fingerprint",report["reason"])


    def test_preflight_does_not_spawn_for_an_invalid_last_command(self):
        root = self.pilot()
        readme = root/"fixture"/"README.md"
        readme.write_text(readme.read_text().replace(COMMAND,COMMAND+" --failfast",1))
        with patch("readme_reality.subprocess.Popen") as spawn:
            report = readme_reality.check("patchproof",root)
        spawn.assert_not_called()
        self.assertEqual(report["stages"],[])
        self.assertEqual(report["verdict"],"blocked")

    def test_even_byte_identical_runtime_symlink_is_not_followed(self):
        tool = self.pilot()
        source = tool/"fixture"/"runtime"/"patchproof.py"
        same_bytes = tool/"identical-fixture-input.bin"
        source.rename(same_bytes)
        source.symlink_to(same_bytes)
        code,report = self.invoke(tool)
        self.assertEqual(code,2)
        self.assertEqual(report["stages"],[])
        self.assertIn("unsafe",report["reason"])

    def test_missing_namespace_support_blocks_before_spawn(self):
        with patch("readme_reality.os.access",return_value=False), patch("readme_reality.subprocess.Popen") as spawn:
            report = readme_reality.check("patchproof",self.pilot())
        spawn.assert_not_called()
        self.assertEqual(report["verdict"],"blocked")
        self.assertIsNotNone(report["readme_sha256"])
        self.assertIsNotNone(report["fixture_sha256"])
        self.assertEqual(report["stages"],[])

    def test_direct_tool_does_not_import_a_sibling_named_like_stdlib(self):
        tool = self.pilot()
        (tool/"copy.py").write_text("raise RuntimeError('untrusted sibling was imported')\n")
        code,report = self.invoke(tool)
        self.assertEqual(code,0)
        self.assertEqual(report["verdict"],"pass")

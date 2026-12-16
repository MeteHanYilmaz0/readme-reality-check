#!/usr/bin/env python3
"""Probe the marked quickstart of one explicitly trusted, bundled release fixture."""

from __future__ import annotations

import sys

# Direct script mode normally adds the tool directory to the stdlib import
# search. Ignore sibling files there; isolated mode is recommended as well.
if __name__ == "__main__" and not sys.flags.isolated and not getattr(sys.flags,"safe_path",False):
    if sys.path:
        sys.path.pop(0)

from argparse import ArgumentParser
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
from tempfile import TemporaryDirectory


ARCHIVE_SHA256 = "65eb80a9bf4cd3018684f7a738477f5b42408a7cb4c7e1675d700cd8cf787443"
ARCHIVE_README_SHA256 = "c1cd1213c6dd12c8b55a69c3dd0b6f91bd5ed15a2235e3f8607cc37894cc440d"
ROOT = Path(__file__).resolve().parent
PROFILE_NAMES = ("patchproof","patchproof-known-fail")
OPEN = "<!-- readme-reality-check:quickstart begin -->"
CLOSE = "<!-- readme-reality-check:quickstart end -->"
MARKER = re.compile(r"^ {0,3}<!--\s*readme-reality-check:", re.IGNORECASE)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
NAMESPACE = re.compile(r"net:\[[0-9]+\]\Z")
MAX_README = 128 * 1024
MAX_RUNTIME = 128 * 1024
STAGE_TIMEOUT = 45
EXIT = {"pass":0,"failed":1,"blocked":2,"error":3}

RELEASE_PINS = {
    "patchproof.py": "61f9eef0864b9efcd6cd078e661b502835dad472c2a176d0f7636fdf9134f0f8",
    "demo/before.txt": "89f96349904a14eec9d55de416ebb62d64531c8d80a453c8f615846826d782e4",
    "demo/shipping.py": "7db1c0b265d6c42df13fd7fdc520d689cfe59661f5f634f52bc9752c6ef6fadf",
    "demo/test_shipping.py": "7f7faad83c39cff17c81c747d681a9068601ae08b0e1bf733c7b947b99756d65",
    "tests/test_cli.py": "4022cbde211417c2d65e7cbba70f7cf3bfc65be2bddf4fbcb9f25ba242ead207",
}
FAILURE_PIN = "5349a67164e5dcdcaa6f259843f74846a34013c95e83151bc58c5a536a3160b1"
COMMAND_STARTED = "README_REALITY_CHECK_NAMESPACE_OK "
NAMESPACE_GUARD = """
import os, sys
actual = os.readlink("/proc/self/ns/net")
if not actual.startswith("net:[") or actual == sys.argv[1]:
    sys.exit("Fresh network namespace could not be verified")
print("README_REALITY_CHECK_NAMESPACE_OK " + actual, flush=True)
os.execv(sys.executable, [sys.executable, "-I", "-B", "-S", *sys.argv[2:]])
"""


@dataclass(frozen=True)
class Stage:
    id: str
    doc_line: str
    approved_args: tuple[str,...]
    generated: str | None = None


RECIPE = (
    Stage("demo","python patchproof.py demo shipping.py demo/before.txt --html PatchProof-Demo.html",
          ("patchproof.py","demo","shipping.py","demo/before.txt","--html","PatchProof-Demo.html"),
          "PatchProof-Demo.html"),
    Stage("tests","python -m unittest discover -s tests -v",("-m","unittest","discover","-s","tests","-v")),
)


class Blocked(ValueError):
    """Preflight refused the input; no README commands are authorized to run."""


def fingerprint(digests: dict[str,str]) -> str:
    canonical = json.dumps(digests,sort_keys=True,separators=(",",":")).encode("ascii")
    return sha256(canonical).hexdigest()


def read_regular(root: Path, relative: str, max_bytes: int) -> bytes:
    """Read a bounded exact path without following links or opening a FIFO as input."""
    with ExitStack() as close:
        directory_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        current = os.open(root,directory_flags)
        close.callback(os.close,current)
        *parents, leaf = relative.split("/")
        for folder in parents:
            current = os.open(folder,directory_flags,dir_fd=current)
            close.callback(os.close,current)
        fd = os.open(leaf,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=current)
        close.callback(os.close,fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            raise OSError("Not a bounded regular file")
        with os.fdopen(fd,"rb",closefd=False) as stream:
            data = stream.read(max_bytes+1)
        if len(data) > max_bytes:
            raise OSError("File exceeded size limit")
        return data


def marked_recipe(readme: bytes) -> None:
    """Resolve one literal top-level quickstart, ignoring examples in other fences."""
    try:
        text = readme.decode("utf-8").replace("\r\n","\n")
    except UnicodeDecodeError as exc:
        raise Blocked("README is not valid UTF-8") from exc
    if "\r" in text or "\x00" in text:
        raise Blocked("Unexpected README line format")
    lines = text.split("\n")
    fence = None
    markers = []
    for number,line in enumerate(lines):
        match = FENCE.fullmatch(line)
        if fence is not None:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            continue
        if MARKER.match(line):
            if line not in {OPEN,CLOSE}:
                raise Blocked("Unknown or malformed README marker")
            markers.append((number,line))
        elif match:
            fence = match[1]
    if [marker for _,marker in markers] != [OPEN,CLOSE]:
        raise Blocked("Expected exactly one matched quickstart marker pair")
    start,end = markers[0][0],markers[1][0]
    expected = ["```sh",*(step.doc_line for step in RECIPE),"```"]
    if lines[start+1:end] != expected:
        raise Blocked("Marked quickstart differs from the exact named allowlist; no steps started")


def checked_source(root: Path, profile: str) -> tuple[dict[str,bytes],str]:
    inputs = {name:("fixture/runtime/"+name,digest) for name,digest in RELEASE_PINS.items()}
    if profile == "patchproof-known-fail":
        inputs["tests/test_known_failure.py"] = ("fixture/failure/test_known_failure.py",FAILURE_PIN)
    verified = {}
    actual = {}
    for target,(local,digest) in inputs.items():
        try:
            data = read_regular(root,local,MAX_RUNTIME)
        except OSError as exc:
            raise Blocked(f"Fixture unavailable or unsafe: {target}") from exc
        actual[target] = sha256(data).hexdigest()
        if actual[target] != digest:
            raise Blocked(f"Fixture fingerprint changed: {target}")
        verified[target] = data
    return verified,fingerprint(actual)


def network_precondition() -> tuple[str,str]:
    if not sys.platform.startswith("linux") or not hasattr(os,"O_NOFOLLOW"):
        raise Blocked("This pilot requires Linux network namespaces")
    tool = next((path for path in ("/usr/bin/unshare","/bin/unshare") if os.access(path,os.X_OK)),None)
    try:
        namespace = os.readlink("/proc/self/ns/net")
    except OSError as exc:
        raise Blocked("Host network namespace cannot be identified") from exc
    if not tool or not NAMESPACE.fullmatch(namespace):
        raise Blocked("Linux network isolation is unavailable; no steps started")
    return tool,namespace


def _capture_stage(unshare: str, host_net: str, step: Stage, work: Path, private: Path) -> dict:
    home, tmp = private/"home", private/"tmp"
    clean_env = {"HOME":str(home),"TMPDIR":str(tmp),"TMP":str(tmp),"TEMP":str(tmp),"LC_ALL":"C.UTF-8",
                 "TZ":"UTC","PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1"}
    args = [unshare,"-Urn","--",sys.executable,"-I","-B","-S","-c",NAMESPACE_GUARD,host_net,*step.approved_args]
    with subprocess.Popen(args,cwd=work,env=clean_env,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True,shell=False) as proc:
        timed_out = False
        try:
            stdout,_ = proc.communicate(timeout=STAGE_TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout,_ = proc.communicate()
        code = proc.returncode
    text = stdout.decode("utf-8","replace")
    proof, _, payload = text.partition("\n")
    child_net = proof.removeprefix(COMMAND_STARTED)
    isolated = proof.startswith(COMMAND_STARTED) and NAMESPACE.fullmatch(child_net) is not None and child_net != host_net
    if not isolated:
        return {"id":step.id,"network_isolated":False,"verdict":"not-started",
                "exit_code":None,"output":"New network namespace was not verified."}
    outcome = "error" if timed_out else "pass" if code == 0 else "failed"
    # Report bounded output from the pinned process only, not README contents or caller env.
    display = payload.replace(str(private),"<scratch>").strip()
    if len(display) > 3500:
        display = "[earlier output omitted]\n" + display[-3500:]
    record = {"id":step.id,"readme_command":step.doc_line,"network_isolated":True,
              "verdict":outcome,"exit_code":code if not timed_out else None,"output":display}
    if timed_out:
        record["reason"] = f"Allowed process exceeded {STAGE_TIMEOUT} seconds"
    if step.generated and outcome == "pass":
        try:
            data = read_regular(work,step.generated,512*1024)
            if not data:
                raise OSError("Empty generated report")
        except OSError:
            record["verdict"] = "error"
            record["reason"] = "Expected newly generated report was not found"
        else:
            record["generated"] = {"name":step.generated,"sha256":sha256(data).hexdigest(),"bytes":len(data)}
    return record


def check(profile: str, root: Path = ROOT) -> dict:
    report = {
        "scope":"Selected marked quickstart only; not the entire README or a general sandbox.",
        "profile":profile,"allowlist_version":"patchproof-quickstart-v1","source_version":{
            "name":"PatchProof prototype snapshot / trusted runtime subset",
            "archive_sha256":ARCHIVE_SHA256,"archive_readme_sha256":ARCHIVE_README_SHA256,
            "synthetic_failure_test":profile == "patchproof-known-fail",
        },
        "readme_sha256":None,"fixture_sha256":None,"stages":[],
    }
    try:
        if profile not in PROFILE_NAMES:
            raise Blocked("Unknown trusted fixture profile")
        if not sys.platform.startswith("linux") or not hasattr(os,"O_NOFOLLOW"):
            raise Blocked("This pilot requires Linux network namespaces")
        try:
            readme = read_regular(root,"fixture/README.md",MAX_README)
        except OSError as exc:
            raise Blocked("Bundled README unavailable or unsafe") from exc
        report["readme_sha256"] = sha256(readme).hexdigest()
        marked_recipe(readme)
        files, fixture_sha = checked_source(root,profile)
        report["fixture_sha256"] = fixture_sha
        unshare,host_net = network_precondition()
    except Blocked as exc:
        report.update(verdict="blocked",reason=str(exc))
        return report

    report["verdict"] = "pass"
    try:
        with TemporaryDirectory(prefix="readme-reality-",dir="/tmp") as temp:
            private = Path(temp)
            work = private/"work"
            for folder in (work,private/"home",private/"tmp"):
                folder.mkdir()
            # Only verified in-memory bytes enter the fresh tree.
            for name,data in files.items():
                target = work/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(data)
            for step in RECIPE:
                record = _capture_stage(unshare,host_net,step,work,private)
                if record["verdict"] == "not-started":
                    report.update(verdict="error" if report["stages"] else "blocked",
                                  reason=f"{step.id}: new network namespace not verified; stage not started")
                    break
                report["stages"].append(record)
                if record["verdict"] != "pass":
                    report["verdict"] = record["verdict"]
                    report["reason"] = f"Stopped at stage: {step.id}"
                    break
    except OSError:
        report.update(verdict="error",reason="Could not prepare or run the disposable fixture")
    return report


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--profile",default="patchproof",help="patchproof or patchproof-known-fail")
    parser.add_argument("--json",action="store_true",help="write the complete evidence report to stdout")
    args = parser.parse_args()
    report = check(args.profile)
    if args.json:
        print(json.dumps(report,indent=2,ensure_ascii=False))
    else:
        print(f"{report['verdict'].upper()} · {report['profile']} · selected quickstart only")
        print(f"README SHA-256:  {report['readme_sha256'] or 'unavailable'}")
        print(f"Source archive:  {report['source_version']['archive_sha256']}")
        print(f"Fixture SHA-256: {report['fixture_sha256'] or 'unverified'}")
        for stage in report["stages"]:
            print(f"{stage['id']}: {stage['verdict']} (exit {stage['exit_code']})")
            if stage.get("generated"):
                print("  Generated in scratch: " + stage["generated"]["name"])
        if report.get("reason"):
            print(report["reason"])
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())

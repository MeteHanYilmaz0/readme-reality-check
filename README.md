# README Reality Check

Did the two commands in this selected quickstart actually run against their
release fixture? The pilot reads one marked Markdown block, checks **all** lines
and input hashes, then replays the named recipe using a disposable copy.
It does not automatically run a README you give it.

## Run

Python 3.10+ on Linux with `unshare` and user/network namespaces available.
Windows direct execution is unsupported (use a verified Linux namespace environment).
There are no Python packages to install.

```sh
python -B -m unittest discover -s tests -v && python -I -B readme_reality.py --profile patchproof --json
```

Expected-positive: `patchproof`. The actual archived PatchProof demo writes
a new HTML file in scratch and reports `MISSED` for the illustrative shipping
boundary. That is PatchProof’s finding, not a README stage failure. Its
archived development test step runs **five** tests.

Expected-negative:

```sh
python -I -B readme_reality.py --profile patchproof-known-fail --json
```

The demo step still runs normally. This second profile adds one **deliberately
failing synthetic test** after copying the same release inputs; the test step
exits 1. This is not a release defect.

## Exact scope

- `fixture/README.md` is a **derived marked copy** of an earlier
  PatchProof prototype README. Its own SHA-256 is not the archived README’s
  SHA-256. Top-level markers are literal and must occur exactly once:
  `<!-- readme-reality-check:quickstart begin -->` and
  `<!-- readme-reality-check:quickstart end -->`. Between them the one
  `sh` fence must match the named two-command whitelist, in order.
  Other README fences are ignored.
- Five runtime files are byte-identical to an earlier first-party PatchProof
  prototype snapshot. Source archive SHA-256:
  `65eb80a9bf4cd3018684f7a738477f5b42408a7cb4c7e1675d700cd8cf787443`.
  The snapshot is a fixture for reproducible tests, not a copy of the current
  PatchProof repository. It excludes prebuilt HTML; the intentionally failing
  test is separately pinned. There is no Git fetch, checkout script or repo
  path option. Only the verified bytes are copied into a fresh temporary tree.
- Runtime files are checked against fixed file content hashes. The report
  records SHA-256 over the canonical mapping of runtime paths to content
  hashes, plus the separate README hash and source archive version.
  A harmless change outside the marked block may change the README hash
  without changing the approved recipe or executable fixture.
- Commands are mapped to literal argv, never parsed by a shell. Each stage
  starts only after a fresh **Linux network namespace** is proven. The
  process receives a minimal environment, separate scratch home and TMP
  directories. File access is **not** OS-sandboxed: only run these trusted
  bundled inputs in this trusted tool, never arbitrary repositories.
- The report covers the **selected block only**, not the entire README.
  It records stage exits and stops on a failed step. Exit **0**: pass;
  **1**: ran an approved command that failed; **2**: blocked before the
  first command; **3**: execution/reporting error. Unsupported namespace
  environments fail closed instead of silently running the commands.

To see a blocked example without touching released files, make a copy of
this package and append `--failfast` to the second command **inside** the
marked section in the copy. The report should mark it blocked, with an empty
stage list: not even the valid first command is run.

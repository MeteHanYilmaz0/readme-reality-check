# PatchProof
**Your tests are green. Do they catch the boundary your patch changed?**

PatchProof is a small Python prototype for reviewing ordinary logic changes.
It checks a selected file's added or replaced lines for simple integer
boundary conditions, deliberately flips one operator at a time, and reruns
the existing tests. No AI API, dependency install, or GitHub access is needed.

## Try it with Python 3.10+
<!-- readme-reality-check:quickstart begin -->
```sh
python patchproof.py demo shipping.py demo/before.txt --html PatchProof-Demo.html
python -m unittest discover -s tests -v
```
<!-- readme-reality-check:quickstart end -->
The baseline passes, but changing `total >= 500` to `total > 500` also passes.
Open the generated `PatchProof-Demo.html` report. The earlier prototype
archive's comparison report, `PatchProof-Fixed.html`, is not included here.
To reproduce the fix yourself, add this test inside `ShippingTests` and rerun:
```python
    def test_exact_threshold(self):
        self.assertTrue(free_shipping(500))
```
For your own trusted checkout, save the pre-change version of the Python
file as UTF-8 and use its path in place of `demo/before.txt`.

- **MISSED**: baseline and mutated suites pass; inspect the suggested probe.
- **CAUGHT**: a test assertion failed with the mutation.
- **INCONCLUSIVE**: timeout, test error, unexpected test count or other runner failure.

Scope: a file at a time, up to 12 simple comparisons, unittest discovery.
The proposed input is a hint, not a synthesis of an assertion or proof of a bug.
The copied tree protects ordinary checkout files from the mutation, but is
**not a sandbox**. Run on trusted code only. The prototype does not run public
fork PRs or post findings automatically.

## Development
```sh
python -m unittest discover -s tests -v
```

Next after review: add Git diff reader, support pytest through an explicit
trusted runner, then compare a compact PR summary against a changed-lines
mutation reporting baseline using non-security examples.

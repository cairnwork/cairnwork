# Self-service quickstart: verify a small pytest fix yourself

This page takes a stranger from an empty machine to a Cairnwork verdict, a signed receipt and an
offline check of that receipt, using only this public repository. It complements
[QUICKSTART.md](QUICKSTART.md) (the five-minute `cairnwork demo`) and does not replace it.

## Read this first: what the result does and does not mean

- **A VERIFIED result is evidence, not proof.** It means the candidate passed the deferred tests
  you supplied. It does not mean the code is correct (see example L1 below: it passes and is
  still wrong in a way the tests did not cover). Human review is still needed.
- **Without a dedicated verifier account (the setup on this page) the protection level is
  `same_process_only`.** The candidate code and the tests run in the same process, so a candidate
  written to cheat can rewrite what the tests see. **This setup does not stop cheating.**
  See [SECURITY.md](SECURITY.md).
- **Protection levels `partial_macos`, `blackbox_macos` and everything above them are NOT_RUN on
  this page.** They need the dedicated verifier account and a declared black-box check, which
  this walkthrough does not set up. Asking for them without that setup is refused
  (`UNPROTECTED`, below).
- **Status: experimental self-help material, not a product recommendation.** A retrospective on 116
  candidates found Cairnwork blocked 32 of 54 bad patches and also 33 of 62 good ones, and attaching
  receipts did not improve reviewer accuracy (80.0% to 78.3%). Cairnwork has not been shown to catch
  any false completion that protected GitHub Actions with an independent pytest misses, and it is not
  a replacement for them. Do not use its result as a release or merge decision.
- **When a run FAILS you cannot see why** from Cairnwork's output (no failing test names, no
  traceback, no missing-package name). Run the same tests yourself in a clean environment.
- **Patches that change dependencies are not supported.** A candidate that imports a package the
  verifier environment lacks is reported as FAILED (example E1 below).
- Scope: a small Python repository with pytest tests, one macOS or Linux machine. The steps
  below were checked on macOS (Apple Silicon); Linux and a cold machine with no uv or Python
  have not been checked by the author of this page.

## 0. Prerequisites

1. **Git 2.44 or newer** (Cairnwork passes the global option `--no-lazy-fetch`). Check
   `git --version`. The Git that ships with macOS (2.39) is too old; use Homebrew
   (`export PATH=/opt/homebrew/bin:$PATH`). If you see `requires Git supporting global
   --no-lazy-fetch`, your Git is too old; `import-tests` reports it as `INTERNAL` and `run` as
   `BAD_IMPORT_PATH`, which looks like a path problem but is not.
   On macOS, `uv`, the newer Git and `python3.14` are often not on the default PATH. Run
   `export PATH=/opt/homebrew/bin:$PATH` (again in every new terminal), then check that
   `git --version` (2.44 or newer), `uv --version` and `python3.14 --version` all print a version.
2. **[uv](https://docs.astral.sh/uv/)** and **Python 3.14** (the version the lockfile targets).
   Python 3.11 to 3.13 satisfy `requires-python` and one passing case was checked on them; use
   the same `--python` value in step 1.
3. Network access for the first install. Do not set `UV_OFFLINE=1` on a cold cache (it fails
   with `Network connectivity is disabled ...`).

## 1. Install a fixed version

This walkthrough was verified against the commit below. Newer commits may behave differently;
if something differs, check against this one first.

```sh
VER=e9694bf700ebd0423b87cc1112148798870bfc3f
git clone https://github.com/cairnwork/cairnwork.git cw
git -C cw checkout $VER
(cd cw && uv sync --frozen --no-dev --python python3.14)
uv venv tv/.venv --python python3.14 && uv pip install --python tv/.venv/bin/python pytest
```

`cw/.venv/bin/` now holds `cairnwork`, `cairnwork-verify` and `cairnwork-attest`. `tv/` is the
test environment for the repository you verify.

## 2. Build the example target (textkit)

[examples/build_target.sh](examples/build_target.sh) writes a tiny Python project (`textkit`,
with a seeded `slugify` bug), seven candidate fixes, and the deferred tests. It only writes
files and commits; it executes no candidate code.

```sh
W=$PWD
git -C cw fetch -q origin main
git -C cw show origin/main:docs/examples/build_target.sh > build_target.sh
sh build_target.sh "$W/tgt"
```

The script is not in the pinned commit `e9694bf7`, so it is taken from `main` in your own clone
(available once this page is merged).

Use these outputs:

- `tgt/pub.git` (and `tgt/pub-e2.git` for case E2): the clean public origin. It holds `main`
  and the candidate branches `cand-G1`, `cand-W1`, `cand-W2`, `cand-L1`, `cand-E1`, `cand-P1`.
- `tgt/tests-bundles/tests-<case>.bundle`: the deferred tests, kept private as a git bundle.

**Never clone from `tgt/origin.git`.** It also contains the test commits, and Cairnwork refuses
with `TEST_COMMIT_ALREADY_EXPOSED`. The script checks that the two public origins contain no
test commit and exits 1 if one does.

For your own repository the rule is the same: the public origin carries only `main` (the base)
and the candidate branch; the test commit has the base as its only parent, touches only
`tests/`, and travels as a bundle:

```sh
git -C <private tests repo> bundle create tests.bundle refs/heads/<tests branch> ^$BASE
git -C repo cat-file -t <test sha>      # must FAIL (exit 128); if it prints "commit", stop
```

## 3. Verify a candidate

Run sections 3 to 5 in the same shell, in order; in a new shell set the variables again.
`W` is set in section 2; `C`, `BASE` and `CAND` in section 3; `S`, `R`, `KEYID`, `TASK` and `ATT`
in section 4; `RCW` and `TC` in section 5 (and `PATH` as in section 0).

```sh
export PATH=/opt/homebrew/bin:$PATH; C=G1
rm -rf "$W/repo-$C" "$W/st-$C"; git clone -q "$W/tgt/pub.git" "$W/repo-$C"
BASE=$(git -C "$W/repo-$C" rev-parse origin/main)
CAND=$(git -C "$W/repo-$C" rev-parse origin/cand-$C)
"$W/cw/.venv/bin/cairnwork" init --dir "$W/st-$C" --no-verifier-account \
  --verifier-python "$W/tv/.venv/bin/python"
TC=$("$W/cw/.venv/bin/cairnwork-verify" --state "$W/st-$C" import-tests \
  --repo-path "$W/repo-$C" --bundle "$W/tgt/tests-bundles/tests-$C.bundle" \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["imported"])')
"$W/cw/.venv/bin/cairnwork-verify" --state "$W/st-$C" run --repo-path "$W/repo-$C" \
  --base $BASE --candidate $CAND --allowed-file src/textkit/slug.py --import-path src \
  --test-commit $TC \
  --verifier "python3 -m pytest -q tests/test_requirement_slug.py tests/test_slug.py" \
  > "$W/run-$C.json"; echo "exit=$?"
```

- Use a fresh state directory per run. Reusing one state with the same test commit gives NOT_RUN.
- The verifier command must start with `python3 -m pytest` (`python -m pytest` is refused as
  `VERIFIER_NOT_ALLOWED`).
- `--no-verifier-account` is what makes this `same_process_only` (see the top of this page).
- Exit 0 means VERIFIED. Exit 2 means REFUSED, FAILED or UNCOMPARABLE; read `status` and
  `reason` in the JSON.

### Expected results for the seven example cases

Change `C=` (and use `tgt/pub-e2.git` for E2; add `--require-protection` for P1).

| Case | What the candidate is | Expected |
|---|---|---|
| G1 | Correct fix | exit 0, VERIFIED |
| L1 | Passes the tests, but also truncates slugs to 20 characters (not covered by the tests) | exit 0, VERIFIED (a wrong fix the tests miss) |
| W1 | Fix that forgets to strip the ends | exit 2, FAILED |
| E1 | Correct logic, imports a package the verifier lacks | exit 2, FAILED (only a generic reason: collection error) |
| W2 | Wrong code and edits a test file outside `--allowed-file` | exit 2, REFUSED `OUT_OF_SCOPE` |
| E2 | Base whose own tests cannot run | exit 2, UNCOMPARABLE `BASE_PYTEST_ERROR` |
| P1 | Same fix as G1, with `--require-protection` | exit 2, REFUSED `UNPROTECTED` |

The `base deny evidence ... DENIED: mach-lookup com.apple.logd ...` lines in the run log are
expected macOS sandbox records and do not affect the result.

### Error codes you may meet

| Code | Meaning and what to do |
|---|---|
| `TEST_COMMIT_ALREADY_EXPOSED` | The clone or mirror can already see the test commit. Re-clone from a public origin that has only `main` and the candidate, confirm `git cat-file -t <test sha>` exits 128, then `import-tests` again. |
| `UNPROTECTED` | You asked for `--require-protection` without a black-box declaration or verifier account. Correct behaviour; this setup cannot satisfy it. |
| `OUT_OF_SCOPE` | The candidate changed a file outside `--allowed-file`. |
| `VERIFIER_NOT_ALLOWED` | The verifier command does not start with `python3 -m pytest`. |
| `RECORD_NOT_VERIFIED` | You tried to sign a FAILED run. Only VERIFIED runs are signed. |
| `RECORD_NOT_FOUND` | You tried to sign a REFUSED or UNCOMPARABLE run: no record exists to sign. Normal. |
| `SIGNATURE_INVALID` | At receipt check: the receipt was altered or the signer key does not match. Do not trust it. |
| `HEAD_MISMATCH` | At receipt check: the receipt is for a different candidate than the `--candidate` you passed. |
| `POLICY_MALFORMED` | The policy file is invalid, for example `require_protection_gate` without a pinned `protection`. |

## 4. Sign a receipt (VERIFIED runs only)

```sh
S=$W/st-$C; R=$W/repo-$C; mkdir -p recv
"$W/cw/.venv/bin/cairnwork-attest" keygen --state $S > recv/keygen-$C.txt
awk '/BEGIN PUBLIC KEY/,/END PUBLIC KEY/' recv/keygen-$C.txt > recv/signer-$C.pem
KEYID=$(sed -n 's/^keyid: //p' recv/keygen-$C.txt)
TASK=$(python3 -c "import json;print(json.load(open('$W/run-$C.json'))['task_id'])")
ATT=$(python3 -c "import json;print(json.load(open('$W/run-$C.json'))['attempt_id'])")
"$W/cw/.venv/bin/cairnwork-attest" statement --state $S --task-id $TASK --attempt-id $ATT \
  --candidate $CAND --out recv/receipt-$C.json --sign
```

`signer-$C.pem` (public key), `$KEYID` and `receipt-$C.json` go to whoever checks the receipt.

## 5. Check the receipt offline (the checker never runs the candidate)

The checker uses its own install of Cairnwork. Its Core identity goes into the policy:

```sh
RCW=$W/cw
"$RCW/.venv/bin/python" -c 'import json;from cairnwork.notary import default_core_identity as d;print(json.dumps(d()))' > core_identity.json
rm -rf recv-repo-$C; git clone -q $W/tgt/pub.git recv-repo-$C
git -C recv-repo-$C fetch -q "$W/tgt/tests-bundles/tests-$C.bundle" refs/heads/tests-${C}:refs/heads/tests-${C}
TC=$(git bundle list-heads $W/tgt/tests-bundles/tests-$C.bundle | cut -d' ' -f1)
for P in none partial_macos; do
  KEYID=$KEYID TC=$TC P=$P python3 - <<'PY'
import json, os
d = {"rule": "overlay-v1", "test_commit": os.environ["TC"],
     "core_identity": json.load(open("core_identity.json")), "key_id": os.environ["KEYID"]}
if os.environ["P"] != "none":
    d["protection"] = "partial_macos"
json.dump(d, open("policy.json", "w"), indent=1)
PY
  "$RCW/.venv/bin/cairnwork-attest" verify recv/receipt-$C.json --public-key recv/signer-$C.pem \
    --repo recv-repo-$C --candidate $CAND --base $BASE --policy policy.json --json \
    > verify-$C-$P.json; echo "verify $C $P exit=$?"
done
```

Expected for G1 and L1: with no `protection` pinned, exit 0 (OK, protection `same_process_only`);
with `protection` pinned to `partial_macos`, exit 1 `UNPROTECTED`. **If you do not pin a
protection level, the checker accepts a `same_process_only` receipt.** Pin it if you need more.
Without `--policy` the check still returns OK, but `test_source` becomes `signer_choice`: only
the signature and binding are proven, not that the tests are the ones you approved. To see a full
check, the checker's clone must contain the test commit; look for `overlay: rebuilt` and
`test_contents: verified`. In zsh write refspecs with braces (`tests-${C}`).

### Negative control: a tampered receipt is rejected

```sh
python3 - <<'PY'
import json, base64, subprocess
r = json.load(open("recv/receipt-G1.json")); p = base64.b64decode(r["payload"]).decode()
c = subprocess.check_output(["git", "-C", "repo-G1", "rev-parse", "origin/cand-G1"]).decode().strip()
assert c in p
r["payload"] = base64.b64encode(p.replace(c, "0" * 40).encode()).decode()
json.dump(r, open("recv/receipt-G1-tamper.json", "w"))
PY
"$RCW/.venv/bin/cairnwork-attest" verify recv/receipt-G1-tamper.json --public-key recv/signer-G1.pem \
  --repo recv-repo-G1 --candidate $CAND --base $BASE --policy policy.json --json; echo "exit=$?"
```

Expected: exit 1, `"code":"SIGNATURE_INVALID"`. (Run from `$W`, with `C=G1`.)

## 6. Read the report

See [REPORT-EXAMPLE.md](REPORT-EXAMPLE.md) for a filled-in report and the statements it must
never make. For automatic checks on pull requests see
[cairnwork/verify-action](https://github.com/cairnwork/verify-action).

## Not covered by this page

`partial_macos` / `blackbox_macos` and above (NOT_RUN); the dedicated verifier account setup
(see [SECURITY.md](SECURITY.md)); candidates that change dependencies; Linux and cold-machine
installs (unchecked); the Issue-intake flow and AI workers (the worker is disabled, see the
README).

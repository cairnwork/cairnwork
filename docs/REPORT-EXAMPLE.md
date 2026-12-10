# Verification report example (case G1, same_process_only)

> **Status: experimental self-help material, not a product recommendation.** A retrospective on 116
> candidates found Cairnwork blocked 32 of 54 bad patches and also 33 of 62 good ones, and attaching
> receipts did not improve reviewer accuracy (80.0% to 78.3%). Cairnwork has not been shown to catch
> any false completion that protected GitHub Actions with an independent pytest misses, and it is not
> a replacement for them. Do not use its result as a release or merge decision.

A report built from `run.json` and `cairnwork-attest verify --json`. Values in angle brackets
come from your own run.

| Field | Value | Source |
|---|---|---|
| Conclusion | **Tests passed (VERIFIED). This does not mean the code is correct.** | `run.json` `status` |
| Candidate tested | `<candidate sha>` | `run.json` `candidate_commit` |
| Base | `<base sha>` | `binding.base` |
| Tree actually executed | `<tree sha>` (candidate plus test overlay) | `binding.executed_tree` |
| Test source | deferred test commit `<test sha>`, written before the candidate, imported by bundle, single use; file `tests/test_requirement_slug.py` | `binding.test_commit`, `test_paths` |
| Original tests executed | yes: `python3 -m pytest -q tests/test_requirement_slug.py tests/test_slug.py`, plus a whole-suite pass-to-pass comparison; the base was run too | `binding.verifiers`, `run.json` |
| Result | pass (one of pass / fail / unknown; unknown corresponds to UNCOMPARABLE or REFUSED) | `run.json` |
| Protection level | **`same_process_only`**: candidate and tests share one process, so the candidate can alter what the tests see. **Not cheat-resistant.** | `assurance.protection` |
| Receipt check | signature OK; head, base, test contents and non-test paths match; policy pinned the test commit and Core identity | `verify --json`, `assurance` |
| Policy | `test_source=policy_pinned`; no protection pinned (pinning `partial_macos` would give `UNPROTECTED`) | `assurance` |
| What the checker cannot confirm | `verifier_runs=signer_claim` (that the tests really ran and passed is the signer's statement); `test_scope=signer_choice` (the signer chose which tests) | `assurance` |

## What this report must not claim

- **"The code is correct."** Only that this set of tests passed. Case L1 truncates long slugs to
  20 characters, is still VERIFIED, and its receipt still checks OK.
- **"Cheating is prevented / black-box protection is verified."** `same_process_only` does not
  prevent cheating; `partial_macos` and `blackbox_macos` are NOT_RUN in the self-service setup.
- **"The checker confirmed the tests ran."** That is the signer's claim (`signer_claim`); the
  checker verifies the signature and the bindings.
- **"A FAILED run means the code is wrong."** A missing package (case E1) is also FAILED, and the
  report does not show the reason.

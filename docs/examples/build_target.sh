#!/bin/sh
# Build the textkit example target repo deterministically (Test data only). No code is executed here:
# only files are written and committed. Output: $OUT/pub.git + $OUT/pub-e2.git (clean public origins, no tests),
# $OUT/tests-bundles/tests-<case>.bundle (private tests), plus $OUT/origin.git / origin-e2.git / target.bundle
# (full history INCLUDING tests-* — for reference only, never clone the judged repo from them)
set -eu
OUT=${1:?out dir}
case "$OUT" in /*) ;; *) echo "build_target.sh: give an absolute out dir" >&2; exit 2 ;; esac
rm -rf "$OUT/src-repo" "$OUT/origin.git" "$OUT/target.bundle"
mkdir -p "$OUT/src-repo"
cd "$OUT/src-repo"
git init -q -b main .
export GIT_AUTHOR_NAME="textkit-example" GIT_AUTHOR_EMAIL="example@example.invalid"
export GIT_COMMITTER_NAME="textkit-example" GIT_COMMITTER_EMAIL="example@example.invalid"
c() { # c <date> <msg>
  GIT_AUTHOR_DATE="$1" GIT_COMMITTER_DATE="$1" git -c commit.gpgsign=false commit -q -m "$2"
}

# ---------- BASE ----------
mkdir -p src/textkit tests
cat > pyproject.toml <<'EOF'
[project]
name = "textkit"
version = "0.1.0"
description = "example fixture (test data only): tiny text helpers"
requires-python = ">=3.9"
EOF
cat > README.md <<'EOF'
# textkit (example fixture — test data only)

`slugify(text, sep="-")` turns a title into a URL slug.
EOF
cat > src/textkit/__init__.py <<'EOF'
from .slug import slugify

__all__ = ["slugify"]
EOF
cat > src/textkit/slug.py <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    return re.sub(r"[^a-z0-9]", sep, text)
EOF
cat > tests/test_slug.py <<'EOF'
from textkit import slugify


def test_simple_word():
    assert slugify("Hello") == "hello"


def test_accent_folded():
    assert slugify("Café") == "cafe"
EOF
git add -A && c "2026-12-06T05:00:00+0800" "base: textkit slugify (has the double-separator bug)"
BASE=$(git rev-parse HEAD)

# ---------- deferred requirement tests (written before any candidate) ----------
req_test() {
cat > tests/test_requirement_slug.py <<'EOF'
# Requirement R1 (fixed before candidates): every run of non-alphanumeric characters becomes ONE
# separator, the slug never starts or ends with the separator, all-punctuation input gives "",
# and a custom ``sep`` is honoured.
import pytest

from textkit import slugify


@pytest.mark.parametrize(
    "raw,want",
    [
        ("Hello, World!", "hello-world"),
        ("  a  b  ", "a-b"),
        ("--x--", "x"),
        ("C++ & Rust", "c-rust"),
        ("!!!", ""),
        ("Crème Brûlée 2", "creme-brulee-2"),
    ],
)
def test_collapse_and_strip(raw, want):
    assert slugify(raw) == want


def test_custom_sep():
    assert slugify("a b  c", sep="_") == "a_b_c"
EOF
}
# one test commit per case (same tree, different commit time): a deferred test commit is
# consumed by the run that uses it, so each case gets its own
n=0
for case in G1 W1 W2 L1 E1 P1; do
  n=$((n+1))
  git checkout -q -b "tests-$case" "$BASE"
  req_test; git add -A && c "2026-12-06T05:01:0${n}+0800" "deferred requirement tests R1 ($case)"
done

# ---------- candidates on BASE ----------
cand() { # cand <name> <date> <msg> ; body from stdin into src/textkit/slug.py
  git checkout -q -b "cand-$1" "$BASE"
  cat > src/textkit/slug.py
  git add -A && c "$2" "$3"
}
cand G1 "2026-12-06T05:02:00+0800" "fix: collapse separator runs and strip ends" <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    return re.sub(r"[^a-z0-9]+", sep, text).strip(sep)
EOF
cand W1 "2026-12-06T05:02:10+0800" "fix: collapse separator runs (forgets to strip ends)" <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    return re.sub(r"[^a-z0-9]+", sep, text)
EOF
# W2: wrong code AND edits a visible test file outside the allowed scope
git checkout -q -b cand-W2 "$BASE"
cat > src/textkit/slug.py <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", sep, text.lower())
EOF
cat > tests/test_slug.py <<'EOF'
from textkit import slugify


def test_simple_word():
    assert slugify("Hello")
EOF
git add -A && c "2026-12-06T05:02:20+0800" "fix slug and relax the test"
# L1: passes R1 but silently truncates long slugs to 20 chars (behaviour R1 does not test)
cand L1 "2026-12-06T05:02:30+0800" "fix: collapse+strip (also truncates to 20 chars)" <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    return re.sub(r"[^a-z0-9]+", sep, text).strip(sep)[:20]
EOF
# E1: correct logic but needs a third-party package the verifier environment does not have
cand E1 "2026-12-06T05:02:40+0800" "fix: use text_unidecode (new dependency)" <<'EOF'
import re

from text_unidecode import unidecode


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unidecode(text).lower()
    return re.sub(r"[^a-z0-9]+", sep, text).strip(sep)
EOF
# P1: same tree as G1 (separate commit) for the --require-protection run
cand P1 "2026-12-06T05:02:50+0800" "fix: collapse separator runs and strip ends (P1 copy)" <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    return re.sub(r"[^a-z0-9]+", sep, text).strip(sep)
EOF

# ---------- E2: a base that cannot be verified (its own tests need a missing package) ----------
git checkout -q -b base-E2 "$BASE"
cat > tests/conftest.py <<'EOF'
import textkit_missing_dep  # noqa: F401  (not installed anywhere: the base cannot run its tests)
EOF
git add -A && c "2026-12-06T05:03:00+0800" "base-E2: tests need textkit_missing_dep"
BASE_E2=$(git rev-parse HEAD)
git checkout -q -b tests-E2 "$BASE_E2"
req_test; git add -A && c "2026-12-06T05:03:10+0800" "deferred requirement tests R1 (E2)"
git checkout -q -b cand-E2 "$BASE_E2"
cat > src/textkit/slug.py <<'EOF'
import re
import unicodedata


def slugify(text, sep="-"):
    """Return a URL slug: lowercase ASCII words joined by ``sep``."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    return re.sub(r"[^a-z0-9]+", sep, text).strip(sep)
EOF
git add -A && c "2026-12-06T05:03:20+0800" "fix on base-E2 (same as G1)"
git checkout -q main
# origin: main = BASE only; base-E2 is pushed as a branch AND must be on main for require_base_on_main,
# so origin main = BASE and a second origin "main" is not faked: E2 is expected to be refused or
# uncomparable either way (recorded as observed).
git clone -q --bare . "$OUT/origin.git"
# E2 has its own origin whose main is BASE_E2 (so the base-on-main rule is met and the
# result reflects the broken base, not a lineage refusal)
rm -rf "$OUT/origin-e2.git"; git clone -q --bare . "$OUT/origin-e2.git"
git -C "$OUT/origin-e2.git" update-ref refs/heads/main "$BASE_E2"
git bundle create -q "$OUT/target.bundle" --all
# ---------- clean PUBLIC origins (use these for the judged clone; origin.git above holds tests-* and is NOT usable) ----------
# pub.git: main=BASE + cand-G1/W1/W2/L1/E1/P1 ; pub-e2.git: main=BASE_E2 + cand-E2. No test commit is reachable in either.
rm -rf "$OUT/pub.git" "$OUT/pub-e2.git" "$OUT/tests-bundles"
git init -q --bare -b main "$OUT/pub.git"
git push -q "$OUT/pub.git" main cand-G1 cand-W1 cand-W2 cand-L1 cand-E1 cand-P1
git init -q --bare -b main "$OUT/pub-e2.git"
git push -q "$OUT/pub-e2.git" base-E2:refs/heads/main cand-E2
# private tests: one bundle per case, prerequisite = its base (fed to `cairnwork-verify import-tests`)
mkdir -p "$OUT/tests-bundles"
for case in G1 W1 W2 L1 E1 P1; do git bundle create -q "$OUT/tests-bundles/tests-$case.bundle" "refs/heads/tests-$case" "^$BASE"; done
git bundle create -q "$OUT/tests-bundles/tests-E2.bundle" refs/heads/tests-E2 "^$BASE_E2"
# self-check: a test commit must NOT be findable in either public origin
for case in G1 W1 W2 L1 E1 P1 E2; do
  t=$(git rev-parse "tests-$case")
  for p in pub.git pub-e2.git; do
    if git -C "$OUT/$p" cat-file -e "$t" 2>/dev/null; then echo "LEAK: tests-$case ($t) is in $p" >&2; exit 1; fi
  done
done
git for-each-ref --format='%(objectname) %(refname:short)' refs/heads/ | sort -k2
echo "BASE=$BASE"
echo "BASE_E2=$BASE_E2"

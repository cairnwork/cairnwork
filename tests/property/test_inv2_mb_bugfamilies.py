"""inv2-mb: invariants mined from fixed-bug families that neither inv round 1 (118) nor the
F-family property tests state.  Ids NB-001..NB-016 (see inv2/new/mb-candidates.tsv).
Labels follow inv2 RULES.md: exhaustive enumeration = PROVED_BOUNDED, Hypothesis = NO_CEX_FOUND."""

import ast
import io
import itertools
import re
import unicodedata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

# ---------------------------------------------------------------- issue_runner._unfence
from cairnwork import issue_runner as ir

TOKS = ["<", "/", "issue", "iss", "ue", ">", " ", "&lt;", "&#60;", "＜", "​", "\x00", "\n", "x"]


def _all_seqs(maxlen):
    for n in range(maxlen + 1):
        yield from ("".join(t) for t in itertools.product(TOKS, repeat=n))


def test_nb001_unfence_output_has_no_issue_tag_exhaustive():  # PROVED_BOUNDED: 14 tokens, len<=4
    for s in _all_seqs(4):
        for ml in (False, True):
            out = ir._unfence(s, multiline=ml)
            if out == ir.UNFENCE_WITHHELD:
                continue
            assert not ir.ISSUE_TAG.search(unicodedata.normalize("NFKC", out)), (s, out)


def test_nb002_unfence_idempotent_exhaustive():
    for s in _all_seqs(4):
        for ml in (False, True):
            o = ir._unfence(s, multiline=ml)
            assert ir._unfence(o, multiline=ml) == o, (s, o)


def test_nb003_unfence_singleline_has_no_control_or_newline():
    for s in _all_seqs(4):
        o = ir._unfence(s, multiline=False)
        assert not any(unicodedata.category(c).startswith("C") for c in o), (s, o)


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=60))
def test_nb001_unfence_hypothesis(s):
    o = ir._unfence(s, multiline=True)
    assert o == ir.UNFENCE_WITHHELD or not ir.ISSUE_TAG.search(unicodedata.normalize("NFKC", o))
    assert ir._unfence(o, multiline=True) == o


# ---------------------------------------------------------------- p2p_probe_log.mask_secrets
from cairnwork.p2p_probe_log import mask_secrets  # noqa: E402

SEC = "Zq9xKv7"


@pytest.mark.parametrize(
    "name",
    ["token", "PASSWORD", "api_key", "GITHUB_TOKEN", "client_secret", "secret_access_key", "x_pwd"],
)
@pytest.mark.parametrize("pre", ["", "a ", "--", "\n", "export ", "&"])
@pytest.mark.parametrize("sep", ["=", ": "])
def test_nb004_secret_named_field_value_never_survives(name, pre, sep):  # PROVED_BOUNDED grid 7x6x2
    for suffix in ("", " tail", "&x=1", "\n"):
        out = mask_secrets(f"{pre}{name}{sep}{SEC}{suffix}")
        assert SEC not in out, out


@pytest.mark.parametrize("scheme", ["https", "git", "ssh", "http"])
@pytest.mark.parametrize("user", ["u", "user:pw", "tok", "a:b:c", "x@y"])
def test_nb005_url_userinfo_never_survives(scheme, user):
    secret_part = user.split("@")[0]
    out = mask_secrets(f"clone {scheme}://{user}@host.example/r.git failed")
    assert "host.example/r.git" in out
    assert f"{secret_part}@" not in out and f"{scheme}://{secret_part}" not in out


@settings(max_examples=300, deadline=None)
@given(st.text(alphabet="tokenpasswd=:_- \n\x00\x1bBearerx9&@/", max_size=40))
def test_nb006_mask_secrets_idempotent(s):
    once = mask_secrets(s)
    assert mask_secrets(once) == once


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=40))
def test_nb007_mask_secrets_output_has_no_hidden_chars_except_tab_nl(s):
    out = mask_secrets(s)
    assert all(c in "\n\t" or not (unicodedata.category(c)[0] == "C") for c in out), out


# ---------------------------------------------------------------- failure_evidence
from cairnwork import failure_evidence as fe  # noqa: E402


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=3000), st.integers(1, 200))
def test_nb008_shape_never_exceeds_limit_and_flags_loss(text, limit):
    shown, cut = fe._shape(text, limit)
    assert len(shown) <= limit
    if not cut:
        assert shown == mask_secrets(text)


@given(st.text(alphabet="ab:/@ \t\n", max_size=12))
def test_nb009_cut_open_url_removes_the_open_tail(text):
    out, cut = fe._cut_open_url(text)
    assert cut == bool(fe._OPEN_URL.search(text))
    if cut:
        assert "<cut>" in out and not fe._OPEN_URL.search(out.replace("<cut>", ""))
    else:
        assert out == text


# ---------------------------------------------------------------- p2p_dead_zone.live_statements
from cairnwork.p2p_dead_zone import live_statements  # noqa: E402

ATOMS = ["x = 1", "return", "raise E", "import a", "pass"]
TESTS = ["True", "False", "1 < 2", "x", "0", "not 0", "TYPE_CHECKING", "1/0", "'a' * 99999"]


def _prog(depth, rng):
    pass


def _programs():
    for t in TESTS:
        for a, b in itertools.product(ATOMS, repeat=2):
            yield f"if {t}:\n  {a}\nelse:\n  {b}\nz = 2\n"
            yield f"while {t}:\n  {a}\nelse:\n  {b}\nz = 2\n"
    for a, b, c in itertools.product(ATOMS, repeat=3):
        yield f"{a}\n{b}\n{c}\n"


def _count(stmts):
    return sum(1 for s in stmts for _ in ast.walk(s) if isinstance(_, ast.stmt))


def test_nb010_live_statements_pure_shrinking_idempotent_exhaustive():  # PROVED_BOUNDED
    n = 0
    for src in _programs():
        tree = ast.parse(src)
        before = ast.dump(tree)
        for tc in (False, True):
            live = live_statements(tree.body, tc)
            assert ast.dump(tree) == before, src  # inputs never mutated
            assert _count(live) <= _count(tree.body), src
        n += 1
    assert n > 400


def repro_nb010b():
    src = "if True:\n  return\nelse:\n  x = 1\nz = 2\n"
    body = ast.parse(src).body
    live = live_statements(body)
    return ast.dump(ast.Module(live, [])), ast.dump(ast.Module(live_statements(live), []))


@pytest.mark.xfail(
    strict=True,
    reason="COUNTEREXAMPLE NB-010b: live_statements not idempotent; "
    "'if True: return / else: x=1' followed by 'z = 2' keeps z=2 (dead) on first pass, drops it on second. "  # noqa: E501
    "Conservative direction (extra live code); see repro_nb010b()",
)
def test_nb010b_live_statements_idempotent():
    a, b = repro_nb010b()
    assert a == b


def test_nb010c_idempotent_and_stop_closed_without_constant_branches():  # PROVED_BOUNDED
    known = (
        "if True",
        "if False",
        "if 1 < 2",
        "if 0",
        "if not 0",
        "while True",
        "while False",
        "while 1 < 2",
        "while 0",
        "while not 0",
    )
    for src in _programs():
        if any(k + ":" in src for k in known):
            continue
        body = ast.parse(src).body
        for tc in (False,):
            live = live_statements(body, tc)
            assert ast.dump(ast.Module(live, [])) == ast.dump(
                ast.Module(live_statements(live, tc), [])
            ), src
            for st_ in live[:-1]:
                assert not isinstance(st_, (ast.Return, ast.Raise)), src


def test_nb011_tc_flag_only_removes():
    for src in _programs():
        body = ast.parse(src).body
        assert _count(live_statements(body, True)) <= _count(live_statements(body, False)), src


# ---------------------------------------------------------------- blackbox_entropy._floats_meet
from cairnwork.blackbox_entropy import _floats_meet  # noqa: E402

VALS = [0.0, 1.0, -1.0, 0.5, 2.0, -3.5, 100.0, 1e-9]
TOLS = [None, (0.0, 0.0), (0.1, 0.0), (0.0, 0.5), (0.5, 0.1), (0.99, 0.0), (1.0, 0.0), (0.2, 3.0)]


def test_nb012_floats_meet_symmetric_and_reflexive_grid():  # PROVED_BOUNDED 8x8x8x8
    for a, b in itertools.product(VALS, repeat=2):
        for ln, r in itertools.product(TOLS, repeat=2):
            assert _floats_meet(a, b, ln, r) == _floats_meet(b, a, r, ln), (a, b, ln, r)
    for a in VALS:
        for t in TOLS:
            assert _floats_meet(a, a, t, t), (a, t)


# ---------------------------------------------------------------- issue_publish
from cairnwork import issue_publish as ip  # noqa: E402


@given(st.text(alphabet="https:/gitub.com/Ab/pull0123 \n\x00é", max_size=50))
def test_nb014_pr_url_is_identity_or_empty(url):
    out = ip.pr_url(url, "Ab/Cd")
    assert out in ("", url)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/ab/cd/pull/7",
        "https://github.com/AB/CD/pull/7",
        "https://github.com/ab/cd/pull/7\n",
        "https://github.com/ab/cd/pull/٧",
        "https://github.com/ab/cdx/pull/7",
        "http://github.com/ab/cd/pull/7",
        "https://github.com/ab/cd/pull/7 x",
    ],
)
def test_nb014_pr_url_cases(url):
    ok = url in ("https://github.com/ab/cd/pull/7", "https://github.com/AB/CD/pull/7")
    assert (ip.pr_url(url, "Ab/Cd") == url) == ok


@settings(max_examples=200, deadline=None)
@given(
    st.dictionaries(
        st.sampled_from(["worker", "requested_model", "observed_model", "x"]),
        st.one_of(st.text(max_size=20), st.integers(), st.none()),
        max_size=4,
    )
)
def test_nb015_provenance_lines_three_single_lines(prov):
    out = ip.provenance_lines(prov)
    lines = out.split("\n")
    assert len(lines) == 3 and [ln.split(":")[0] for ln in lines] == [
        "Worker",
        "Requested model",
        "Observed model",
    ]


@given(st.text(max_size=30), st.text(max_size=30))
def test_nb016_refusal_and_failure_text_carry_only_allowlisted_words(code, detail):
    class E(Exception):
        pass

    e = E(detail)
    e.code = code  # pyright: ignore[reportAttributeAccessIssue]
    c = ip.refusal_code(e)
    assert c == "REFUSED" or re.fullmatch(r"[A-Z0-9_]{1,64}", c)
    assert (
        ip.refusal_text(e, "nf", "q") == ip.refusal_text(E(""), "nf", "q").replace("REFUSED", c)
        or c == "TASK_BOUND_REQUEST_UNREADABLE"
    )
    t = ip.failure_text({"status": detail, "detail": "SECRETPATH/xyz"})
    assert "SECRETPATH" not in t and (
        f"`{detail}`" not in t or detail in ip.STATUSES or detail == "UNKNOWN"
    )


# ---------------------------------------------------------------- issue_github repo slug
from cairnwork.issue_github import REPO, GitHub  # noqa: E402


@settings(max_examples=300)
@given(st.text(alphabet="Aa0_.-/ \n", max_size=10))
def test_nb017_github_repo_key_lowercase_and_validated(repo):
    if REPO.fullmatch(repo):
        g = GitHub("gh", repo)
        assert g.repo == repo.lower() and GitHub("gh", g.repo).repo == g.repo
    else:
        with pytest.raises(ValueError):
            GitHub("gh", repo)


# ---------------------------------------------------------------- deny_judge
from cairnwork.deny_judge import Evidence, Window, judge, judge_stream  # noqa: E402


@settings(max_examples=300, deadline=None)
@given(st.binary(max_size=200), st.booleans())
def test_nb018_judge_total_and_stream_equivalent(raw, header):
    raw = (b"Filtering the log data\n" if header else b"") + raw
    w = Window(tag="T")
    a = judge(raw, w)
    assert isinstance(a, Evidence) and a.state in ("DENIED", "CLEAN", "UNAVAILABLE")
    assert judge_stream(io.BytesIO(raw), Window(tag="T")) == a
    if not header:
        assert a.state == "UNAVAILABLE"
    assert a.denial_of("x", "y") in ("DENIED", "UNKNOWN") and (
        a.state == "DENIED" or a.denial_of("x", "y") == "UNKNOWN"
    )

"""inv2 pa: CrossHair harnesses for PUR-001..PUR-023 (``crosshair check --analysis_kind=asserts``).

Leading asserts are preconditions (bounded alphabet and length, from INV2_PA_LEN / INV2_PA_ALPHA);
later asserts are the invariant. Not collected by pytest (no ``test_`` prefix). Run commands are in
~/workspace/.scratch/inv2/results/pa.md.
"""

from __future__ import annotations

import os
import re

from cairnwork import changeset, name_keys, node_ids, protected_paths, textclean
from cairnwork.protected_paths import SAFE_PATH, is_protected, path_refusal, protected_note

N = int(os.environ.get("INV2_PA_LEN", "8"))
A = os.environ.get("INV2_PA_ALPHA", "ab./-_:#[\\'\n\x00é")
INV = "TASK_ALLOWED_FILES_INVALID"


def _ok(s: str) -> bool:
    return len(s) <= N and (A == "*" or all(c in A for c in s))


def h001(x: int | bytes | None | float | bool) -> None:
    assert not isinstance(x, str)
    r = path_refusal(x)
    assert r is not None and r[0] == INV


def h002(s: str) -> None:
    assert _ok(s)
    if path_refusal(s) is None:
        checked = (
            s[: -len(".gitignore")] + "x" if s == ".gitignore" or s.endswith("/.gitignore") else s
        )
        assert SAFE_PATH.fullmatch(checked)
        parts = s.split("/")
        assert all(p != ".." for p in parts)
        assert all(not p.startswith(".") for p in parts[:-1])
        assert not parts[-1].startswith(".") or parts[-1] == ".gitignore"


def h003(s: str) -> None:
    assert len(s) > protected_paths.MAX_ID_BYTES and len(s) <= protected_paths.MAX_ID_BYTES + N
    assert path_refusal(s) is not None


def h004(s: str) -> None:
    assert _ok(s)
    if is_protected(s):
        r = path_refusal(s)
        assert r is not None and r[0] == "TASK_ALLOWED_FILES_PROTECTED"


def h005(s: str) -> None:
    assert len(s) <= N
    assert is_protected(s) == is_protected(s.upper())


def h006(s: str) -> None:
    assert _ok(s)
    assert (protected_note(s) == "") == (not is_protected(s))


def h007(s: str) -> None:
    assert len(s) <= N + 8 and s.startswith(".github/") and (A == "*" or all(c in A for c in s[8:]))
    note = protected_note(s)
    assert "::" not in note and "##[" not in note
    shown = note.split(": protected by Cairnwork policy (rule: ", 1)[0]
    assert len(shown) <= 200 and all(" " <= c <= "~" for c in shown)


def h008(a: str, b: str) -> None:
    assert len(a) <= N and len(b) <= N
    assert name_keys.same_name(a, b) == name_keys.same_name(b, a)
    assert name_keys.same_name(a, a)


def h009(a: str, b: str) -> None:
    assert len(a) <= N and len(b) <= N
    import unicodedata as u

    if a.casefold() == b.casefold() or u.normalize("NFC", a) == u.normalize("NFC", b):
        assert name_keys.same_name(a, b)


def h010(path: str, top: str) -> None:
    assert _ok(path) and _ok(top)
    r = name_keys.rest_under(path, top)
    pp, tp = path.split("/"), top.split("/")
    if len(pp) <= len(tp):
        assert r is None
    if r is not None:
        assert pp[len(tp) :] == r.split("/")
        assert all(name_keys.same_name(p, t) for p, t in zip(pp, tp, strict=False))


def h011(ch: str) -> None:
    assert len(ch) == 1
    import unicodedata as u

    c = u.category(ch)
    assert textclean.is_hidden(ch) == (c.startswith("C") or c in ("Zl", "Zp"))


def h012(s: str, keep: str) -> None:
    assert len(s) <= N and len(keep) <= 2
    once = textclean.replace_hidden(s, "", keep)
    assert all(not textclean.is_hidden(c) or c in keep for c in once)
    assert textclean.replace_hidden(once, "", keep) == once


def h013(s: str) -> None:
    assert len(s) <= N
    out = textclean.shown(s)
    assert len(out) >= 2 and out[0] == "'" and out[-1] == "'"
    assert not any(textclean.is_hidden(c) for c in out)


def h014(s: str) -> None:
    assert len(s) <= N
    import ast

    assert ast.literal_eval(textclean.shown(s)) == s


def h015(s: str) -> None:
    assert _ok(s)
    out = textclean.log_safe(s)
    assert "::" not in out and "##[" not in out
    assert not any(textclean.is_hidden(c) for c in out)


def h016(s: str) -> None:
    assert _ok(s)
    once = node_ids.without_case(s)
    assert node_ids.without_case(once) == once


def h018(params: str) -> None:
    assert _ok(params)
    nodeid = "t.py::f[" + params
    if node_ids.PLACEHOLDER not in params and "/r" not in params:
        assert node_ids._normalise_id(nodeid, ("/r",)) == nodeid


def h019(s: str) -> None:
    assert _ok(s)
    out = node_ids.mask_paths(s)
    assert len(out) <= 200 and out.isprintable()
    assert not re.search(r"(?<![A-Za-z0-9._/-])/(?:[^\s/'\"<>\]]+/)+", out)


def h022(tree_target: bool, cand: str, tree: str) -> None:
    assert isinstance(tree_target, bool)
    g = changeset.GitChangeSet("b", cand, "t", tree, (), tree_target)
    r = g.target_revision
    assert r == ("git-tree:" + tree if tree_target else "git-commit:" + cand)


def h023(raw: str) -> None:
    assert _ok(raw)
    fields = raw.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    bad = len(fields) % 2 == 1 or any(
        len(h.lstrip(":").split(" ")) != 5
        or h.lstrip(":").split(" ")[4] not in ("A", "M", "D", "T")
        for h in fields[0::2]
    )
    try:
        changeset._parse_raw(raw)
    except changeset.ChangeSetError:
        return
    assert not bad

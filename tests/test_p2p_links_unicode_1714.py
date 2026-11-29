"""#1714: a tracked link at, above or under a test root is found whatever the Unicode form of its
name (one name on APFS), and names that only look alike stay apart."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cairnwork import p2p_links

NFC, NFD = "tésts", "tésts"


@pytest.mark.parametrize("path", [NFD, f"{NFD}/link", f"{NFD}/a/b", "TÉSTS/x", "a/b"], ids=str)
def test_a_link_in_another_unicode_form_reaches_the_root(path: str) -> None:
    root = f"{NFC}" if "/" not in path or path.startswith(NFD) else "a/b/c"
    roots = (root,) if path != "TÉSTS/x" else (NFC,)
    if path == "a/b":
        roots = ("a/b/c",)  # above the root
    assert p2p_links._reaches_root(path, roots) is True


@pytest.mark.parametrize(
    ("path", "root"),
    [("café/x", "cafe"), ("Ａ", "A"), ("①/x", "1"), ("a/b", "a/c")],
)
def test_other_names_stay_apart(path: str, root: str) -> None:
    assert p2p_links._reaches_root(path, (root,)) is False


def test_base_tree_lists_a_link_spelled_in_another_unicode_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listing = f"120000 blob {'a' * 40}\t{NFD}/link\0".encode()
    monkeypatch.setattr(p2p_links, "run_git_bytes", lambda *args: listing)
    task = SimpleNamespace(repo=".", base_commit="HEAD", test_roots=(NFC,))
    _names, links = p2p_links.base_tree(task)
    assert links == [f"{NFD}/link"]

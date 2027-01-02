"""A collector that ends while reap() looks takes no other process off the count with it."""

import time

import pytest
from test_reap_group_1849 import MAIN, OUT, _acct

import cairnwork.verifier_group as vg


@pytest.mark.parametrize("later", [[101, 101, None], [OUT, OUT, None]])
def test_a_process_seen_only_after_the_collector_ended_is_counted(monkeypatch, later):
    """101: the collector's own child, now in a group of its own. OUT: one not seen before."""

    def swap(world):  # right after the first look
        world.rows = [later]

    _, acct = _acct(monkeypatch, [(MAIN, MAIN, None), (101, MAIN, None)], hook=swap)
    assert acct.reap(1, group=MAIN) == 1


def test_a_child_that_left_the_group_and_ended_before_the_count_is_counted(monkeypatch):
    world, acct = _acct(monkeypatch, [(MAIN, MAIN, None), (101, MAIN, None)])
    real = world.run

    def looks(cmd, **kwargs):  # the first look, the end of the wait, then the count
        if world.group_calls:
            world.rows = [[101, 101, None]] if world.group_calls == 1 else []
        return real(cmd, **kwargs)

    monkeypatch.setattr(vg.subprocess, "run", looks)
    assert acct.reap(1, group=MAIN) == 1


def test_a_collector_that_ends_and_leaves_nothing_is_clean(monkeypatch):
    def end(world):
        world.rows = []

    _, acct = _acct(monkeypatch, [(MAIN, MAIN, None), (101, MAIN, None)], hook=end)
    assert acct.reap(1, group=MAIN) == 0


@pytest.mark.parametrize("main", [0, 1])
def test_only_what_the_caller_names_comes_off_the_count(monkeypatch, main):
    _, acct = _acct(monkeypatch, [(MAIN, MAIN, None)])  # the collector is still listed
    assert vg.count_escaped(acct, MAIN, main, time.monotonic() + 30) == (1, main)

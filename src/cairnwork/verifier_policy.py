"""The sandbox policy for one verifier run (#2051: no __pycache__ writes in the checkout tree)."""

from __future__ import annotations

from cairnwork import pytest_config


def run_policy(backend, python, ini, private, checkout, run_dir, account):
    return backend.policy(
        read_roots=(*pytest_config.interpreter_roots(python), ini, private / "guard"),
        write_roots=(checkout.parent, run_dir),
        mask_home_credentials=account is None,  # account uid can't enter the owner's home
        no_cache_under=(checkout,),
    )

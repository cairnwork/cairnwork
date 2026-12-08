"""Optional reasoning effort for the experimental local worker."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from local_worker_fakes import cli_harness, lines, make_loop, reply

from experimental.local_worker.agent_protocol import tool_schemas
from experimental.local_worker import agy_shim
from experimental.local_worker.cli import parser


def test_payload_is_unchanged_without_reasoning_effort(tmp_path):
    loop, _, _, _ = make_loop(tmp_path, [reply("finish", status="DONE")])

    assert loop._payload([]) == {
        "model": "served-model",
        "messages": [],
        "tools": tool_schemas(True),
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "temperature": 0.0,
        "max_tokens": loop.limits.max_completion_tokens,
        "seed": 7,
    }


def test_payload_includes_reasoning_effort_when_set(tmp_path):
    loop, _, _, _ = make_loop(tmp_path, [reply("finish", status="DONE")])
    loop.settings = replace(loop.settings, reasoning_effort="high")

    assert loop._payload([])["reasoning_effort"] == "high"


def test_payload_and_manifest_include_sampling_knobs(tmp_path, monkeypatch):
    loop, _, _, _ = make_loop(tmp_path, [reply("finish", status="DONE")])
    loop.settings = replace(loop.settings, top_p=0.95, top_k=20, enable_thinking=True)
    payload = loop._payload([])
    assert (payload["top_p"], payload["top_k"]) == (0.95, 20)
    assert payload["chat_template_kwargs"] == {"enable_thinking": True}

    cli_root = tmp_path / "cli"
    cli_root.mkdir()
    # Keep the task fixture at the path passed to the CLI, alongside its run output.
    (cli_root / "task.json").write_text(
        json.dumps(
            {
                "task_id": "TASK_01",
                "repo": "repo_x",
                "prompt": "SECRET-PROMPT-7f3 fix it",
                "public_tests": ["tests/test_app.py"],
            }
        )
    )
    run, out = cli_harness(cli_root, monkeypatch)
    assert (
        run(
            [reply("finish", status="DONE")],
            "run",
            "--top-p",
            "0.95",
            "--top-k",
            "20",
            "--enable-thinking",
        )
        == 0
    )
    manifest = json.loads((out / "manifest.json").read_text())
    assert (manifest["top_p"], manifest["top_k"], manifest["enable_thinking"]) == (
        0.95, 20, True
    )


def test_resume_rejects_changed_sampling_identity(tmp_path, monkeypatch, capsys):
    run, out = cli_harness(tmp_path, monkeypatch)
    assert run([reply("finish", status="DONE")], "run", "--top-p", "0.95") == 0
    transcript = next((out / "private").glob("*/transcript.json"))
    assert (
        run(
            [], "resume", "--parent-transcript", str(transcript), "--cut-turn", "0",
            "--top-p", "0.9"
        )
        == 2
    )
    error = capsys.readouterr().err
    assert "these fields differ" in error
    assert "top_p" in error


def test_shim_optional_args_preserve_defaults_and_validate(monkeypatch, tmp_path):
    for name in (
        "ENDPOINT",
        "REASONING_EFFORT",
        "TEMPERATURE",
        "SEED",
        "TOP_P",
        "TOP_K",
        "ENABLE_THINKING",
    ):
        monkeypatch.delenv(f"CAIRNWORK_LW_{name}", raising=False)
    base = agy_shim._cli_args(tmp_path / "task", tmp_path, "m", 600, [])
    assert "--endpoint" not in base and "--top-p" not in base
    for key, value in {
        "CAIRNWORK_LW_ENDPOINT": "http://127.0.0.1:18896/v1",
        "CAIRNWORK_LW_REASONING_EFFORT": "high",
        "CAIRNWORK_LW_TEMPERATURE": "1",
        "CAIRNWORK_LW_SEED": "7",
        "CAIRNWORK_LW_TOP_P": "0.95",
        "CAIRNWORK_LW_TOP_K": "20",
        "CAIRNWORK_LW_ENABLE_THINKING": "true",
    }.items():
        monkeypatch.setenv(key, value)
    configured = agy_shim._cli_args(tmp_path / "task", tmp_path, "m", 600, [])
    assert configured[configured.index("--endpoint") + 1] == "http://127.0.0.1:18896/v1"
    assert configured[configured.index("--reasoning-effort") + 1] == "high"
    assert configured[configured.index("--temperature") + 1] == "1"
    assert configured[configured.index("--top-p") + 1] == "0.95"
    assert configured[configured.index("--top-k") + 1] == "20"
    assert "--enable-thinking" in configured
    monkeypatch.setenv("CAIRNWORK_LW_TOP_K", "bad")
    with pytest.raises(ValueError):
        agy_shim._cli_args(tmp_path / "task", tmp_path, "m", 600, [])


def test_reasoning_effort_is_recorded_in_episode(tmp_path, monkeypatch):
    run, out = cli_harness(tmp_path, monkeypatch)

    assert run([reply("finish", status="DONE")], "run", "--reasoning-effort", "high") == 0
    assert lines(out)[0]["seed"] is None
    assert json.loads((out / "manifest.json").read_text())["reasoning_effort"] == "high"


def test_argparse_rejects_other_reasoning_effort_values(capsys):
    with pytest.raises(SystemExit) as exc:
        parser().parse_args(["run", "--reasoning-effort", "extreme"])

    assert exc.value.code == 2
    assert "invalid choice" in capsys.readouterr().err

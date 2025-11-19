import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codex_cli.main import detect_target_triple


def create_stub_vendor(root: Path, *, sleep: bool = False) -> tuple[Path, Path]:
    target = detect_target_triple(sys.platform, os.uname().machine)
    arch_root = root / target
    binary_dir = arch_root / "codex"
    binary_dir.mkdir(parents=True, exist_ok=True)
    binary_name = "codex.exe" if os.name == "nt" else "codex"
    binary_path = binary_dir / binary_name

    if sleep:
        script = (
            "#!/usr/bin/env python3\n"
            "import time\n"
            "time.sleep(30)\n"
        )
    else:
        script = (
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "payload = {\n"
            "    'argv': sys.argv[1:],\n"
            "    'manager_flags': {k: v for k, v in os.environ.items() if k.startswith('CODEX_MANAGED_BY_')},\n"
            "    'path': os.environ.get('PATH', ''),\n"
            "}\n"
            "print(json.dumps(payload))\n"
        )
    binary_path.write_text(script)
    binary_path.chmod(0o755)

    path_dir = arch_root / "path"
    path_dir.mkdir(parents=True, exist_ok=True)
    helper = path_dir / "helper"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o755)

    return binary_path, path_dir


def test_detect_target_triple_matrix():
    assert detect_target_triple("linux", "x86_64") == "x86_64-unknown-linux-musl"
    assert detect_target_triple("linux", "aarch64") == "aarch64-unknown-linux-musl"
    assert detect_target_triple("darwin", "arm64") == "aarch64-apple-darwin"
    assert detect_target_triple("win32", "x86_64") == "x86_64-pc-windows-msvc"


def test_cli_invokes_stub(tmp_path):
    vendor_dir = tmp_path / "vendor"
    create_stub_vendor(vendor_dir)
    env = os.environ.copy()
    for key in (
        "PIPX_HOME",
        "PIPX_BIN_DIR",
        "npm_config_user_agent",
        "npm_execpath",
        "BUN_INSTALL",
        "BUN_INSTALL_GLOBAL_DIR",
        "BUN_INSTALL_BIN_DIR",
        "VIRTUAL_ENV",
    ):
        env.pop(key, None)

    env["CODEX_VENDOR_ROOT"] = str(vendor_dir)

    result = subprocess.run(
        [sys.executable, "-m", "codex_cli", "--ping"],
        capture_output=True,
        text=True,
        env=env,
        cwd=Path(__file__).resolve().parent.parent,
        check=True,
    )

    payload = json.loads(result.stdout.strip())
    path_entry = vendor_dir / detect_target_triple(sys.platform, os.uname().machine) / "path"

    assert payload["argv"] == ["--ping"]
    assert payload["manager_flags"]
    assert payload["manager_flags"] == {
        "CODEX_MANAGED_BY_NPM": "1",
        "CODEX_MANAGED_BY_PIP": "1",
    }
    assert str(path_entry) in payload["path"].split(os.pathsep)


def test_bun_and_pipx_detection(tmp_path):
    vendor_dir = tmp_path / "vendor"
    create_stub_vendor(vendor_dir)
    env = os.environ.copy()
    for key in (
        "npm_config_user_agent",
        "npm_execpath",
        "BUN_INSTALL",
        "BUN_INSTALL_GLOBAL_DIR",
        "BUN_INSTALL_BIN_DIR",
        "VIRTUAL_ENV",
    ):
        env.pop(key, None)

    env.update(
        {
            "CODEX_VENDOR_ROOT": str(vendor_dir),
            "BUN_INSTALL": "1",
            "PIPX_HOME": str(vendor_dir / "pipx"),
        }
    )

    result = subprocess.run(
        [sys.executable, "-m", "codex_cli", "--ping"],
        capture_output=True,
        text=True,
        env=env,
        cwd=Path(__file__).resolve().parent.parent,
        check=True,
    )

    payload = json.loads(result.stdout.strip())
    assert payload["manager_flags"] == {
        "CODEX_MANAGED_BY_BUN": "1",
        "CODEX_MANAGED_BY_PIPX": "1",
    }


def test_signal_forwarding(tmp_path):
    vendor_dir = tmp_path / "vendor"
    create_stub_vendor(vendor_dir, sleep=True)
    env = os.environ.copy()
    env["CODEX_VENDOR_ROOT"] = str(vendor_dir)

    process = subprocess.Popen(
        [sys.executable, "-m", "codex_cli"],
        env=env,
        cwd=Path(__file__).resolve().parent.parent,
    )
    time.sleep(1)
    process.send_signal(signal.SIGTERM)
    return_code = process.wait(timeout=5)

    assert return_code == -signal.SIGTERM

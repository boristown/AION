from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List


class UnsupportedPlatformError(RuntimeError):
    """Raised when the current platform/architecture pair is not supported."""


def _normalize_arch(machine: str) -> str:
    normalized = machine.lower()
    if normalized in {"x86_64", "amd64"}:
        return "x64"
    if normalized in {"aarch64", "arm64"}:
        return "arm64"
    if normalized.startswith("armv8"):
        return "arm64"
    if normalized.startswith("armv7"):
        return "arm"
    return normalized


def detect_target_triple(platform_name: str, machine: str) -> str:
    """Map the host platform and architecture to the expected target triple."""

    arch = _normalize_arch(machine)
    platform_key = platform_name

    if platform_name.startswith("linux") and os.environ.get("ANDROID_ROOT"):
        platform_key = "android"

    if platform_key in {"linux", "linux2", "android"}:
        if arch == "x64":
            return "x86_64-unknown-linux-musl"
        if arch == "arm64":
            return "aarch64-unknown-linux-musl"
    elif platform_key == "darwin":
        if arch == "x64":
            return "x86_64-apple-darwin"
        if arch == "arm64":
            return "aarch64-apple-darwin"
    elif platform_key in {"win32", "cygwin"}:
        if arch == "x64":
            return "x86_64-pc-windows-msvc"
        if arch == "arm64":
            return "aarch64-pc-windows-msvc"

    raise UnsupportedPlatformError(
        f"Unsupported platform: {platform_name} ({machine})"
    )


def vendor_root() -> Path:
    env_root = os.environ.get("CODEX_VENDOR_ROOT")
    if env_root:
        return Path(env_root)
    return Path(__file__).resolve().parent.parent.parent / "vendor"


def build_path_env(additional_dirs: Iterable[Path], *, base_path: str | None = None) -> str:
    path_separator = os.pathsep
    existing_path = base_path if base_path is not None else os.environ.get("PATH", "")
    existing_entries = [p for p in existing_path.split(path_separator) if p]
    new_entries = [str(path) for path in additional_dirs if path.exists()]

    combined: List[str] = []
    for path in new_entries + existing_entries:
        if path not in combined:
            combined.append(path)

    return path_separator.join(combined)


def detect_package_manager_flags(env: Dict[str, str]) -> List[str]:
    flags = set()

    if env.get("PIPX_BIN_DIR") or env.get("PIPX_HOME"):
        flags.add("CODEX_MANAGED_BY_PIPX")
    elif env.get("VIRTUAL_ENV"):
        flags.add("CODEX_MANAGED_BY_VIRTUALENV")
    else:
        flags.add("CODEX_MANAGED_BY_PIP")

    user_agent = env.get("npm_config_user_agent", "")
    exec_path = env.get("npm_execpath", "")
    bun_env = any(
        env.get(var)
        for var in ("BUN_INSTALL", "BUN_INSTALL_GLOBAL_DIR", "BUN_INSTALL_BIN_DIR")
    )

    if "bun/" in user_agent or "bun" in exec_path or bun_env:
        flags.add("CODEX_MANAGED_BY_BUN")
    else:
        flags.add("CODEX_MANAGED_BY_NPM")

    return sorted(flags)


def _prepare_binary(target: str) -> Path:
    root = vendor_root()
    arch_root = root / target
    binary_name = "codex.exe" if os.name == "nt" else "codex"
    binary_path = arch_root / "codex" / binary_name
    if not binary_path.exists():
        raise FileNotFoundError(
            f"Codex binary not found for {target}. Expected at: {binary_path}"
        )
    return binary_path


def _register_signal_forwarders(child: subprocess.Popen[List[str]]) -> None:
    def forward(sig: int, _: object) -> None:
        if child.poll() is None:
            try:
                child.send_signal(sig)
            except Exception:
                pass

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if hasattr(signal, sig.name):
            signal.signal(sig, forward)


def _mirror_exit(child: subprocess.Popen[List[str]]) -> None:
    return_code = child.wait()
    if return_code is None:
        sys.exit(1)

    if return_code < 0:
        signal_num = -return_code
        try:
            signal.signal(signal_num, signal.SIG_DFL)
        except Exception:
            pass
        os.kill(os.getpid(), signal_num)
    else:
        sys.exit(return_code)


def main(argv: List[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        target_triple = detect_target_triple(sys.platform, os.uname().machine)
    except UnsupportedPlatformError as exc:  # pragma: no cover - direct exit
        print(exc, file=sys.stderr)
        sys.exit(1)

    try:
        binary_path = _prepare_binary(target_triple)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)

    arch_root = binary_path.parent.parent
    path_dir = arch_root / "path"
    env = os.environ.copy()
    for flag in detect_package_manager_flags(env):
        env[flag] = "1"
    env["PATH"] = build_path_env([path_dir], base_path=env.get("PATH"))

    try:
        child = subprocess.Popen(
            [str(binary_path), *args],
            env=env,
        )
    except OSError as exc:  # pragma: no cover - relies on system failures
        print(exc, file=sys.stderr)
        sys.exit(1)

    _register_signal_forwarders(child)
    _mirror_exit(child)


if __name__ == "__main__":
    main()

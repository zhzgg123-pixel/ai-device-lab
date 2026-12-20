"""Resolve the host's real installed clients. Do not use PATH to silently change the GPT client."""

import functools
import os
from pathlib import Path
import shutil
import subprocess

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def child_env():
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "HOME",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "PROGRAMFILES",
            "COMMONPROGRAMFILES",
            "SYSTEMDRIVE",
            "SYSTEMROOT",
            "WINDIR",
            "PATH",
            "PATHEXT",
            "CODEX_HOME",
            "TMP",
            "TEMP",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "ALL_PROXY",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "LANG",
            "LC_ALL",
            "HOMEDRIVE",
            "HOMEPATH",
            "COMSPEC",
            "PROGRAMDATA",
        }
    }


def run_read(argv, timeout=12):
    return subprocess.run(
        argv,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env(),
        creationflags=FLAGS,
    )


@functools.lru_cache
def codex_path():
    explicit = os.getenv("LAB_CODEX_BIN")
    if explicit:
        if not Path(explicit).is_file():
            raise FileNotFoundError("LAB_CODEX_BIN 配置失效")
        return explicit
    app = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH")
    if app and Path(app).is_file():
        return app
    if os.name == "nt":
        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        proc = run_read(
            [
                str(ps),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-AppxPackage -Name 'OpenAI.Codex' | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation",
            ]
        )
        if proc.returncode == 0 and proc.stdout.strip():
            file = Path(proc.stdout.strip()) / "app/resources/codex.exe"
            if file.is_file():
                return str(file)
        raise FileNotFoundError("未检测到当前桌面运行时，请在平台设置中指定 LAB_CODEX_BIN")
    path = shutil.which("codex")
    if not path:
        raise FileNotFoundError("未找到 Codex")
    return path


def agy_path():
    path = os.getenv("LAB_AGY_BIN") or shutil.which("agy")
    if not path or not Path(path).is_file():
        raise FileNotFoundError("未找到 Antigravity CLI")
    return path


@functools.lru_cache
def version(path):
    p = run_read([path, "--version"])
    lines = (p.stdout or p.stderr).strip().splitlines()
    if not lines or p.returncode:
        raise OSError("不能读取客户端版本")
    return lines[0][:64]

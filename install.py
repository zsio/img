"""Install the optional standalone img command. Use npx skills for the Skill."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("需要 Python 3.11 或更高版本。")
root = Path(__file__).resolve().parent
home = Path.home()
env = home / ".local" / "share" / "img-cli" / "0.1.0"
windows = os.name == "nt"
bin_dir = env / ("Scripts" if windows else "bin")
cli = bin_dir / ("img.exe" if windows else "img")
entry = cli if windows else home / ".local" / "bin" / "img"
for target in (env, entry):
    if target.exists() or target.is_symlink():
        sys.exit(f"目标已存在，未覆盖 {target}")
if shutil.which("img"):
    sys.exit("PATH 中已有 img，请先核对现有命令。")
for parent in (env.parent, entry.parent):
    parent.mkdir(parents=True, exist_ok=True)
env.mkdir()
try:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "cli"
        src.mkdir()
        for name in ("img.py", "pyproject.toml"):
            shutil.copy2(root / "cli" / name, src)
        if shutil.which("uv"):
            subprocess.run(
                ["uv", "venv", "--python", sys.executable, str(env)], check=True
            )
            subprocess.run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    str(bin_dir / ("python.exe" if windows else "python")),
                    str(src),
                ],
                check=True,
            )
        else:
            subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
            subprocess.run(
                [
                    str(bin_dir / ("python.exe" if windows else "python")),
                    "-m",
                    "pip",
                    "install",
                    str(src),
                ],
                check=True,
            )
    subprocess.run([str(cli), "--help"], check=True, stdout=subprocess.DEVNULL)
    if not windows:
        entry.symlink_to(cli)
except BaseException:
    if entry.is_symlink() and entry.readlink() == cli:
        entry.unlink()
    shutil.rmtree(env)
    raise
print(f"CLI 已安装到 {entry}")
if not shutil.which("img"):
    print(f"请将 {entry.parent} 加入 PATH 并重新打开终端。")
print("团队用户请在自己的终端运行 img login --gateway https://你的网关域名")

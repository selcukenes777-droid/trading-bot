"""Start the trading bot + app on your own computer.

Double-click start.bat (Windows) or start.command (Mac), or run:  python3 start.py
Add --phone to also allow other devices on your network/Tailscale to open the app.

First run: creates a private Python environment, installs what the bot needs,
and creates config.yaml (paper trading) and .env (with a new app password).
Then it starts the bot and opens the app in your browser.
"""

import os
import secrets
import subprocess
import sys
import threading
import time
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PORT = 8080


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def step(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def main() -> None:
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/")
    os.chdir(ROOT)

    if not venv_python().exists():
        step("First run: setting up (takes a minute or two)")
        venv.EnvBuilder(with_pip=True).create(VENV)
    marker = VENV / ".installed"
    reqs = (ROOT / "requirements.txt").read_text()
    if not marker.exists() or marker.read_text() != reqs:
        step("Installing what the bot needs")
        subprocess.run([str(venv_python()), "-m", "pip", "install", "-q", "--upgrade", "pip"], check=True)
        subprocess.run([str(venv_python()), "-m", "pip", "install", "-q", "-r", "requirements.txt"], check=True)
        marker.write_text(reqs)

    cfg = ROOT / "config.yaml"
    if not cfg.exists():
        step("Creating config.yaml (paper trading = fake money)")
        text = (ROOT / "config.example.yaml").read_text()
        text = text.replace("  method: telegram ", "  method: app      ", 1)
        cfg.write_text(text)

    env = ROOT / ".env"
    if not env.exists():
        step("Creating .env with a new app password")
        text = (ROOT / ".env.example").read_text()
        token = secrets.token_urlsafe(24)
        text = text.replace("TRADEBOT_APP_TOKEN=\n", f"TRADEBOT_APP_TOKEN={token}\n")
        env.write_text(text)
        if os.name != "nt":
            env.chmod(0o600)

    if "--setup-only" in sys.argv:
        step("Setup done")
        return

    token = ""
    for line in env.read_text().splitlines():
        if line.startswith("TRADEBOT_APP_TOKEN="):
            token = line.split("=", 1)[1].strip()
    url = f"http://127.0.0.1:{PORT}"

    print("\n" + "=" * 60)
    print(" Trading bot starting (keep this window open).")
    print(f" App:      {url}")
    print(f" Password: {token}")
    print(" To stop:  close this window or press Ctrl+C")
    print("=" * 60 + "\n", flush=True)

    def open_browser():
        time.sleep(4)
        webbrowser.open(f"{url}/#token={token}")

    if not os.getenv("CODESPACES"):  # Codespaces opens the app itself
        threading.Thread(target=open_browser, daemon=True).start()
    else:
        print(" In Codespaces: the app opens in a new browser tab. If it doesn't, open the")
        print(" PORTS tab below and click the globe icon next to 8080. Paste the password above.\n", flush=True)
    try:
        host = "0.0.0.0" if "--phone" in sys.argv else "127.0.0.1"
        subprocess.run([str(venv_python()), "-m", "tradebot", "app", "--host", host, "--port", str(PORT)])
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

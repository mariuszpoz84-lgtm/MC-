"""Trwała powłoka (Subshell) dla Ctrl+O w stylu Midnight Commander.
Utrzymuje aktywną sesję PowerShell / CMD (zmienne środowiskowe, aktywne venv, CWD)
i synchronizuje bieżący katalog powłoki z aktywnym panelem po powrocie.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path


class PersistentSubshell:
    """Zarządza trwałą sesją powłoki oraz synchronizacją CWD z panelem."""

    def __init__(self):
        self.env: dict[str, str] = dict(os.environ)
        self.cwd_file = Path(tempfile.gettempdir()) / f"mcpp_cwd_{os.getpid()}.txt"

    def run_interactive(self, shell: str, cwd: Path) -> Path | None:
        """Uruchamia interaktywną powłokę (PowerShell lub CMD).
        Po wpisaniu 'exit' zwraca ostatni katalog roboczy powłoki, aby panel go przejął.
        """
        self.cwd_file.unlink(missing_ok=True)
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        cwd_out = str(self.cwd_file)
        if shell == "ps":
            ps_exe = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            init_script = (
                f"function global:prompt {{ "
                f"[System.IO.File]::WriteAllText('{cwd_out}', (Get-Location).ProviderPath); "
                f"'MC-PS ' + (Get-Location).ProviderPath + '> ' }}; "
                f"Write-Host 'Trwała powłoka PowerShell (wpisz exit aby wrócić do paneli i zsynchronizować katalog)' -ForegroundColor Cyan"
            )
            cmd = [str(ps_exe), "-NoLogo", "-NoExit", "-Command", init_script]
        else:
            cmd_exe = system / "cmd.exe"
            # W CMD używamy prostego wrappera zapisującego %CD% przed wyjściem
            cmd = [str(cmd_exe), "/K",
                   f'echo Trwala powloka CMD (wpisz exit aby wrocic do paneli) & doskey exit=cd^>"{cwd_out}" $T exit']
        try:
            subprocess.run(cmd, cwd=str(cwd), env=self.env)
        except OSError:
            return None
        try:
            if self.cwd_file.is_file():
                text = self.cwd_file.read_text("utf-8", "replace").strip()
                self.cwd_file.unlink(missing_ok=True)
                if text and Path(text).is_dir():
                    return Path(text)
        except OSError:
            pass
        return None

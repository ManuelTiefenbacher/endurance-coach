"""One-time local Garmin login (supports MFA) that stores the tokens as GitHub secrets.

    python scripts/garmin_login.py                 # sets secrets via the GitHub CLI (gh)
    python scripts/garmin_login.py --user anna     # for another dashboard user (secrets get the _ANNA suffix)
    python scripts/garmin_login.py --print         # prints them instead (to paste manually)

Sets repository secrets GARMIN_TOKENS and GARMIN_TOKEN_KEY (with --user: GARMIN_TOKENS_<USER>, ...). The workflow refreshes and
re-encrypts the tokens itself afterwards, so you only repeat this if the refresh token
expires or you change your Garmin password.
"""

from __future__ import annotations

import getpass
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from garminconnect import Garmin


def find_gh() -> str | None:
    found = shutil.which("gh")
    if found:
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    return next((str(p) for p in winget.glob("GitHub.cli_*/bin/gh.exe")), None)


def set_secret(gh: str, name: str, value: str) -> None:
    subprocess.run([gh, "secret", "set", name], input=value, text=True, check=True,
                   cwd=Path(__file__).resolve().parent.parent)
    print(f"  [ok] secret {name} set")


def main() -> int:
    print_only = "--print" in sys.argv
    user = sys.argv[sys.argv.index("--user") + 1].strip().lower() if "--user" in sys.argv else ""
    suffix = f"_{user.upper().replace('-', '_')}" if user else ""
    gh = None if print_only else find_gh()
    if not print_only and not gh:
        print("GitHub CLI not found - rerun with --print to copy the secrets manually.")
        return 1

    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password (hidden): ")
    client = Garmin(email, password, prompt_mfa=lambda: input("MFA code (if prompted): ").strip())
    client.login()
    print(f"\nLogged in to Garmin as: {client.get_full_name()}")

    tokens = client.client.dumps()
    token_key = secrets.token_urlsafe(32)

    if print_only:
        print(f"\nGARMIN_TOKENS{suffix} (keep private!):\n" + tokens)
        print(f"\nGARMIN_TOKEN_KEY{suffix}:\n" + token_key)
    else:
        print("Storing secrets in GitHub...")
        set_secret(gh, f"GARMIN_TOKENS{suffix}", tokens)
        set_secret(gh, f"GARMIN_TOKEN_KEY{suffix}", token_key)
        print("Done - nothing was written to disk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

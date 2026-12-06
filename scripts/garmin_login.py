"""One-time local Garmin login (supports MFA). Prints tokens to store as GitHub secrets.

    python scripts/garmin_login.py

Then add the printed values as repository secrets GARMIN_TOKENS and GARMIN_TOKEN_KEY.
The workflow refreshes and re-encrypts the tokens itself afterwards, so you only do this
again if the refresh token expires or you change your Garmin password.
"""

from __future__ import annotations

import getpass
import secrets
import sys

from garminconnect import Garmin


def main() -> int:
    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password: ")
    client = Garmin(email, password, prompt_mfa=lambda: input("MFA code (if prompted): ").strip())
    client.login()
    print(f"\nLogged in as: {client.get_full_name()}\n")
    tokens = client.client.dumps()

    print("=" * 70)
    print("Secret GARMIN_TOKENS (keep private!):\n")
    print(tokens)
    print("\nSecret GARMIN_TOKEN_KEY (random, generated now):\n")
    print(secrets.token_urlsafe(32))
    print("=" * 70)
    print("With the GitHub CLI you can set them directly, e.g.:")
    print('  gh secret set GARMIN_TOKENS  --body \'<tokens json>\'')
    print('  gh secret set GARMIN_TOKEN_KEY --body \'<key>\'')
    return 0


if __name__ == "__main__":
    sys.exit(main())

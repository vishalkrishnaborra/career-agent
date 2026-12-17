"""Prepare the hosted account verifier from a private terminal prompt."""

import argparse
import getpass
import hashlib
import hmac
import json
import re
import secrets
import subprocess
import sys
import tomllib
import warnings
from pathlib import Path

RECORD_NAME = "hosted-password.record"
PEPPER_PATH = "/home/friday/.config/friday/m12.2-cloud-secrets.json"
OWNER_CONFIG = Path(__file__).resolve().parents[1] / "cloud" / "wrangler.owner.toml"
WSL = ["wsl.exe", "--distribution", "Debian", "--exec"]


def save_record(record, filename):
    # WSL receives Python source on stdin. No shell parses a redirect or a positional argument.
    source = f"""from pathlib import Path
import os
destination = Path.home() / ".config" / "friday" / {filename!r}
os.umask(0o077)
destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(descriptor, "wb") as output:
    output.write({record!r})
"""
    subprocess.run([*WSL, "python3", "-"], input=source.encode(), check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retry", action="store_true", help="Publish the previously saved verifier.")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise SystemExit("Run this command in your own interactive PowerShell terminal.")
    config = OWNER_CONFIG
    if tomllib.loads(config.read_text(encoding="utf-8"))["vars"].get("CLOUD_SIGN_IN") != "password":
        raise SystemExit("The owner deployment configuration must select password sign-in.")
    if args.retry:
        record = subprocess.check_output([*WSL, "cat", "/home/friday/.config/friday/" + RECORD_NAME])
    else:
        record = prepare_record()
    if not re.fullmatch(rb"[A-Za-z0-9_.-]{1,64}:[a-f0-9]{32}:[a-f0-9]{64}", record):
        raise SystemExit("The saved verifier has an invalid format.")
    subprocess.run(["npx.cmd", "--yes", "wrangler@4.173.1", "secret", "put", "CLOUD_PASSWORD_RECORD",
                    "--config", config.name], cwd=config.parent, input=record, check=True)
    print("Hosted password setup is complete.")


def prepare_record():
    warnings.simplefilter("error", getpass.GetPassWarning)
    username = input("FRIDAY username: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username):
        raise SystemExit("Use up to 64 letters, digits, periods, hyphens or underscores.")
    password = getpass.getpass("FRIDAY password (at least 5 characters): ")
    if not 5 <= len(password) <= 256 or password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords must match and contain 5 to 256 characters.")
    raw = subprocess.check_output([*WSL, "cat", PEPPER_PATH])
    pepper = json.loads(raw)["CLOUD_SESSION_KEY"].encode()
    salt = secrets.token_bytes(16)
    keyed = hmac.digest(pepper, ("friday-password:" + password).encode(), "sha256")
    digest = hashlib.pbkdf2_hmac("sha256", keyed, salt, 100_000).hex()
    record = f"{username}:{salt.hex()}:{digest}"
    save_record(record.encode(), RECORD_NAME)
    print("Verifier saved in Debian. Your password was not stored.")
    return record.encode()


if __name__ == "__main__":
    main()

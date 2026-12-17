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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retry", action="store_true", help="Publish the previously saved verifier.")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise SystemExit("Run this command in your own interactive PowerShell terminal.")
    record_path = "/home/friday/.config/friday/hosted-password.record"
    if args.retry:
        record = subprocess.check_output(["wsl", "-d", "Debian", "--", "cat", record_path])
    else:
        record = prepare_record(record_path)
    config = Path(__file__).resolve().parents[1] / "cloud" / "wrangler.owner.toml"
    if tomllib.loads(config.read_text(encoding="utf-8"))["vars"].get("CLOUD_SIGN_IN") != "password":
        raise SystemExit("The owner deployment configuration must select password sign-in.")
    subprocess.run(["npx.cmd", "--yes", "wrangler@4.173.1", "secret", "put", "CLOUD_PASSWORD_RECORD",
                    "--config", str(config)], input=record, check=True)
    print("Hosted password setup is complete.")


def prepare_record(record_path):
    warnings.simplefilter("error", getpass.GetPassWarning)
    username = input("FRIDAY username: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username):
        raise SystemExit("Use up to 64 letters, digits, periods, hyphens or underscores.")
    password = getpass.getpass("FRIDAY password (at least 20 characters): ")
    if not 20 <= len(password) <= 256 or password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords must match and contain 20 to 256 characters.")
    original = "/home/friday/.config/friday/m12.2-cloud-secrets.json"
    raw = subprocess.check_output(["wsl", "-d", "Debian", "--", "cat", original])
    pepper = json.loads(raw)["CLOUD_SESSION_KEY"].encode()
    salt = secrets.token_bytes(16)
    keyed = hmac.digest(pepper, ("friday-password:" + password).encode(), "sha256")
    digest = hashlib.pbkdf2_hmac("sha256", keyed, salt, 100_000).hex()
    record = f"{username}:{salt.hex()}:{digest}"
    subprocess.run(["wsl", "-d", "Debian", "--", "sh", "-c",
                    'umask 077; set -C; cat > "$1"', "friday-password", record_path], input=record.encode(), check=True)
    print("Verifier saved in Debian. Your password was not stored.")
    return record.encode()


if __name__ == "__main__":
    main()

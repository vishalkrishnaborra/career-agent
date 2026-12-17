"""Write a secret-free Wrangler config for an owner-approved Free account."""

import argparse
import re
import tomllib
from pathlib import Path
from uuid import UUID


def owner_config(template: str, account_id: str, database_id: str, subdomain: str,
                 worker_name: str = "friday-cloud") -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", account_id):
        raise ValueError("Use the Cloudflare account ID shown by Wrangler.")
    database = UUID(database_id)
    if not database.int:
        raise ValueError("Use the provisioned D1 database ID.")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", subdomain):
        raise ValueError("Use only the account's workers.dev subdomain label.")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", worker_name):
        raise ValueError("Use only the reviewed Worker name.")

    defaults = tomllib.loads(template)
    binding, = defaults["d1_databases"]
    if (defaults["name"] != "friday-cloud" or defaults["workers_dev"] or defaults["preview_urls"]
            or defaults.keys() & {"account_id", "vars", "env", "routes", "route"}
            or binding["binding"] != "DB" or UUID(binding["database_id"]).int):
        raise ValueError("The checked-in Wrangler defaults differ from the expected deployment template.")
    config = (
        f'account_id = "{account_id}"\n'
        + template.replace("workers_dev = false", "workers_dev = true", 1)
        .replace('name = "friday-cloud"', f'name = "{worker_name}"', 1)
        .replace(binding["database_id"], str(database), 1).rstrip()
        + f'\n\n[vars]\nCLOUD_ORIGIN = "https://{worker_name}.{subdomain}.workers.dev"\n'
    )
    output = tomllib.loads(config)
    if (not output["workers_dev"] or output["preview_urls"]
            or output["d1_databases"][0]["database_id"] != str(database)):
        raise ValueError("Could not produce the expected owner Wrangler configuration.")
    return config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--database-id", required=True)
    parser.add_argument("--workers-subdomain", required=True)
    parser.add_argument("--worker-name", default="friday-cloud")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    template = root / "cloud/wrangler.toml"
    destination = root / "cloud/wrangler.owner.toml"
    try:
        contents = owner_config(template.read_text(encoding="utf-8"), args.account_id,
                                args.database_id, args.workers_subdomain, args.worker_name)
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(contents)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Created {destination}. Use it explicitly for hosted operations.")


if __name__ == "__main__":
    main()

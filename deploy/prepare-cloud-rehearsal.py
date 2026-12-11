"""Build and check a Worker bundle against a fresh, local-only D1 setup."""

import os
from pathlib import Path
import subprocess
from uuid import uuid4


def main():
    root = Path(__file__).resolve().parents[1]
    state = f".wrangler/rehearsal-{uuid4().hex}"
    suffix = ".cmd" if os.name == "nt" else ""
    env = {**os.environ, "NEXT_PUBLIC_FRIDAY_CLOUD": "1", "WRANGLER_SEND_METRICS": "false"}
    subprocess.run([f"npm{suffix}", "--prefix", "frontend", "run", "build"], cwd=root, env=env, check=True)
    wrangler = [f"npx{suffix}", "--yes", "wrangler@4.173.1"]
    config = ["--config", "cloud/wrangler.toml"]
    subprocess.run(
        [*wrangler, "d1", "migrations", "apply", "DB", "--local", *config, "--persist-to", state],
        cwd=root, env=env, check=True,
    )
    subprocess.run(
        [*wrangler, "deploy", "--dry-run", *config, "--outdir", f"{state}/bundle"],
        cwd=root, env=env, check=True,
    )
    print(f"Synthetic Wrangler state: {state}")


if __name__ == "__main__":
    main()

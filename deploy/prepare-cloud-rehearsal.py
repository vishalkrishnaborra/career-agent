"""Build and check a Worker bundle against a fresh, local-only D1 setup."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from secrets import token_urlsafe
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
    relative_db, = [file.relative_to(root / state) for file in (root / state / "v3/d1").glob("*/*.sqlite")
                    if file.name != "metadata.sqlite"]
    restore = f"{state}/restored"
    destination = root / restore / relative_db
    destination.parent.mkdir(parents=True)
    with closing(sqlite3.connect(root / state / relative_db)) as source, closing(sqlite3.connect(destination)) as backup:
        source.execute("""INSERT INTO jobs(board,source_id,title,location,first_seen,last_seen)
                          VALUES('synthetic','42','Synthetic listing','Remote',unixepoch()*1000,unixepoch()*1000)""")
        source.commit()
        source.backup(backup)
    expected = len(list((root / "cloud/migrations").glob("*.sql")))
    with closing(sqlite3.connect(destination)) as restored:
        if (restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or restored.execute("SELECT count(*) FROM d1_migrations").fetchone() != (expected,)
                or restored.execute("SELECT title FROM jobs").fetchall() != [("Synthetic listing",)]):
            raise RuntimeError("Restored rehearsal database failed integrity, migration, or fixture checks.")

    variables = root / state / "rehearsal.env"
    with os.fdopen(os.open(variables, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write("CLOUD_LOCAL=1\nCLOUD_ORIGIN=http://127.0.0.1:8789\n")
        for key in ("CLOUD_OWNER_TOKEN", "CLOUD_SESSION_KEY", "CLOUD_WORKER_TOKEN"):
            handle.write(f"{key}={token_urlsafe(32)}\n")
    print(f"Synthetic Wrangler state: {state}")
    print(f"Restored {expected} migrations and verified integrity. Synthetic variables: {variables}")


if __name__ == "__main__":
    main()

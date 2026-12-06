from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import CONFIG_DIR, load_public_branding


def create_app(config_dir: Path = CONFIG_DIR) -> FastAPI:
    public_branding: dict[str, str] = load_public_branding(config_dir)
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_methods=["GET"],
        allow_headers=[],
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/branding")
    def branding() -> dict[str, str]:
        return dict(public_branding)

    return app


app = create_app()

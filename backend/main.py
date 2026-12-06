import hmac
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.config import CONFIG_DIR, load_public_branding
from backend.profile import (
    ProfileAlreadyExistsError,
    ProfileCreate,
    ProfileDataError,
    ProfileNotFoundError,
    ProfilePatch,
    ProfileStorageError,
    ProfileStore,
    ProfileView,
    SensitiveProfileUpdate,
    VaultError,
)


def create_app(
    config_dir: Path = CONFIG_DIR,
    profile_store: ProfileStore | None = None,
    local_auth_token: str | None = None,
) -> FastAPI:
    public_branding: dict[str, str] = load_public_branding(config_dir)
    app = FastAPI()
    app.state.profile_store = profile_store or ProfileStore()
    configured_token = (
        local_auth_token
        if local_auth_token is not None
        else os.environ.get("FRIDAY_PROFILE_TOKEN")
    )
    app.state.profile_token = configured_token or None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    def authorize_sensitive_operation(
        authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        expected = app.state.profile_token
        if not expected or len(expected) < 32:
            raise HTTPException(
                status_code=503,
                detail="Local profile authorization is not configured.",
            )
        scheme, separator, supplied = (authorization or "").partition(" ")
        if (
            not separator
            or scheme.lower() != "bearer"
            or not hmac.compare_digest(supplied, expected)
        ):
            raise HTTPException(
                status_code=401,
                detail="Sensitive profile authorization is required.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        del request
        details = [
            {
                "loc": item.get("loc", ()),
                "msg": item.get("msg", "Invalid request."),
                "type": item.get("type", "value_error"),
            }
            for item in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.exception_handler(ProfileAlreadyExistsError)
    async def profile_exists_handler(
        request: Request, error: ProfileAlreadyExistsError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=409, content={"detail": "A profile already exists."}
        )

    @app.exception_handler(ProfileNotFoundError)
    async def profile_not_found_handler(
        request: Request, error: ProfileNotFoundError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=404, content={"detail": "Profile has not been created."}
        )

    @app.exception_handler(ProfileDataError)
    async def profile_data_error_handler(
        request: Request, error: ProfileDataError
    ) -> JSONResponse:
        del request
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @app.exception_handler(VaultError)
    async def vault_error_handler(
        request: Request, error: VaultError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=503,
            content={
                "detail": (
                    "Vault unavailable. Restore the original key or data backup; "
                    "a new key was not created."
                )
            },
        )

    @app.exception_handler(ProfileStorageError)
    async def profile_storage_error_handler(
        request: Request, error: ProfileStorageError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=500, content={"detail": "Profile storage is unavailable."}
        )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/branding")
    def branding() -> dict[str, str]:
        return dict(public_branding)

    @app.post("/api/profile", response_model=ProfileView, status_code=201)
    def create_profile(payload: ProfileCreate) -> ProfileView:
        return app.state.profile_store.create_profile(payload)

    @app.get("/api/profile", response_model=ProfileView)
    def get_profile() -> ProfileView:
        profile = app.state.profile_store.get_profile()
        if profile is None:
            raise ProfileNotFoundError()
        return profile

    @app.patch("/api/profile", response_model=ProfileView)
    def update_profile(payload: ProfilePatch) -> ProfileView:
        return app.state.profile_store.update_profile(payload)

    @app.put(
        "/api/profile/sensitive",
        response_model=ProfileView,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def update_sensitive_profile(payload: SensitiveProfileUpdate) -> ProfileView:
        return app.state.profile_store.update_sensitive(
            payload, authorized=True
        )

    @app.delete(
        "/api/profile",
        status_code=204,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def delete_profile(
        confirm: bool = False,
    ) -> Response:
        if not confirm:
            raise HTTPException(
                status_code=400,
                detail="Set confirm=true to permanently delete the profile.",
            )
        app.state.profile_store.delete_profile(authorized=True, confirmed=True)
        return Response(status_code=204)

    return app


app = create_app()

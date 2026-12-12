"""Serve client routes without disguising missing API endpoints or assets."""

from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles


class SPAStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        try:
            response = await super().get_response(path, scope)
            if response.status_code != 404:
                return response
        except HTTPException as error:
            if error.status_code != 404:
                raise

        # Starlette normalizes the lookup path using host separators.
        # Check the decoded URL separately for literal backslashes.
        parts = Path(path).parts
        client_route = (
            scope["method"] in {"GET", "HEAD"}
            and not any(part.startswith(".") for part in parts)
            and "\\" not in scope["path"]
            and (not parts or parts[0] not in {"api", "assets"})
            and not Path(path).suffix
        )
        if client_route:
            return await super().get_response("index.html", scope)
        raise HTTPException(status_code=404)

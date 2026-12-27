"""Delivers the finished interface."""

from pathlib import Path

from starlette.responses import FileResponse, PlainTextResponse, Response

WEB = Path(__file__).parent / "web"


def serve(path: str, folder: Path = WEB) -> Response:
    """The file, or the start page for every address of the interface."""
    if "\0" in path:
        return PlainTextResponse("Not found", 404)
    root = folder.resolve()
    wanted = (root / path).resolve()
    if path and wanted.is_relative_to(root) and wanted.is_file():
        # Files in assets/ carry a checksum in their name and never change.
        fixed = path.startswith("assets/")
        return FileResponse(wanted, headers={
            "Cache-Control": "public, max-age=31536000, immutable" if fixed else "no-cache"})
    if "." in path.rsplit("/", 1)[-1]:
        return PlainTextResponse("Not found", 404)
    start = root / "index.html"
    if not start.exists():
        return PlainTextResponse(
            "The interface is missing. Run `npm ci && npm run build` in the folder web.", 503)
    return FileResponse(start, headers={"Cache-Control": "no-cache"})

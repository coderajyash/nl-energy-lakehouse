import io
import json

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound

VOLUME = "/Volumes/workspace/bronze/landing"
_client = None


def client() -> WorkspaceClient:
    global _client
    if _client is None:
        _client = WorkspaceClient()
    return _client


def upload_json(relative_path: str, payload: dict) -> None:
    data = io.BytesIO(json.dumps(payload).encode("utf-8"))
    client().files.upload(f"{VOLUME}/{relative_path}", data, overwrite=True)
    print(f"uploaded {relative_path}")


def read_json(relative_path: str) -> dict | None:
    try:
        return json.loads(client().files.download(f"{VOLUME}/{relative_path}").contents.read())
    except NotFound:
        return None


def read_latest_json(folder: str) -> dict | None:
    entries = client().files.list_directory_contents(f"{VOLUME}/{folder}")
    paths = sorted(e.path for e in entries if e.path.endswith(".json"))
    if not paths:
        return None
    return json.loads(client().files.download(paths[-1]).contents.read())

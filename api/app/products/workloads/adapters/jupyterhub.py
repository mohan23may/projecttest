"""WorkspaceAdapter (A2.3): notebook servers through the JupyterHub REST API.

Calls used (JupyterHub 4.x and 5.x, `/hub/api`):
  POST   /users/{name}                       create the hub user (409 when it exists)
  POST   /users/{name}/servers/{server}      start a named server; body = user_options (profile, image)
  DELETE /users/{name}/servers/{server}      stop it
  GET    /users/{name}                       servers with ready, pending, url, last_activity
Named servers must be enabled (`c.JupyterHub.allow_named_servers = True`) and the spawner (KubeSpawner) reads
`profile` and `image` from user_options. The API token is read from the environment at call time and never stored.
"""
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Protocol

import httpx

from .... import config


@dataclass
class ServerStatus:
    state: str                     # starting | running | stopped
    url: str | None = None
    last_activity: float | None = None


class WorkspaceAdapter(Protocol):
    def start(self, user: str, server: str, user_options: dict) -> ServerStatus: ...
    def stop(self, user: str, server: str) -> None: ...
    def status(self, user: str, server: str) -> ServerStatus: ...


class MockJupyterHub:
    """Servers start after `start_seconds`. `touch` records activity, as the notebook's activity reports would."""

    def __init__(self, start_seconds: float = 0, clock: Callable[[], float] = time.time) -> None:
        self.start_seconds = start_seconds
        self.clock = clock
        self.servers: dict[tuple[str, str], dict] = {}
        self.calls: list[tuple] = []

    def start(self, user, server, user_options):
        self.calls.append(("start", user, server, user_options.get("profile"), user_options.get("image")))
        now = self.clock()
        self.servers[(user, server)] = {"started": now, "last_activity": now, "options": dict(user_options), "stopped": False}
        return self.status(user, server)

    def stop(self, user, server):
        self.calls.append(("stop", user, server))
        s = self.servers.get((user, server))
        if s:
            s["stopped"] = True

    def touch(self, user, server):
        self.servers[(user, server)]["last_activity"] = self.clock()

    def status(self, user, server):
        s = self.servers.get((user, server))
        if s is None or s["stopped"]:
            return ServerStatus("stopped")
        if self.clock() < s["started"] + self.start_seconds:
            return ServerStatus("starting")
        return ServerStatus("running", f"/user/{user}/{server}/", s["last_activity"])


def _ts(value: str | None) -> float | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()


class HubError(Exception):
    pass


class JupyterHubClient:
    def __init__(self, base_url: str, token: Callable[[], str] | None = None, client: httpx.Client | None = None) -> None:
        self.token = token or (lambda: os.getenv(config.JUPYTERHUB_TOKEN_ENV, ""))
        self.client = client or httpx.Client(base_url=base_url.rstrip("/") + "/hub/api", timeout=15)

    def _req(self, method, path, ok=(200, 201, 202, 204), **kw):
        r = self.client.request(method, path, headers={"Authorization": f"token {self.token()}"}, **kw)
        if r.status_code not in ok:
            raise HubError(f"JupyterHub {method} {path}: {r.status_code} {r.text[:200]}")
        return r

    def start(self, user, server, user_options):
        self._req("POST", f"/users/{user}", ok=(201, 409))           # 409: the user exists already
        self._req("POST", f"/users/{user}/servers/{server}", ok=(201, 202, 400), json=user_options)
        return self.status(user, server)

    def stop(self, user, server):
        self._req("DELETE", f"/users/{user}/servers/{server}", ok=(202, 204, 404))

    def status(self, user, server):
        r = self._req("GET", f"/users/{user}", ok=(200, 404))
        if r.status_code == 404:
            return ServerStatus("stopped")
        s = r.json().get("servers", {}).get(server)
        if not s:
            return ServerStatus("stopped")
        if s.get("ready"):
            return ServerStatus("running", s.get("url"), _ts(s.get("last_activity")))
        if s.get("pending") == "stop":
            return ServerStatus("stopped")
        return ServerStatus("starting", s.get("url"), _ts(s.get("last_activity")))


# Framework images offered in the console (A2.3). Profiles map to KubeSpawner profile_list slugs.
IMAGES = [
    {"key": "pytorch", "name": "PyTorch (CUDA 12)", "image": "quay.io/jupyter/pytorch-notebook:cuda12-python-3.11"},
    {"key": "tensorflow", "name": "TensorFlow (CUDA)", "image": "quay.io/jupyter/tensorflow-notebook:cuda-python-3.11"},
    {"key": "datascience", "name": "Data science (CPU)", "image": "quay.io/jupyter/datascience-notebook:python-3.11"},
    {"key": "ray", "name": "Ray", "image": "rayproject/ray-ml:2.40.0-py311-gpu"},
]
PROFILES = {"cpu": 0, "gpu-1": 1, "gpu-2": 2, "gpu-4": 4}


_instance = None


def get_hub() -> WorkspaceAdapter:
    global _instance
    if _instance is None:
        _instance = JupyterHubClient(config.JUPYTERHUB_URL) if config.WORKSPACE_ADAPTER == "jupyterhub" else MockJupyterHub()
    return _instance


def reset() -> None:
    global _instance
    _instance = None

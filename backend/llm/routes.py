from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request

from .client import list_models
from .config import Choice, Connection, ProviderInput

router = APIRouter(prefix="/api/settings")


@contextmanager
def errors():
    try:
        yield
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


# 写操作一律使用 POST：同源与 JSON 校验只作用于 POST。
@router.get("/models")
def settings(request: Request):
    store = request.app.state.providers
    return {"providers": store.list(), "reader": store.choice()}


def upstream_models(request: Request, data: Connection):
    with errors():
        key, headers = request.app.state.providers.credentials(data)
        return list_models(data.format, data.base_url, data.auth, key, headers)


@router.post("/models/fetch")
def fetch(data: Connection, request: Request):
    return {"models": upstream_models(request, data)}


@router.post("/models/test")
def test(data: Connection, request: Request):
    upstream_models(request, data)
    return {"ok": True}


@router.post("/models", status_code=201)
def create(data: ProviderInput, request: Request):
    with errors():
        return request.app.state.providers.save(data)


@router.post("/models/{pid}")
def update(pid: int, data: ProviderInput, request: Request):
    with errors():
        return request.app.state.providers.save(data, pid)


@router.post("/models/{pid}/delete")
def delete(pid: int, request: Request):
    request.app.state.providers.delete(pid)
    return {"ok": True}


@router.post("/models/{pid}/toggle")
def toggle(pid: int, request: Request):
    with errors():
        request.app.state.providers.toggle(pid)
    return {"ok": True}


@router.post("/reader")
def choose(data: Choice, request: Request):
    with errors():
        request.app.state.providers.set_choice(data)
    return {"ok": True}

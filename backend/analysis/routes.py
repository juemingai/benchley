from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .html import render
from .retest import Credentials
from .service import Busy

router = APIRouter(prefix="/api/tasks/{tid}/analysis")


class Options(BaseModel):
    retest: Credentials | None = None


def existing(request: Request, tid: str) -> dict:
    task = request.app.state.store.snapshot(tid)
    if not task:
        raise HTTPException(404, "任务不存在")
    return task


@router.get("")
def read(tid: str, request: Request):
    existing(request, tid)
    return request.app.state.analysis.get(tid)


@router.post("", status_code=202)
async def start(tid: str, request: Request, options: Options):
    try:
        request.app.state.analysis.start(tid, options.retest)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    except (Busy, ValueError) as e:
        raise HTTPException(409, str(e)) from None
    return request.app.state.analysis.get(tid)


@router.get("/report.html")
def download(tid: str, request: Request):
    task = existing(request, tid)
    analysis = request.app.state.analysis.get(tid)
    if not analysis["result"]:
        raise HTTPException(404, "尚未生成解读报告")
    return HTMLResponse(
        render(task, analysis),
        headers={"Content-Disposition": f'attachment; filename="benchley-report-{tid[:8]}.html"'},
    )

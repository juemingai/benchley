from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from .html import render

router = APIRouter(prefix="/api/tasks/{tid}/analysis")


def existing(request: Request, tid: str) -> dict:
    task = request.app.state.store.snapshot(tid)
    if not task:
        raise HTTPException(404, "任务不存在")
    return task


@router.get("")
def read(tid: str, request: Request):
    existing(request, tid)
    return request.app.state.reports.get(tid)


@router.get("/report.html")
def download(tid: str, request: Request):
    task = existing(request, tid)
    analysis = request.app.state.reports.get(tid)
    if not analysis["result"]:
        raise HTTPException(404, "尚未生成解读报告")
    return HTMLResponse(
        render(task, analysis),
        headers={"Content-Disposition": f'attachment; filename="benchley-report-{tid[:8]}.html"'},
    )

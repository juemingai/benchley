"""SQLite 仅存索引与统计，详细请求按用例压缩。写完详情后再发布完成事件。"""

import gzip
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from .retention import fit_detail

MAX_DETAIL_BYTES = 64 * 1024 * 1024


class DetailTooLarge(ValueError):
    pass


def scrubber(config):
    # 请求头按名称脱敏。对上游回显的长凭据，也覆盖普通文本、URL 和 JSON 转义形式。
    names = {"authorization", "x-api-key", *(key.lower() for key in config["headers"])}
    sensitive = {config["api_key"], *config["headers"].values()}
    long, short = set(), set()
    for token in sensitive:
        if token:
            target = long if len(token) >= 6 else short
            target.update((token, quote(token, safe=""), json.dumps(token)[1:-1]))

    def alternatives(values):
        return "|".join(map(re.escape, sorted(values, key=len, reverse=True)))

    anywhere = re.compile(alternatives(long)) if long else None
    # “X-Flag: 1” 这类短值只在认证或请求头上下文中替换，保留 /v1、Token 计数和正文。
    contextual = (
        re.compile(
            rf"""(?i:((?<![\w.-])(?:{alternatives(names)})["']?\s*[:=]\s*["']?(?:Bearer\s+)?|\bBearer\s+))"""
            rf"""(?:{alternatives(short)})(?![\w-])"""
        )
        if short
        else None
    )

    def clean(value, field=None):
        if isinstance(value, str):
            if value == config["api_key"]:
                return "[已隐藏]"
            if anywhere:
                value = anywhere.sub("[已隐藏]", value)
            if contextual:
                value = contextual.sub(r"\1[已隐藏]", value)
            return value
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if field is None and key in {"status", "kind", "verdict", "severity"}:
                    result[key] = item  # 引擎判定枚举不来自上游，不能替换。
                elif str(key).lower() in names and (
                    field == "headers" or isinstance(item, str) and item in sensitive
                ):
                    result[key] = "***"
                else:
                    result[key] = clean(item, key)
            return result
        if isinstance(value, (list, tuple)):
            return [clean(v, field) for v in value]
        return value

    return clean


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, created REAL, ended REAL, status TEXT,
                    config TEXT, models TEXT, version INTEGER DEFAULT 0, message TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS cases (
                    task TEXT, model INTEGER, seq INTEGER, spec TEXT, status TEXT,
                    result TEXT, version INTEGER DEFAULT 0, PRIMARY KEY (task,model,seq)
                );
            """)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.root / "benchley.db", timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create(self, config, models, catalog):
        tid = uuid.uuid4().hex
        with self.db() as db:
            db.execute(
                "INSERT INTO tasks(id,created,status,config,models) VALUES(?,?,'running',?,?)",
                (tid, time.time(), json.dumps(config), json.dumps(models)),
            )
            db.executemany(
                "INSERT INTO cases(task,model,seq,spec,status) VALUES(?,?,?,?,'waiting')",
                [
                    (tid, index, i, json.dumps(case))
                    for index in range(len(models))
                    for i, case in enumerate(catalog)
                ],
            )
        return tid

    def update_case(self, tid, index, seq, result=None):
        status, summary = "running", None
        if result is not None:
            result = fit_detail(result)
            status = result["status"]
            path = self.file(tid, index, seq)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            try:
                with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=3) as f:
                    json.dump(result, f, ensure_ascii=False, allow_nan=False)
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
            attempts = result.get("attempts", [])
            latencies = [
                # 同步响应一次返回，没有首包和首字耗时。
                [a.get(k) if a.get("stream") else None for k in ("ttfb_ms", "first_text_ms")]
                + [a.get("latency_ms")]
                for a in attempts
                if a.get("generation")
                and a.get("status") == 200
                and not (a.get("stream_error") or a.get("error"))
            ]
            summary = json.dumps(
                {
                    k: result.get(k)
                    for k in (
                        "note",
                        "duration_ms",
                        "input_tokens",
                        "output_tokens",
                        "cache_read_input_tokens",
                        "cache_creation_input_tokens",
                        "severity",
                        "kind",
                        "expected",
                        "verdict",
                    )
                }
                | {"requests": len(attempts), "latencies": latencies},
                allow_nan=False,
            )
        self._update_index(tid, index, seq, status, summary)

    def record_error(self, tid, index, seq, note, requests):
        # 即使详情目录不可写，仍能通过 SQLite 发布这条用例的终态。
        summary = json.dumps({"storage_error": True, "note": note, "requests": requests}, allow_nan=False)
        self._update_index(tid, index, seq, "error", summary)

    def _update_index(self, tid, index, seq, status, summary):
        with self.db() as db:
            row = db.execute(
                """UPDATE tasks SET version=version+1
                WHERE id=? AND status='running' RETURNING version""",
                (tid,),
            ).fetchone()
            if row:
                db.execute(
                    """UPDATE cases SET status=?,result=?,version=?
                    WHERE task=? AND model=? AND seq=?""",
                    (status, summary, row[0], tid, index, seq),
                )

    def finish(self, tid, status, message=""):
        with self.db() as db:
            row = db.execute(
                """UPDATE tasks SET status=?,message=?,ended=?,version=version+1
                WHERE id=? AND status='running' RETURNING version""",
                (status, message, time.time(), tid),
            ).fetchone()
            if row:
                db.execute(
                    """UPDATE cases SET status='interrupted',version=? WHERE task=?
                    AND status IN ('waiting','running')""",
                    (row[0], tid),
                )

    def recover(self):
        with self.db() as db:
            pending = db.execute("SELECT id FROM tasks WHERE status='running'").fetchall()
        for row in pending:
            self.finish(row[0], "interrupted", "服务重启，已保留完成的用例。")

    @staticmethod
    def decode(row):
        task = dict(row)
        for key in ("config", "models"):
            task[key] = json.loads(task[key])
        return task

    def history(self):
        with self.db() as db:
            rows = db.execute("""SELECT t.*,count(*) AS total,
                count(c.result) AS done FROM tasks t JOIN cases c ON t.id=c.task
                GROUP BY t.id ORDER BY created DESC""")
            return [self.decode(row) for row in rows]

    def task_state(self, tid):
        with self.db() as db:
            return db.execute("SELECT status,version FROM tasks WHERE id=?", (tid,)).fetchone()

    def snapshot(self, tid, since=-1):
        with self.db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if not row or row["version"] <= since:
                return None
            task = self.decode(row)
            rows = db.execute(
                "SELECT * FROM cases WHERE task=? AND version>? ORDER BY model,seq", (tid, since)
            )
            task["cases"] = [
                {
                    **json.loads(r["spec"]),
                    **json.loads(r["result"] or "{}"),
                    "model": r["model"],
                    "seq": r["seq"],
                    "status": r["status"],
                }
                for r in rows
            ]
            return task

    def file(self, tid, index, seq):
        return self.root / tid / f"{index}-{seq}.json.gz"

    def detail(self, tid, index, seq):
        with self.db() as db:
            row = db.execute(
                "SELECT result FROM cases WHERE task=? AND model=? AND seq=?", (tid, index, seq)
            ).fetchone()
        if not row or not row[0]:
            return None
        summary = json.loads(row[0])
        if summary.get("storage_error"):
            return {**summary, "status": "error", "attempts": []}
        # 兼容旧记录。gzip 尾部的大小会回绕，且可能有多个成员，按实际解压量检查。
        with gzip.open(self.file(tid, index, seq), "rb") as f:
            total = 0
            while chunk := f.read(64 * 1024):
                total += len(chunk)
                if total > MAX_DETAIL_BYTES:
                    raise DetailTooLarge(f"用例详情解压后超过 {MAX_DETAIL_BYTES} 字节，无法加载")
            f.seek(0)
            return json.load(f)

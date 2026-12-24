"""解读报告的存取。报告由对话中的 Agent 提交，每个任务保留最新一份。"""

import json
import time

from ..store import Store

_CASE_KEYS = ("model", "seq", "key", "id", "title", "status", "severity", "dimension", "expected", "note")


class Reports:
    def __init__(self, store: Store):
        self.store = store
        with store.db() as db:
            # status、progress、error 仅为兼容旧数据库而保留。
            db.execute("""CREATE TABLE IF NOT EXISTS analyses (
                task TEXT PRIMARY KEY, status TEXT, progress TEXT DEFAULT '', error TEXT DEFAULT '',
                model TEXT, updated REAL, content TEXT
            )""")
            if "chat" not in {r["name"] for r in db.execute("PRAGMA table_info(analyses)")}:
                db.execute("ALTER TABLE analyses ADD COLUMN chat TEXT DEFAULT ''")

    def get(self, tid: str) -> dict:
        with self.store.db() as db:
            row = db.execute("SELECT * FROM analyses WHERE task=? AND content IS NOT NULL", (tid,)).fetchone()
        if not row:
            return {"model": "", "updated": None, "chat": "", "result": None}
        return {
            "model": row["model"],
            "updated": row["updated"],
            "chat": row["chat"] or "",
            "result": json.loads(row["content"]),
        }

    def save(self, tid: str, chat: str, model: str, content: dict):
        with self.store.db() as db:
            db.execute(
                """INSERT INTO analyses(task,status,chat,model,updated,content) VALUES(?,'completed',?,?,?,?)
                ON CONFLICT(task) DO UPDATE SET status='completed',progress='',error='',chat=excluded.chat,
                model=excluded.model,updated=excluded.updated,content=excluded.content""",
                (tid, chat, model, time.time(), json.dumps(content, ensure_ascii=False)),
            )


def assemble(task: dict, output: dict, index: dict, must_read: list, reviewed: set, retests: list) -> dict:
    """补上引用用例的信息和复核记录，便于判断结论是否有原文支撑。"""
    sections = ("replacement", "risks", "usable", "advice")
    cited = dict.fromkeys(ref for key in sections for p in output[key] for ref in p["refs"])
    refs = [*cited, *(r["ref"] for r in retests if r["ref"] not in cited)]
    return {
        **output,
        "cases": {ref: {k: index[ref].get(k) for k in _CASE_KEYS} for ref in refs},
        "review": {
            "read": [ref for ref in index if ref in reviewed],
            "unread": [ref for ref in must_read if ref not in reviewed],
            "retests": retests,
        },
        "partial": task["status"] != "completed",
    }

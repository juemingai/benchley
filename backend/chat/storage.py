"""会话的存储。界面消息、模型上下文和复测记录分开保存，内容均已脱敏。"""

import gzip
import json
import time
import uuid

from pydantic_ai import Conversation, ConversationTypeAdapter

from ..retention import fit_detail
from ..store import Store


class ChatStore:
    def __init__(self, store: Store):
        self.store = store
        with store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, task TEXT, title TEXT, created REAL, updated REAL, status TEXT,
                    goal TEXT DEFAULT '', auto INTEGER DEFAULT 0, version INTEGER DEFAULT 0,
                    model TEXT DEFAULT '', state TEXT DEFAULT '{}', history BLOB
                );
                CREATE INDEX IF NOT EXISTS chats_by_task ON chats(task);
                CREATE TABLE IF NOT EXISTS chat_items (
                    chat TEXT, seq INTEGER, version INTEGER, data TEXT, PRIMARY KEY (chat,seq)
                );
                CREATE TABLE IF NOT EXISTS chat_probes (
                    chat TEXT, number INTEGER, data BLOB, PRIMARY KEY (chat,number)
                );
            """)

    def recover(self):
        """服务重启后，运行中的一轮无法继续；等待授权的会话不受影响。"""
        with self.store.db() as db:
            rows = db.execute("SELECT id FROM chats WHERE status='running'").fetchall()
        for row in rows:
            self.interrupt(row["id"], "服务重启，本轮已中断，可发送「继续」接着处理。")

    def interrupt(self, cid: str, message: str):
        chat, items = self.chat(cid), self.items(cid)
        version = chat["version"] + 1
        changed = [i | {"state": "failed", "version": version} for i in items if i.get("state") == "running"]
        seq = max((i["seq"] for i in items), default=-1) + 1
        changed.append({"seq": seq, "version": version, "kind": "error", "text": message})
        self.write(cid, changed, version=version, status="failed")

    def create(self, tid: str, title: str, goal: str, auto: bool) -> str:
        cid, now = uuid.uuid4().hex, time.time()
        with self.store.db() as db:
            db.execute(
                "INSERT INTO chats(id,task,title,created,updated,status,goal,auto) VALUES(?,?,?,?,?,'idle',?,?)",
                (cid, tid, title, now, now, goal, auto),
            )
        return cid

    def of_task(self, tid: str) -> list[dict]:
        with self.store.db() as db:
            rows = db.execute(
                "SELECT id,title,created,updated,status FROM chats WHERE task=? ORDER BY updated DESC", (tid,)
            )
            return [dict(r) for r in rows]

    def chat(self, cid: str) -> dict | None:
        """不含模型上下文，供频繁轮询使用。"""
        with self.store.db() as db:
            row = db.execute(
                """SELECT id,task,title,created,updated,status,goal,auto,version,model,state
                FROM chats WHERE id=?""",
                (cid,),
            ).fetchone()
        return dict(row) | {"auto": bool(row["auto"]), "state": json.loads(row["state"])} if row else None

    def items(self, cid: str, since: int = -1) -> list[dict]:
        with self.store.db() as db:
            rows = db.execute(
                "SELECT seq,version,data FROM chat_items WHERE chat=? AND version>? ORDER BY seq", (cid, since)
            )
            return [json.loads(r["data"]) | {"seq": r["seq"], "version": r["version"]} for r in rows]

    def write(self, cid: str, items: list[dict] = (), **values):
        """在一个事务中写入变更的消息和会话字段。"""
        if "state" in values:
            values["state"] = json.dumps(values["state"], ensure_ascii=False)
        values["updated"] = time.time()
        with self.store.db() as db:
            db.executemany(
                "INSERT OR REPLACE INTO chat_items(chat,seq,version,data) VALUES(?,?,?,?)",
                [
                    (
                        cid,
                        i["seq"],
                        i["version"],
                        json.dumps({k: v for k, v in i.items() if k not in ("seq", "version")}, ensure_ascii=False),
                    )
                    for i in items
                ],
            )
            columns = ",".join(f"{k}=?" for k in values)
            db.execute(f"UPDATE chats SET {columns} WHERE id=?", (*values.values(), cid))

    def history(self, cid: str) -> Conversation:
        with self.store.db() as db:
            blob = db.execute("SELECT history FROM chats WHERE id=?", (cid,)).fetchone()[0]
        if not blob:
            return Conversation(conversation_id=cid)
        return ConversationTypeAdapter.validate_json(gzip.decompress(blob))

    @staticmethod
    def pack(conversation: Conversation, clean) -> bytes:
        data = clean(json.loads(ConversationTypeAdapter.dump_json(conversation)))
        return gzip.compress(json.dumps(data, ensure_ascii=False).encode(), 3)

    def add_probe(self, cid: str, record: dict) -> int:
        data = gzip.compress(json.dumps(fit_detail(record), ensure_ascii=False).encode(), 3)
        with self.store.db() as db:
            return db.execute(
                """INSERT INTO chat_probes(chat,number,data)
                SELECT ?,coalesce(max(number),0)+1,? FROM chat_probes WHERE chat=? RETURNING number""",
                (cid, data, cid),
            ).fetchone()[0]

    def probe(self, cid: str, number: int) -> dict | None:
        with self.store.db() as db:
            row = db.execute("SELECT data FROM chat_probes WHERE chat=? AND number=?", (cid, number)).fetchone()
        return json.loads(gzip.decompress(row["data"])) if row else None

    def probes(self, cid: str) -> list[dict]:
        with self.store.db() as db:
            rows = db.execute("SELECT data FROM chat_probes WHERE chat=? ORDER BY number", (cid,)).fetchall()
        return [json.loads(gzip.decompress(r["data"])) for r in rows]

import os
import secrets
import sqlite3
import threading
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from .graph import build_graph
from .reader import Reader, make_reader
from .store import Store


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    thread: UUID | None = None


class Decision(BaseModel):
    approve: bool


def create_app(data_dir: str | None = None, reader: Reader | None = None) -> FastAPI:
    folder = data_dir or os.getenv("DATA_DIR", "data")
    Path(folder).mkdir(parents=True, exist_ok=True)
    demo, staff_key = os.getenv("DEMO") == "1", os.getenv("STAFF_KEY", "")
    if not demo and not staff_key:
        raise RuntimeError("Set STAFF_KEY, or DEMO=1 to try it on your own computer.")

    saver = SqliteSaver(sqlite3.connect(f"{folder}/chats.db", check_same_thread=False))
    saver.setup()
    graph = build_graph(Store(f"{folder}/shop.db"), reader or make_reader(), saver)
    # One turn at a time: two quick messages or a double-clicked approval must not run the same chat twice.
    turn = threading.Lock()
    app = FastAPI(title="Store support agent")

    def config(thread):
        return {"configurable": {"thread_id": str(thread)}}

    def pending(thread):
        waiting = graph.get_state(config(thread)).interrupts
        return waiting[0].value if waiting else None

    def staff(x_staff_key: str = Header("")):
        if not demo and not secrets.compare_digest(x_staff_key.encode(), staff_key.encode()):
            raise HTTPException(401, "Staff key required")

    def run(thread, data):
        before = len(graph.get_state(config(thread)).values.get("path", []))
        out = graph.invoke(data, config(thread))
        waiting = pending(thread)
        reply = "طلب الاسترجاع مستوفٍ للشروط، وأرسلته إلى موظف للموافقة." if waiting else out["reply"]
        return {"thread": str(thread), "reply": reply, "path": out["path"][before:], "waiting_for_staff": waiting is not None}

    @app.post("/chat")
    def chat(message: Message):
        with turn:
            thread = message.thread or uuid4()
            if pending(thread):
                return {"thread": str(thread), "reply": "طلبك ما زال عند الموظف، وسأخبرك فور رده.", "path": [], "waiting_for_staff": True}
            return run(thread, {"text": message.text})

    @app.get("/staff/approvals", dependencies=[Depends(staff)])
    def approvals():
        with turn:
            threads = {c.config["configurable"]["thread_id"] for c in saver.list(None)}
            return [{"thread": t, **p} for t in sorted(threads) if (p := pending(t))]

    @app.post("/staff/approvals/{thread}", dependencies=[Depends(staff)])
    def decide(thread: UUID, decision: Decision):
        with turn:
            if not pending(thread):
                raise HTTPException(409, "Nothing is waiting for approval in this chat")
            return run(thread, Command(resume=decision.approve))

    @app.get("/health")
    def health():
        return {"ok": True}

    if demo:
        @app.get("/", include_in_schema=False)
        def page():
            return FileResponse(Path(__file__).with_name("demo.html"))

    return app

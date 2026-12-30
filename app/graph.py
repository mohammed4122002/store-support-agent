"""The support agent as a LangGraph graph.

read -> (ask | verify | question | handoff | greet)
verify -> (status | refund | ask | handoff)
refund -> approval (pauses for a person) -> END
"""

import operator
from typing import Annotated, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .reader import Reader, normalise
from .store import POLICIES, Store, refund_problem

MAX_TRIES = 3


class State(TypedDict, total=False):
    text: str
    reply: str
    intent: str
    task: Literal["order_status", "refund"] | None
    order_id: str | None
    phone_tail: str | None
    verified_order: str | None
    waiting_for: Literal["order", "phone"] | None
    tries: int
    path: Annotated[list[str], operator.add]


def build_graph(store: Store, reader: Reader, checkpointer):
    def read(state: State):
        found = reader.read(state["text"], state.get("waiting_for"))
        update: State = {"intent": found.intent, "phone_tail": found.phone_tail, "path": ["read"]}
        if found.intent in ("order_status", "refund"):
            update["task"] = found.intent
        if found.order_id:
            update["order_id"] = found.order_id
        return update

    def after_read(state: State):
        intent = state["intent"]
        if intent in ("human", "question", "greeting"):
            return {"human": "handoff", "question": "question", "greeting": "greet"}[intent]
        if not state.get("task"):
            return "greet"
        return "verify" if state.get("order_id") else "ask"

    def greet(state: State):
        return {"reply": "أهلًا بك! أساعدك في متابعة طلب، أو استرجاعه، أو أسئلة الشحن والدفع. كيف أخدمك؟", "path": ["greet"]}

    def ask(state: State):
        if not state.get("order_id"):
            return {"reply": "ما رقم الطلب؟", "waiting_for": "order", "path": ["ask"]}
        return {"reply": "للتأكد من هويتك، ما آخر 4 أرقام من جوالك المسجّل؟", "waiting_for": "phone", "path": ["ask"]}

    def verify(state: State):
        order_id, phone = state["order_id"], state.get("phone_tail")
        if state.get("verified_order") == order_id:
            return {"path": ["verify"]}
        if phone is None:
            return {"verified_order": None, "path": ["verify"]}
        if store.check_owner(order_id, phone):
            return {"verified_order": order_id, "tries": 0, "waiting_for": None, "path": ["verify"]}
        # One message for a wrong number and an unknown order, so nobody can probe which orders exist.
        return {"verified_order": None, "tries": state.get("tries", 0) + 1, "path": ["verify"]}

    def after_verify(state: State):
        if state.get("verified_order") == state["order_id"]:
            return "status" if state["task"] == "order_status" else "refund"
        if state.get("tries", 0) >= MAX_TRIES:
            return "handoff"
        return "ask" if state.get("phone_tail") is None else "mismatch"

    def mismatch(state: State):
        return {"reply": "البيانات غير متطابقة. أرسل رقم الطلب من جديد.", "order_id": None, "waiting_for": "order", "path": ["mismatch"]}

    def status(state: State):
        order = store.order(state["order_id"])
        return {"reply": f"طلبك {order['id']} ({order['item']}): {order['status']}.", "task": None, "path": ["status"]}

    def refund(state: State):
        problem = refund_problem(store.order(state["order_id"]))
        if problem:
            return {"reply": problem, "task": None, "path": ["refund"]}
        return {"path": ["refund"]}

    def after_refund(state: State):
        return "approval" if state.get("task") == "refund" else END

    def approval(state: State):
        # LangGraph runs this node again from the top on resume, so nothing may change before interrupt().
        order = store.order(state["order_id"])
        approved = interrupt({"order_id": order["id"], "item": order["item"], "total": order["total"]})
        if approved is not True:
            reply = "راجع الموظف طلبك ولم يوافق على الاسترجاع. اكتب «موظف» إذا أردت التحدث معه."
        elif refund_problem(store.order(order["id"])) or not store.refund(order["id"]):
            reply = "هذا الطلب تم استرجاعه من قبل."
        else:
            reply = f"وافق الموظف على الاسترجاع، وسيعود مبلغ {order['total']} ريالًا إلى وسيلة الدفع نفسها."
        return {"reply": reply, "task": None, "path": ["approval"]}

    def question(state: State):
        text = normalise(state["text"])
        score, best = max(((sum(normalise(w) in text for w in p["words"]), i) for i, p in enumerate(POLICIES)), key=lambda x: (x[0], -x[1]))
        if not score:
            return {"reply": "لا أجد جوابًا مؤكدًا لهذا السؤال. اكتب «موظف» وأحوّلك إلى الفريق.", "path": ["question"]}
        return {"reply": f"{POLICIES[best]['text']} (المصدر: سياسة {POLICIES[best]['id']})", "path": ["question"]}

    def handoff(state: State, config: RunnableConfig):
        reason = "طلب العميل موظفًا" if state["intent"] == "human" else "فشل التحقق من الهوية"
        ticket = store.open_ticket(config["configurable"]["thread_id"], reason)
        return {"reply": f"حوّلتك إلى موظف، ورقم تذكرتك {ticket}.", "task": None, "order_id": None, "waiting_for": None, "tries": 0, "path": ["handoff"]}

    g = StateGraph(State)
    for node in (read, greet, ask, verify, mismatch, status, refund, approval, question, handoff):
        g.add_node(node.__name__, node)
    g.add_edge(START, "read")
    g.add_conditional_edges("read", after_read, ["greet", "ask", "verify", "question", "handoff"])
    g.add_conditional_edges("verify", after_verify, ["status", "refund", "ask", "mismatch", "handoff"])
    g.add_conditional_edges("refund", after_refund, ["approval", END])
    for last in ("greet", "ask", "mismatch", "status", "approval", "question", "handoff"):
        g.add_edge(last, END)
    return g.compile(checkpointer=checkpointer)

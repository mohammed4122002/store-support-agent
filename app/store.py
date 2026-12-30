"""The shop's own data: orders, policies and tickets. Swap this file to connect a real shop."""

import sqlite3
import threading
from datetime import date, timedelta

REFUND_DAYS = 14
MAX_FAILED_CHECKS = 5

POLICIES = [
    {"id": "الشحن", "words": ["شحن", "توصيل", "يوصل", "توصل", "كم يوم"], "text": "التوصيل داخل المدن خلال يومين إلى 4 أيام عمل، ورسومه 20 ريالًا، ومجاني للطلبات فوق 200 ريال."},
    {"id": "الاسترجاع", "words": ["سياسة", "شروط", "استبدال", "تبديل"], "text": f"يمكن استرجاع المنتج خلال {REFUND_DAYS} يومًا من استلامه، وكل طلب استرجاع يراجعه موظف."},
    {"id": "الدفع", "words": ["دفع", "ادفع", "بطاقة", "تحويل", "مدى", "تقسيط"], "text": "الدفع ببطاقة مدى أو فيزا أو ماستركارد، أو عند الاستلام داخل الرياض وجدة."},
    {"id": "أوقات العمل", "words": ["دوام", "ساعات", "مفتوح", "اوقات", "متى تفتح"], "text": "فريق الدعم يعمل من الأحد إلى الخميس، من 9 صباحًا إلى 6 مساءً."},
]


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.executescript(
                """
                create table if not exists orders (id text primary key, phone text, item text, total integer, status text, delivered text, refunded integer default 0, failed_checks integer default 0);
                create table if not exists tickets (id integer primary key autoincrement, thread text, reason text);
                """
            )
            today = date.today()
            self.db.executemany(
                "insert or ignore into orders (id, phone, item, total, status, delivered) values (?,?,?,?,?,?)",
                [
                    ("1001", "0500004321", "سماعة لاسلكية", 249, "مع شركة الشحن، وتصل غدًا", None),
                    ("1002", "0500007788", "حقيبة ظهر", 180, "تم التسليم", str(today - timedelta(days=3))),
                    ("1003", "0500005566", "ساعة ذكية", 620, "تم التسليم", str(today - timedelta(days=40))),
                ],
            )

    def order(self, order_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("select * from orders where id = ?", (order_id,)).fetchone()
        return dict(row) if row else None

    def check_owner(self, order_id: str, phone_tail: str) -> bool:
        """Counts failures on the order itself, so opening a new chat does not give new guesses."""
        with self.lock, self.db:
            row = self.db.execute("select phone, failed_checks from orders where id = ?", (order_id,)).fetchone()
            if not row or row["failed_checks"] >= MAX_FAILED_CHECKS:
                return False
            ok = row["phone"].endswith(phone_tail) and len(phone_tail) == 4
            self.db.execute("update orders set failed_checks = ? where id = ?", (0 if ok else row["failed_checks"] + 1, order_id))
            return ok

    def refund(self, order_id: str) -> bool:
        """True only for the call that actually refunds, so a repeated approval cannot pay twice."""
        with self.lock, self.db:
            return self.db.execute("update orders set refunded = 1 where id = ? and refunded = 0", (order_id,)).rowcount == 1

    def open_ticket(self, thread: str, reason: str) -> int:
        with self.lock, self.db:
            return self.db.execute("insert into tickets (thread, reason) values (?, ?)", (thread, reason)).lastrowid


def refund_problem(order: dict) -> str | None:
    if order["refunded"]:
        return "هذا الطلب تم استرجاعه من قبل."
    if not order["delivered"]:
        return "الطلب لم يصل بعد، ويمكن طلب الاسترجاع بعد استلامه."
    if (date.today() - date.fromisoformat(order["delivered"])).days > REFUND_DAYS:
        return f"مرّ على استلام الطلب أكثر من {REFUND_DAYS} يومًا، وهذا خارج سياسة الاسترجاع."
    return None

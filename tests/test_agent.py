import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.reader import RuleReader

KEY = {"X-Staff-Key": "test-key"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DEMO", raising=False)
    monkeypatch.setenv("STAFF_KEY", "test-key")
    return TestClient(create_app(str(tmp_path), RuleReader()))


def talk(client, *texts, thread=None):
    for text in texts:
        out = client.post("/chat", json={"text": text, "thread": thread}).json()
        thread = out["thread"]
    return out


def test_status_only_after_verification(client):
    out = talk(client, "وين طلبي؟")
    assert out["path"] == ["read", "ask"]
    out = talk(client, "1001", thread=out["thread"])
    assert "سماعة" not in out["reply"]
    out = talk(client, "٤٣٢١", thread=out["thread"])
    assert "سماعة" in out["reply"] and out["path"] == ["read", "verify", "status"]


def test_verified_for_one_order_is_not_verified_for_another(client):
    out = talk(client, "وين طلبي 1001", "4321")
    out = talk(client, "وين طلبي 1002", thread=out["thread"])
    assert "حقيبة" not in out["reply"] and out["path"][-1] == "ask"


def test_unknown_order_and_wrong_phone_look_the_same(client):
    wrong = talk(client, "وين طلبي 1001", "0000")
    unknown = talk(client, "وين طلبي 9999", "0000")
    assert wrong["reply"] == unknown["reply"]


def test_three_failures_hand_over_to_a_person(client):
    out = talk(client, "وين طلبي 1001", "0000", "1001", "1111", "1001", "2222")
    assert out["path"][-1] == "handoff"


def test_new_chats_do_not_give_new_guesses(client):
    for guess in range(5):
        talk(client, "وين طلبي 1001", f"000{guess}")
    assert "سماعة" not in talk(client, "وين طلبي 1001", "4321")["reply"]


def test_refund_waits_for_a_person_and_pays_once(client):
    out = talk(client, "بدي استرجع طلبي 1002", "7788")
    assert out["waiting_for_staff"]
    thread = out["thread"]
    assert client.get("/staff/approvals", headers=KEY).json()[0]["order_id"] == "1002"
    assert talk(client, "شو صار؟", thread=thread)["waiting_for_staff"]
    done = client.post(f"/staff/approvals/{thread}", json={"approve": True}, headers=KEY).json()
    assert "180" in done["reply"]
    assert client.post(f"/staff/approvals/{thread}", json={"approve": True}, headers=KEY).status_code == 409
    assert "من قبل" in talk(client, "بدي استرجع طلبي 1002", thread=thread)["reply"]


def test_two_chats_cannot_refund_the_same_order_twice(client):
    chats = [talk(client, "بدي استرجع طلبي 1002", "7788")["thread"] for _ in range(2)]
    replies = [client.post(f"/staff/approvals/{t}", json={"approve": True}, headers=KEY).json()["reply"] for t in chats]
    assert "180" in replies[0] and "من قبل" in replies[1]


def test_rejected_refund_does_not_pay(client):
    out = talk(client, "بدي استرجع طلبي 1002", "7788")
    done = client.post(f"/staff/approvals/{out['thread']}", json={"approve": False}, headers=KEY).json()
    assert "لم يوافق" in done["reply"]
    assert talk(client, "بدي استرجع طلبي 1002", thread=out["thread"])["waiting_for_staff"]


@pytest.mark.parametrize("order,phone,word", [("1003", "5566", "خارج"), ("1001", "4321", "لم يصل")])
def test_refund_rules_stop_before_staff(client, order, phone, word):
    out = talk(client, f"بدي استرجع طلبي {order}", phone)
    assert word in out["reply"] and not out["waiting_for_staff"]


def test_answers_name_their_source_or_admit_not_knowing(client):
    assert "المصدر" in talk(client, "كم رسوم التوصيل؟")["reply"]
    assert "المصدر: سياسة الاسترجاع" in talk(client, "ايش سياسة الاسترجاع؟")["reply"]


def test_question_does_not_lose_the_open_task(client):
    out = talk(client, "وين طلبي 1001", "كم رسوم التوصيل؟", "4321")
    assert "سماعة" in out["reply"]


def test_staff_needs_the_key(client):
    assert client.get("/staff/approvals").status_code == 401


def test_waiting_approval_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("STAFF_KEY", "test-key")
    out = talk(TestClient(create_app(str(tmp_path), RuleReader())), "بدي استرجع طلبي 1002", "7788")
    again = TestClient(create_app(str(tmp_path), RuleReader()))
    done = again.post(f"/staff/approvals/{out['thread']}", json={"approve": True}, headers=KEY).json()
    assert "180" in done["reply"]

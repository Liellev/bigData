"""Public smoke tests: one example per method, taken from the handout and sample_data.json.

Run in the folder that holds hw2.py and sample_data.json, with MongoDB running:
    python -m pytest test_public.py -v
Passing them shows that the methods run; the design checks are in check_design.py and check_concurrency.py.
"""
from datetime import datetime

import pytest
from pymongo.errors import WriteError

import hw2


@pytest.fixture()
def db():
    tickets_db = hw2.TicketDB(db_name="hw2_public_test")
    tickets_db.setup()
    yield tickets_db
    tickets_db.reset_database()


def test_rules_live_in_the_database(db):
    with pytest.raises(WriteError):  # a write from outside TicketDB, with a priority outside 1 to 4
        db.db["tickets"].insert_one({"ticket_id": "T-5000", "building_id": "B-ENG", "title": "Bypass", "status": "open",
                                     "priority": 9, "opened_at": datetime(2026, 10, 1, 9, 0)})


def test_load_data_counts(db):
    assert db.load_data() == {"buildings": 4, "tickets": 9, "updates": 13}


def test_save_building_shows_new_contact(db):
    db.save_building("B-GYM", "Sports Hall", "Noa Barak", "03-555-0120", "noa.barak@campus.example")
    db.open_ticket("T-5003", "B-GYM", "Net torn", 3, datetime(2026, 10, 1, 9, 0))
    assert db.get_ticket("T-5003")["building"]["contact"]["name"] == "Noa Barak"


def test_add_update_appears_in_history(db):
    db.add_update("T-1003", datetime(2026, 10, 1, 9, 0), "liat.vaizman", "Bulb ordered.")
    assert db.get_ticket("T-1003", history_limit=5)["history"][0]["note"] == "Bulb ordered."


def test_open_ticket(db):
    assert db.open_ticket("T-5001", "B-ENG", "Broken chair", 2, datetime(2026, 10, 1, 9, 0)) == "T-5001"
    assert db.get_ticket("T-5001")["opened_contact_name"] == "Shahaf Shperberg"


def test_invalid_priority_is_rejected(db):
    with pytest.raises(hw2.InvalidTicket):
        db.open_ticket("T-5002", "B-ENG", "Broken chair", 9, datetime(2026, 10, 1, 9, 0))


def test_get_ticket_with_newest_update(db):
    ticket = db.get_ticket("T-1001", history_limit=1)
    assert ticket["view_count"] == 0 and ticket["building"]["name"] == "Engineering Hall"
    assert ticket["history"][0]["note"] == "Pipe section replaced; floor is drying."


def test_open_queue(db):
    assert [row["ticket_id"] for row in db.get_open_queue("B-ENG", limit=1)] == ["T-1002"]


def test_close_ticket_twice(db):
    assert db.close_ticket("T-1002", datetime(2026, 10, 2, 9, 0)) is True
    assert db.close_ticket("T-1002", datetime(2026, 10, 2, 9, 5)) is False


def test_record_view_and_mark_item_done(db):
    db.record_view("T-1001")
    db.mark_item_done("T-1001", 2)
    ticket = db.get_ticket("T-1001")
    assert ticket["view_count"] == 1 and ticket["checklist"][2]["done"] is True


def test_audit_finds_the_record_without_title(db):
    assert db.audit_data_quality()["missing_field"] == ["T-L004"]


def test_building_report_example(db):
    report = {row["building_id"]: row for row in db.get_building_report()}
    assert report["B-ENG"] == {"building_id": "B-ENG", "name": "Engineering Hall",
                               "open": 5, "closed": 1, "urgent_open": 1}
    assert report["B-GYM"] == {"building_id": "B-GYM", "name": "Sports Hall",
                               "open": 0, "closed": 0, "urgent_open": 0}

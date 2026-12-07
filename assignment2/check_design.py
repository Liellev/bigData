"""Measure the properties of your design that ordinary tests do not show, on your hw2.py.

Run it next to hw2.py, with MongoDB running:
    python check_design.py
It uses its own database, hw2_check_design, and deletes it at the end. Nothing here is submitted, and passing it does
not replace the tests: it measures what the handout requires and prints what it found.

The script watches the commands that PyMongo sends to MongoDB (PyMongo's command monitoring). For each command it
records the command itself, the size of MongoDB's reply, and the number of documents a write changed.
"""
import logging
import threading
from datetime import datetime
from typing import Callable, List

import bson
from pymongo import monitoring

DB_NAME = "hw2_check_design"
READ_COMMANDS = {"find", "aggregate", "count", "distinct", "getMore"}
WRITE_COMMANDS = {"insert", "update", "delete", "findAndModify"}
DRIVER_FIELDS = {"$db", "lsid", "$clusterTime", "$readPreference", "txnNumber", "readConcern", "writeConcern"}

log = logging.getLogger("check_design")


class _Recorder(monitoring.CommandListener):
    """Records the commands sent by the thread that is recording."""

    def __init__(self) -> None:
        self.local = threading.local()

    def _log(self):
        return getattr(self.local, "commands", None)

    def started(self, event) -> None:
        commands = self._log()
        if commands is not None:
            commands.append({"id": event.request_id, "name": event.command_name, "command": dict(event.command),
                             "reply_bytes": 0, "written": 0})

    def succeeded(self, event) -> None:
        commands = self._log()
        if commands is None:
            return
        for entry in reversed(commands):
            if entry["id"] == event.request_id:
                reply = event.reply
                entry["reply_bytes"] = len(bson.encode(reply))
                if event.command_name == "update":
                    entry["written"] = reply.get("nModified", 0) + len(reply.get("upserted", []))
                elif event.command_name in ("insert", "delete"):
                    entry["written"] = reply.get("n", 0)
                elif event.command_name == "findAndModify":
                    last = reply.get("lastErrorObject", {})
                    entry["written"] = last.get("n", 0) if (last.get("updatedExisting") or last.get("upserted")) else 0
                break

    def failed(self, event) -> None:
        pass


_RECORDER = _Recorder()
monitoring.register(_RECORDER)  # applies to every MongoClient created after this line


def record(call: Callable) -> List[dict]:
    """Run call() and return the commands it sent."""
    _RECORDER.local.commands = []
    try:
        call()
        return _RECORDER.local.commands
    finally:
        _RECORDER.local.commands = None


def _fresh(make_db: Callable, data_path: str):
    db = make_db(DB_NAME)
    db.setup(data_path)
    return db


def _add_tickets(db, building_id: str, count: int, prefix: str, close: bool = False) -> None:
    for i in range(count):
        ticket_id = "%s-%04d" % (prefix, i)
        db.open_ticket(ticket_id, building_id, "Generated ticket %d" % i, 1 + i % 4, datetime(2026, 10, 1, 8, i % 60))
        if close:
            db.close_ticket(ticket_id, datetime(2026, 10, 2, 8, 0))


def _walk(node, stages: list, keys: list, docs: list) -> None:
    """Collect plan stage names and examined counts from an explain() result of a find or an aggregate.

    The echo of the command and the plans that MongoDB rejected are skipped: only the winning plan counts. The stages
    are read from the winning plan only (executionStages repeats them), the examined counts from executionStats.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("command", "originalCommand", "rejectedPlans", "executionStages"):
                continue
            if key == "stage" and isinstance(value, str):
                stages.append(value)
            elif key in ("$sort", "$group", "$match", "$limit", "$project", "$lookup"):
                stages.append(key)
            elif key == "totalKeysExamined":
                keys.append(value)
            elif key == "totalDocsExamined":
                docs.append(value)
            _walk(value, stages, keys, docs)
    elif isinstance(node, list):
        for value in node:
            _walk(value, stages, keys, docs)


def _queue_query(commands: List[dict]):
    reads = [c for c in commands if c["name"] in ("find", "aggregate") and c["command"].get(c["name"]) == "tickets"]
    return reads[-1] if reads else None


def queue_plan(make_db: Callable, data_path: str) -> dict:
    """The plan of get_open_queue for one building, with closed tickets and other buildings' tickets around it."""
    db = _fresh(make_db, data_path)
    try:
        _add_tickets(db, "B-LIB", 30, "T-QLIB")
        _add_tickets(db, "B-ENG", 30, "T-QENG", close=True)
        open_count = len(db.get_open_queue("B-ENG"))
        query = _queue_query(record(lambda: db.get_open_queue("B-ENG")))
        limited = _queue_query(record(lambda: db.get_open_queue("B-ENG", limit=2)))
        if query is None:
            return {"ok": False, "reason": "get_open_queue sent no find or aggregate on the tickets collection"}
        command = {k: v for k, v in query["command"].items() if k not in DRIVER_FIELDS}
        if query["name"] == "aggregate":
            command["cursor"] = {}
        plan = db.db.command("explain", command, verbosity="executionStats")
        stages, keys, docs = [], [], []
        _walk(plan, stages, keys, docs)
        limit_in_mongodb = limited is not None and (
            "limit" in limited["command"]
            or any("$limit" in stage for stage in limited["command"].get("pipeline", [])))
        result = {
            "stages": stages, "open_tickets": open_count,
            "keys_examined": max(keys) if keys else None, "docs_examined": max(docs) if docs else None,
            "sort_stage": "SORT" in stages or "$sort" in stages, "collection_scan": "COLLSCAN" in stages,
            "limit_in_mongodb": limit_in_mongodb,
        }
        result["ok"] = (not result["sort_stage"] and not result["collection_scan"] and limit_in_mongodb
                        and result["keys_examined"] is not None and result["keys_examined"] <= open_count
                        and result["docs_examined"] is not None and result["docs_examined"] <= open_count)
        return result
    finally:
        db.reset_database()


def _ticket_bytes(db, ticket_id: str) -> int:
    return len(bson.encode(db.tickets.find_one({"ticket_id": ticket_id})))


def ticket_size(make_db: Callable, data_path: str, first: int = 500, second: int = 1000) -> dict:
    """The size of a ticket's document after `first` and after `second` updates of equal length."""
    db = _fresh(make_db, data_path)
    try:
        sizes = [_ticket_bytes(db, "T-1002")]
        for i in range(second):
            db.add_update("T-1002", datetime(2026, 9, 5, 8, 0), "check.design", "Update number %05d" % i)
            if i + 1 == first:
                sizes.append(_ticket_bytes(db, "T-1002"))
        sizes.append(_ticket_bytes(db, "T-1002"))
        history = db.get_ticket("T-1002", history_limit=second + 10)["history"]
        all_kept = len(history) == second + 2  # the 2 updates of the data file
        return {"ok": sizes[2] == sizes[1] and all_kept, "sizes": sizes, "updates": (first, second),
                "all_kept": all_kept}
    finally:
        db.reset_database()


def _document_counts(db) -> dict:
    return {name: db.db[name].count_documents({}) for name in db.db.list_collection_names()}


def contact_change(make_db: Callable, data_path: str, many: int = 200) -> dict:
    """Documents written by a change of contact, for a building with 1 ticket and one with `many` tickets."""
    db = _fresh(make_db, data_path)
    try:
        written = {}
        for building_id, count in (("B-CHK1", 1), ("B-CHKN", many)):
            db.save_building(building_id, "Check building", "First Contact", "03-555-0001", "first@campus.example")
            _add_tickets(db, building_id, count, "T-" + building_id)
            commands = record(lambda: db.save_building(building_id, "Check building", "Second Contact",
                                                       "03-555-0002", "second@campus.example"))
            written[count] = sum(c["written"] for c in commands)
        before = _document_counts(db)
        db.save_building("B-CHKN", "Check building", "Second Contact", "03-555-0002", "second@campus.example")
        repeat_adds_nothing = _document_counts(db) == before
        ticket = db.get_ticket("T-B-CHKN-0000")
        snapshot = (ticket.get("opened_contact_name") == "First Contact"
                    and (ticket.get("building") or {}).get("contact", {}).get("name") == "Second Contact")
        return {"ok": written[1] == written[many] and repeat_adds_nothing and snapshot,
                "written": written, "repeat_adds_nothing": repeat_adds_nothing, "snapshot": snapshot}
    finally:
        db.reset_database()


def write_concerns(make_db: Callable, data_path: str) -> dict:
    """The write concern of every write that each method of the write-concern table sends."""
    db = _fresh(make_db, data_path)
    calls = {
        "open_ticket": lambda: db.open_ticket("T-WC01", "B-ENG", "Write concern check", 2, datetime(2026, 10, 1, 9, 0),
                                              checklist=[{"item": "Look", "done": False}]),
        "add_update": lambda: db.add_update("T-WC01", datetime(2026, 10, 1, 10, 0), "check.design", "Checked."),
        "save_building": lambda: db.save_building("B-ENG", "Engineering Hall", "Next Contact", "03-555-0105",
                                                  "next@campus.example"),
        "mark_item_done": lambda: db.mark_item_done("T-WC01", 0),
        "close_ticket": lambda: db.close_ticket("T-WC01", datetime(2026, 10, 2, 9, 0)),
        "record_view": lambda: db.record_view("T-1001"),
    }
    expected = {name: "majority" for name in calls}
    expected["record_view"] = 1
    try:
        seen, ok = {}, True
        for name, call in calls.items():
            commands = record(call)
            levels = [(c["command"].get("writeConcern") or {}).get("w")
                      for c in commands if c["name"] in WRITE_COMMANDS]
            seen[name] = levels
            ok = ok and bool(levels) and all(level == expected[name] for level in levels)
        return {"ok": ok, "seen": seen, "expected": expected}
    finally:
        db.reset_database()


def _cost(commands: List[dict]) -> tuple:
    queries = sum(1 for c in commands if c["name"] in READ_COMMANDS and c["name"] != "getMore")
    returned = sum(c["reply_bytes"] for c in commands if c["name"] in READ_COMMANDS)
    return queries, returned


def report_cost(make_db: Callable, data_path: str, more_tickets: int = 600, more_buildings: int = 36) -> dict:
    """Queries and bytes returned by get_building_report as tickets and buildings are added."""
    db = _fresh(make_db, data_path)
    try:
        buildings = db.db["buildings"].count_documents({}) if "buildings" in db.db.list_collection_names() else None
        rows = db.get_building_report()
        shape_ok = isinstance(rows, list) and len(rows) > 0 and (buildings is None or len(rows) == buildings)
        queries, returned = _cost(record(db.get_building_report))
        _add_tickets(db, "B-ENG", more_tickets, "T-RPT")
        _, returned_more = _cost(record(db.get_building_report))
        for i in range(more_buildings):
            db.save_building("B-X%02d" % i, "Extra building %d" % i, "Extra Contact", "03-555-0200", "x@campus.example")
        queries_more, _ = _cost(record(db.get_building_report))
        ok = shape_ok and queries >= 1 and queries_more == queries and returned_more - returned < 512
        return {"ok": ok, "queries": (queries, queries_more), "bytes": (returned, returned_more),
                "added": (more_tickets, more_buildings), "rows": len(rows) if isinstance(rows, list) else None}
    finally:
        db.reset_database()


def audit_cost(make_db: Callable, data_path: str, more_tickets: int = 600) -> dict:
    """Bytes returned by audit_data_quality before and after many valid tickets are added."""
    db = _fresh(make_db, data_path)
    try:
        result = db.audit_data_quality()
        shape_ok = isinstance(result, dict) and set(result) == {"missing_field", "bad_priority", "bad_status",
                                                                "bad_opened_at"}
        queries, returned = _cost(record(db.audit_data_quality))
        _add_tickets(db, "B-LIB", more_tickets, "T-AUD")
        _, returned_more = _cost(record(db.audit_data_quality))
        ok = shape_ok and queries >= 1 and returned_more - returned < 512
        return {"ok": ok, "bytes": (returned, returned_more), "added": more_tickets, "shape_ok": shape_ok}
    finally:
        db.reset_database()


def _could_not_run(section: str, error: Exception) -> None:
    log.info("[FAILS] %s: the check could not run: %s: %s", section, type(error).__name__, error)


def main() -> None:
    import hw2  # the hw2.py next to this script

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    make_db = lambda name: hw2.TicketDB(db_name=name)  # noqa: E731
    path = hw2.DEFAULT_DATA
    checks = [("1.4 add_update", _report_size), ("1.2 save_building", _report_contact),
              ("2.2 get_open_queue", _report_plan), ("3.1 write concern", _report_concerns),
              ("4.1 audit_data_quality", _report_audit), ("4.2 get_building_report", _report_report)]
    for section, report in checks:
        try:
            report(make_db, path)
        except Exception as error:  # a method that is not written yet: report it and go on
            _could_not_run(section, error)
        finally:
            make_db(DB_NAME).reset_database()


def _mark(result: dict) -> str:
    return "OK" if result["ok"] else "FAILS"


def _report_size(make_db: Callable, path: str) -> None:
    size = ticket_size(make_db, path)
    log.info("[%s] 1.4 add_update: the ticket's document has %d bytes, %d after %d updates and %d after %d "
             "(it must not grow with the number of updates); all updates retrievable: %s.", _mark(size),
             size["sizes"][0], size["sizes"][1], size["updates"][0], size["sizes"][2], size["updates"][1],
             size["all_kept"])


def _report_contact(make_db: Callable, path: str) -> None:
    contact = contact_change(make_db, path)
    log.info("[%s] 1.2 save_building: a change of contact wrote %d document(s) for a building with 1 ticket and %d "
             "for one with 200 (they must be equal); a repeated call left every collection's size unchanged: %s; "
             "opened_contact_name kept the old contact while building shows the new one: %s.", _mark(contact),
             contact["written"][1], contact["written"][200], contact["repeat_adds_nothing"], contact["snapshot"])


def _report_plan(make_db: Callable, path: str) -> None:
    plan = queue_plan(make_db, path)
    if "reason" in plan:
        log.info("[FAILS] 2.2 get_open_queue: %s.", plan["reason"])
        return
    log.info("[%s] 2.2 get_open_queue: plan %s; sort stage: %s; collection scan: %s; index entries examined: %s "
             "and documents examined: %s, for %d open tickets of the building (at most %d each); MongoDB applies "
             "the limit: %s.", _mark(plan), " <- ".join(plan["stages"]), plan["sort_stage"],
             plan["collection_scan"], plan["keys_examined"], plan["docs_examined"], plan["open_tickets"],
             plan["open_tickets"], plan["limit_in_mongodb"])


def _report_concerns(make_db: Callable, path: str) -> None:
    concerns = write_concerns(make_db, path)
    for name, levels in concerns["seen"].items():
        log.info("[%s] 3.1 write concern of %s: w = %s (%r expected).",
                 "OK" if levels and all(level == concerns["expected"][name] for level in levels) else "FAILS",
                 name, levels if levels else "no write seen", concerns["expected"][name])


def _report_audit(make_db: Callable, path: str) -> None:
    audit = audit_cost(make_db, path)
    log.info("[%s] 4.1 audit_data_quality: %d bytes came back to Python, %d after %d valid tickets were added "
             "(it must not grow).", _mark(audit), audit["bytes"][0], audit["bytes"][1], audit["added"])


def _report_report(make_db: Callable, path: str) -> None:
    report = report_cost(make_db, path)
    log.info("[%s] 4.2 get_building_report: %d bytes came back, %d after %d tickets were added (it must not grow); "
             "%d queries, %d after %d buildings were added (it must not grow).", _mark(report), report["bytes"][0],
             report["bytes"][1], report["added"][0], report["queries"][0], report["queries"][1], report["added"][1])


if __name__ == "__main__":
    main()

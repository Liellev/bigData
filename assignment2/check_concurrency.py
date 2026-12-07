"""Two staff members at once: run three changes of Part 3 in two threads at the same moment, on your hw2.py.

Run it next to hw2.py, with MongoDB running:
    python check_concurrency.py
It uses its own database, hw2_check_concurrency, and deletes it at the end. Nothing here is submitted.

How the race is produced: the two threads start together, and after every read that a thread sends to MongoDB
(find, aggregate, count, distinct), the script pauses that thread for PAUSE_SECONDS. So if a method first reads a
value and then writes a value computed from it, both threads read before either one writes, every time.
"""
import logging
import threading
import time
from datetime import datetime
from typing import Callable, List

from pymongo import monitoring

PAUSE_SECONDS = 0.5
READ_COMMANDS = {"find", "aggregate", "count", "distinct"}
DB_NAME = "hw2_check_concurrency"
RACE_TICKET = "T-RACE"

log = logging.getLogger("check_concurrency")


class _PauseAfterReads(monitoring.CommandListener):
    """Pauses a racing thread after each of its reads; PyMongo calls succeeded() in the thread that sent the read."""

    def __init__(self) -> None:
        self.racing = threading.local()

    def started(self, event) -> None:
        pass

    def succeeded(self, event) -> None:
        if getattr(self.racing, "on", False) and event.command_name in READ_COMMANDS:
            time.sleep(PAUSE_SECONDS)

    def failed(self, event) -> None:
        pass


_LISTENER = _PauseAfterReads()
monitoring.register(_LISTENER)  # applies to every MongoClient created after this line


def at_once(calls: List[Callable]) -> list:
    """Run each call in its own thread, all starting together; return their results (an exception counts as one)."""
    barrier = threading.Barrier(len(calls))
    results: list = [None] * len(calls)

    def run(i: int, call: Callable) -> None:
        _LISTENER.racing.on = True
        try:
            barrier.wait()
            results[i] = call()
        except Exception as error:  # reported to the caller, not raised in the thread
            results[i] = error
        finally:
            _LISTENER.racing.on = False

    threads = [threading.Thread(target=run, args=(i, call)) for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def _two_staff(make_db: Callable, data_path: str):
    """Two TicketDB objects, each with its own client, on one freshly set-up database."""
    first, second = make_db(DB_NAME), make_db(DB_NAME)
    first.setup(data_path)
    return first, second


def views_at_once(make_db: Callable, data_path: str) -> dict:
    first, second = _two_staff(make_db, data_path)
    try:
        before = first.get_ticket("T-1001")["view_count"]
        results = at_once([lambda: first.record_view("T-1001"), lambda: second.record_view("T-1001")])
        added = first.get_ticket("T-1001")["view_count"] - before
        return {"ok": added == 2, "added": added, "results": results}
    finally:
        first.reset_database()


def closes_at_once(make_db: Callable, data_path: str) -> dict:
    first, second = _two_staff(make_db, data_path)
    times = [datetime(2026, 10, 5, 9, 0), datetime(2026, 10, 5, 9, 1)]
    try:
        results = at_once([lambda: first.close_ticket("T-1002", times[0]),
                           lambda: second.close_ticket("T-1002", times[1])])
        ticket = first.get_ticket("T-1002")
        winners = [i for i, result in enumerate(results) if result is True]
        ok = (len(winners) == 1 and results.count(False) == 1 and ticket["status"] == "closed"
              and ticket["closed_at"] == times[winners[0]])
        return {"ok": ok, "results": results, "closed_at": ticket["closed_at"]}
    finally:
        first.reset_database()


def marks_at_once(make_db: Callable, data_path: str) -> dict:
    first, second = _two_staff(make_db, data_path)
    try:
        first.open_ticket(RACE_TICKET, "B-ENG", "Two staff members, one checklist", 3, datetime(2026, 10, 5, 8, 0),
                          checklist=[{"item": "Check the socket", "done": False},
                                     {"item": "Replace the fuse", "done": False}])
        results = at_once([lambda: first.mark_item_done(RACE_TICKET, 0),
                           lambda: second.mark_item_done(RACE_TICKET, 1)])
        done = [entry["done"] for entry in first.get_ticket(RACE_TICKET)["checklist"]]
        return {"ok": done == [True, True], "done": done, "results": results}
    finally:
        first.reset_database()


def _errors(results: list) -> str:
    errors = [repr(r) for r in results if isinstance(r, Exception)]
    return " Errors: %s." % "; ".join(errors) if errors else ""


def main() -> None:
    import hw2  # the hw2.py next to this script

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    make_db = lambda name: hw2.TicketDB(db_name=name)  # noqa: E731
    for section, report in (("3.3 record_view", _report_views), ("3.2 close_ticket", _report_closes),
                            ("3.4 mark_item_done", _report_marks)):
        try:
            report(make_db, hw2.DEFAULT_DATA)
        except Exception as error:  # a method that is not written yet: report it and go on
            log.info("[FAILS] %s: the check could not run: %s: %s", section, type(error).__name__, error)
        finally:
            make_db(DB_NAME).reset_database()


def _report_views(make_db: Callable, path: str) -> None:
    views = views_at_once(make_db, path)
    log.info("[%s] 3.3 record_view: two views at the same moment added %s to view_count (2 expected).%s",
             "OK" if views["ok"] else "FAILS", views["added"], _errors(views["results"]))


def _report_closes(make_db: Callable, path: str) -> None:
    closes = closes_at_once(make_db, path)
    log.info("[%s] 3.2 close_ticket: two closes of one open ticket at the same moment returned %s "
             "(exactly one True expected; closed_at must be that request's time).%s",
             "OK" if closes["ok"] else "FAILS", closes["results"], _errors(closes["results"]))


def _report_marks(make_db: Callable, path: str) -> None:
    marks = marks_at_once(make_db, path)
    log.info("[%s] 3.4 mark_item_done: items 0 and 1 marked at the same moment; done is now %s "
             "([True, True] expected).%s", "OK" if marks["ok"] else "FAILS", marks["done"], _errors(marks["results"]))


if __name__ == "__main__":
    main()

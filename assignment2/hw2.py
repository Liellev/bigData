import json
import os
from datetime import datetime
from typing import List, Optional

import pymongo
from bson import json_util

MONGO_URI = os.environ.get("HW2_MONGO_URI", "mongodb://localhost:27017/")
DB_NAME = os.environ.get("HW2_DB", "hw2_tickets")
DEFAULT_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_data.json")

STATUSES = ("open", "closed")
PRIORITIES = (1, 2, 3, 4)
REQUIRED_FIELDS = ("ticket_id", "building_id", "title", "status", "priority", "opened_at")
MAX_CHECKLIST_ITEMS = 20


class InvalidTicket(ValueError):
    pass


class TicketNotFound(Exception):
    pass


def parse_datetime(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")


class TicketDB:

    def __init__(self, uri: Optional[str] = None, db_name: Optional[str] = None) -> None:
        self.client = pymongo.MongoClient(uri or MONGO_URI, serverSelectionTimeoutMS=5000)
        self.db_name = db_name or DB_NAME
        if not self.db_name.startswith("hw2_"):
            raise RuntimeError("Refusing to use database %r: the name must start with 'hw2_'." % self.db_name)
        self.db = self.client[self.db_name]
        self.tickets = self.db["tickets"]

    # ------------------------------------------------------------------ Part 2: rules and indexes
    
    def init_schema_and_indexes(self) -> None:
        # Schema validation
        validator = {
            "$jsonSchema": {
                "bsonType": "object",
                "required": list(REQUIRED_FIELDS),
                "properties": {
                    "ticket_id": {
                        "bsonType": "string",
                        "minLength": 1
                    },
                    "building_id": {
                        "bsonType": "string",
                        "minLength": 1
                    },
                    "title": {
                        "bsonType": "string",
                        "minLength": 1
                    },
                    "status": {
                        "bsonType": "string",
                        "enum": list(STATUSES)
                    },
                    "priority": {
                        "bsonType": ["int", "long"],
                        "minimum": min(PRIORITIES),
                        "maximum": max(PRIORITIES)
                    },
                    "opened_at": {
                        "bsonType": "date"
                    }
                }
            }
        }

        self.db.command(
            "collMod",
            "tickets",
            validator=validator,
            validationLevel="moderate",
            validationAction="error"
        )

        # Unique indexes
        tickets = self.db["tickets"]

        tickets.create_index(
            "ticket_id",
            unique=True,
            name="idx_ticket_id"
        )

        tickets.create_index(
            "external_case_id",
            unique=True,
            sparse=True,
            name="idx_external_case"
        )


        # Partial compound index for the open ticket queue
        tickets.create_index(
            [
                ("building_id", 1),
                ("priority", 1),
                ("opened_at", 1),
                ("ticket_id", 1)
            ],
            partialFilterExpression={"status": "open"},
            name="idx_open_queue"
        )




    # ------------------------------------------------------------------ Part 1: the layout
    def load_data(self, path: str = DEFAULT_DATA) -> dict:
         with open(path, encoding="utf-8") as f:
            data = json.load(f)
            buildings = data.get("buildings", [])
            tickets = data.get("tickets", [])
            updates = data.get("updates", [])
            for building in data["buildings"]:
                self.db["buildings"].update_one(
                    {"building_id": building["building_id"]},
                    {"$set": building},
                    upsert=True
                )
            for ticket in data["tickets"]:
                ticket["opened_at"] = parse_datetime(
                    ticket["opened_at"]
                )  
                if "closed_at" in ticket:
                    ticket["closed_at"] = parse_datetime(ticket["closed_at"])
                self.db["tickets"].update_one(
                    {"ticket_id": ticket["ticket_id"]},
                    {"$set": ticket},
                    upsert=True
                )
            for update in updates:
                update["at"] = parse_datetime(update["at"])

                self.db["updates"].update_one(
                    {"update_id": update["update_id"]},
                    {"$set": update},
                        upsert=True
                    )
            return {"buildings": len(buildings),
                 "tickets": len(tickets),
                   "updates": len(updates)
                }
         
                
    def save_building(self, building_id: str, name: str, contact_name: str, phone: str, email: str) -> None:
        # TODO
        pass

    def open_ticket(self, ticket_id: str, building_id: str, title: str, priority: int,
                    opened_at: datetime, checklist: Optional[List[dict]] = None,
                    external_case_id: Optional[str] = None) -> str:
        # TODO
        pass

    def add_update(self, ticket_id: str, at: datetime, author: str, note: str) -> None:
        # TODO
        pass

    def get_ticket(self, ticket_id: Optional[str] = None, *, external_case_id: Optional[str] = None,
                   history_limit: int = 0) -> dict:
        # TODO
        pass
        
    def get_open_queue(self, building_id: str,
                    limit: Optional[int] = None) -> List[dict]:

        if limit is not None and limit < 1:
            raise ValueError("limit must be at least 1")

        query = {
            "building_id": building_id,
            "status": "open"
        }

        projection = {
            "_id": 0,
            "ticket_id": 1,
            "title": 1,
            "priority": 1,
            "opened_at": 1
        }

        cursor = self.tickets.find(query, projection).sort([
            ("priority", 1),
            ("opened_at", 1),
            ("ticket_id", 1)
        ]).hint("idx_open_queue")

        if limit is not None:
            cursor = cursor.limit(limit)

        return list(cursor)


    # ------------------------------------------------------------------ Part 3: writes under failure and concurrency
    def close_ticket(self, ticket_id: str, closed_at: datetime) -> bool:
        # TODO
        pass

    def record_view(self, ticket_id: str) -> None:
        # TODO
        pass

    def mark_item_done(self, ticket_id: str, index: int) -> None:
        # TODO
        pass

    # ------------------------------------------------------------------ Part 4: questions over all tickets
    

    def audit_data_quality(self) -> dict:
        queries = {
            "missing_field": {
                "$or": [
                    {field: {"$exists": False}}
                    for field in REQUIRED_FIELDS
                ]
            },

            "bad_priority": {
                "priority": {"$exists": True},
                "$or": [
                    {
                        "priority": {
                            "$not": {"$type": ["int", "long"]}
                        }
                    },
                    {
                        "priority": {
                            "$nin": list(PRIORITIES)
                        }
                    }
                ]
            },

            "bad_status": {
                "status": {
                    "$exists": True,
                    "$nin": list(STATUSES)
                }
            },

            "bad_opened_at": {
                "opened_at": {
                    "$exists": True,
                    "$not": {"$type": "date"}
                }
            }
        }

        result = {}

        for category, query in queries.items():
            cursor = self.tickets.find(
                query,
                {"_id": 0, "ticket_id": 1}
            ).sort("ticket_id", 1)

            result[category] = [
                doc["ticket_id"] for doc in cursor
            ]

        return result



    def get_building_report(self) -> List[dict]:
        pipeline = [
            {
                "$lookup": {
                    "from": "tickets",
                    "localField": "building_id",
                    "foreignField": "building_id",
                    "pipeline": [
                        {
                            "$group": {
                                "_id": None,

                                "open": {
                                    "$sum": {
                                        "$cond": [
                                            {"$eq": ["$status", "open"]},
                                            1,
                                            0
                                        ]
                                    }
                                },

                                "closed": {
                                    "$sum": {
                                        "$cond": [
                                            {"$eq": ["$status", "closed"]},
                                            1,
                                            0
                                        ]
                                    }
                                },

                                "urgent_open": {
                                    "$sum": {
                                        "$cond": [
                                            {
                                                "$and": [
                                                    {"$eq": ["$status", "open"]},
                                                    {"$eq": ["$priority", 1]}
                                                ]
                                            },
                                            1,
                                            0
                                        ]
                                    }
                                }
                            }
                        }
                    ],
                    "as": "counts"
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "building_id": 1,
                    "name": 1,

                    "open": {
                        "$ifNull": [
                            {"$arrayElemAt": ["$counts.open", 0]},
                            0
                        ]
                    },

                    "closed": {
                        "$ifNull": [
                            {"$arrayElemAt": ["$counts.closed", 0]},
                            0
                        ]
                    },

                    "urgent_open": {
                        "$ifNull": [
                            {"$arrayElemAt": ["$counts.urgent_open", 0]},
                            0
                        ]
                    }
                }
            },
            {
                "$sort": {"building_id": 1}
            }
        ]

        return list(self.db["buildings"].aggregate(pipeline))


    # ------------------------------------------------------------------ supplied: do not change
    def reset_database(self) -> None:
        self.client.drop_database(self.db_name)

    def _prepare_legacy_tickets(self, path: str) -> None:
        self.db.create_collection("tickets")
        with open(path, encoding="utf-8") as f:
            data = json_util.loads(f.read())
        legacy = data.get("legacy_tickets", [])
        if legacy:
            self.tickets.insert_many(legacy)

    def setup(self, path: str = DEFAULT_DATA) -> None:
        self.reset_database()
        self._prepare_legacy_tickets(path)
        self.init_schema_and_indexes()
        self.load_data(path)


if __name__ == "__main__":

    db = TicketDB()
    db.setup()

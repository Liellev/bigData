import json
import os
from datetime import datetime
from typing import List, Optional
from pymongo.write_concern import WriteConcern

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
         
    def save_building(self, building_id: str, name: str,
                  contact_name: str, phone: str, email: str) -> None:

        building = {
            "building_id": building_id,
            "name": name,
            "contact": {
                "name": contact_name,
                "phone": phone,
                "email": email
            }
        }

        collection = self.db["buildings"].with_options(
            write_concern=WriteConcern(w="majority")
        )

        collection.update_one(
            {"building_id": building_id},
            {"$set": building},
            upsert=True
        )

   
    def open_ticket(self, ticket_id: str, building_id: str, title: str, priority: int,
                    opened_at: datetime, checklist: Optional[List[dict]] = None,
                    external_case_id: Optional[str] = None) -> str:

        errors = []

        # Validate ticket_id
        if not isinstance(ticket_id, str) or not ticket_id.strip():
            errors.append("Invalid ticket_id")

        # Validate building_id
        building = None

        if isinstance(building_id, str):
            building = self.db["buildings"].find_one(
                {"building_id": building_id}
            )

        if building is None:
            errors.append("Invalid building_id")

        # Validate title
        if not isinstance(title, str) or not title.strip():
            errors.append("Invalid title")

        # Validate priority
        if type(priority) is not int or priority not in PRIORITIES:
            errors.append("Invalid priority")

        # Validate opened_at
        if not isinstance(opened_at, datetime):
            errors.append("Invalid opened_at")

        # Validate checklist
        if checklist is not None:
            if not isinstance(checklist, list):
                errors.append("Invalid checklist")

            elif len(checklist) > MAX_CHECKLIST_ITEMS:
                errors.append("Invalid checklist")

            else:
                for entry in checklist:
                    if (
                        not isinstance(entry, dict)
                        or set(entry.keys()) != {"item", "done"}
                        or not isinstance(entry["item"], str)
                        or not entry["item"].strip()
                        or not isinstance(entry["done"], bool)
                    ):
                        errors.append("Invalid checklist")
                        break

        # Validate external_case_id
        if external_case_id is not None:
            if (
                not isinstance(external_case_id, str)
                or not external_case_id.strip()
            ):
                errors.append("Invalid external_case_id")

        # Raise all validation errors
        if errors:
            raise InvalidTicket(", ".join(errors))

        # Build the ticket document
        ticket = {
            "ticket_id": ticket_id,
            "building_id": building_id,
            "title": title,
            "priority": priority,
            "status": "open",
            "opened_at": opened_at,
            "checklist": checklist if checklist is not None else [],
            "opened_contact_name": building["contact"]["name"]
        }

        # Add optional external case
        if external_case_id is not None:
            ticket["external_case_id"] = external_case_id

        # Insert with majority write concern
        collection = self.db["tickets"].with_options(
            write_concern=WriteConcern(w="majority")
        )

        collection.insert_one(ticket)

        return ticket_id
    
    def add_update(self, ticket_id: str, at: datetime, author: str, note: str) -> None:
         # 1. Check if ticket exists & raise TicketNotFound if not
        if not self.tickets.find_one({"ticket_id": ticket_id}):
            raise TicketNotFound(f"Ticket with ID {ticket_id} not found.")
         
        # 2. Build the update document
        update = {
                "ticket_id": ticket_id,
                "at": at,
                "author": author,
                "note": note
            }
        # 3. Set majority write concern
        collection = self.db["updates"].with_options(
        write_concern=WriteConcern(w="majority")
    )
            # 4. Insert the update
        collection.insert_one(update)   

    def get_ticket(self, ticket_id: Optional[str] = None, *, external_case_id: Optional[str] = None,
                   history_limit: int = 0) -> dict:

        # 1. Validate arguments
        if (ticket_id is None) == (external_case_id is None):
            raise ValueError("Exactly one identifier must be provided")

        if history_limit < 0:
            raise ValueError("history_limit must be non-negative")

        # 2. Query the ticket
        if ticket_id is not None:
            query = {"ticket_id": ticket_id}
        else:
            query = {"external_case_id": external_case_id}

        ticket = self.tickets.find_one(query)
        if not ticket:
            raise TicketNotFound(f"Ticket with ID {ticket_id or external_case_id} not found.")

        # Query building information
        building = self.db["buildings"].find_one( 
            {"building_id": ticket["building_id"]},
            {   "_id": 0,
                "building_id": 1,
                "name": 1,
                "contact.name": 1,
                "contact.phone": 1,
                "contact.email": 1}
                )

        # Build result dictionary
        result = {
            "ticket_id": ticket["ticket_id"],
            "building_id": ticket["building_id"],
            "building": building,
            "title": ticket["title"],
            "status": ticket["status"],
            "priority": ticket["priority"],
            "opened_at": ticket["opened_at"],
            "closed_at": ticket.get("closed_at"),
            "checklist": [
             {"item": entry["item"], "done": entry["done"]}
                for entry in ticket.get("checklist", [])
            ],
            "opened_contact_name": ticket.get("opened_contact_name"),
            "external_case_id": ticket.get("external_case_id"),
            "view_count": ticket.get("view_count", 0)
        }   

        # Query updates if history_limit > 0
        if history_limit > 0:
            updates_cursor = self.db["updates"].find(       
                {"ticket_id": ticket["ticket_id"]},
                {"_id": 0, "at": 1, "author": 1, "note": 1},
             sort=[("at", pymongo.DESCENDING)],
                limit=history_limit
            )   
            result["history"] = list(updates_cursor)

        return result            


    # ------------------------------------------------------------------ Part 3: writes under failure and concurrency
    def close_ticket(self, ticket_id: str, closed_at: datetime) -> bool:
        collection = self.db["tickets"].with_options(
            write_concern=WriteConcern(w="majority")
        )

        # atomic update
        result = collection.update_one(
            {"ticket_id": ticket_id, "status": "open"},
            {"$set": {"status": "closed", "closed_at": closed_at}}
        )

        # Ticket was successfully closed
        if result.matched_count == 1:
            return True

        # Ticket was already closed or does not exist
        if collection.find_one({"ticket_id": ticket_id}) is None:
            raise TicketNotFound(f"Ticket with ID {ticket_id} not found.")
        # if ticket exists but was not open, return False
        return False
        

    def record_view(self, ticket_id: str) -> None:
        # set majority write concern
        collection = self.db["tickets"].with_options(
            write_concern=WriteConcern(w=1)
        )

        # atomic increment of view_count
        result = collection.update_one(
            {"ticket_id": ticket_id},
            {"$inc": {"view_count": 1}}
        )

        # Ticket does not exist
        if result.matched_count == 0:
            raise TicketNotFound(f"Ticket with ID {ticket_id} not found.")

    def mark_item_done(self, ticket_id: str, index: int) -> None:
        # set majority write concern
        collection = self.db["tickets"].with_options(
            write_concern=WriteConcern(w="majority")
        )

          # Atomic update of checklist item
        if index >= 0:
            result = collection.update_one(
                {
                    "ticket_id": ticket_id,
                    f"checklist.{index}": {"$exists": True}
                },
                {"$set": {f"checklist.{index}.done": True}}
            )

            if result.matched_count == 1:
                return

          # Check if ticket exists
        if collection.find_one({"ticket_id": ticket_id}) is None:
            raise TicketNotFound(
                f"Ticket with ID {ticket_id} not found."
            )

        # Invalid index
        raise IndexError(f"Checklist index {index} is out of bounds.")  

       
        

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

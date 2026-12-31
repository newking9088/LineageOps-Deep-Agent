import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import fields
from datetime import date
from pathlib import Path

from lineageops.domain import Records
from lineageops.generate import generate
from lineageops.planning import alternate_options, plan, planned_supply
from mcp_servers.common import SERVERS, open_desks
from mcp_servers.database import GRANTS, columns, connect, create, read, scenario

DAY = date(2027, 4, 26)
SCENARIO = generate(1, "dev")
TABLES = {f.name: columns(f.type.__args__[0]) for f in fields(Records)}


class DatabaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.path = Path(folder.name) / "company.sqlite3"
        create(cls.path, SCENARIO.records)


class PermissionTests(DatabaseCase):
    def test_each_server_reads_only_the_columns_it_was_granted(self):
        self.assertEqual(set(GRANTS), set(SERVERS))
        for server, granted in GRANTS.items():
            with closing(connect(self.path, server)) as db:
                for table, names in TABLES.items():
                    allowed = columns(granted[table]) if table in granted else []
                    for name in names:
                        with self.subTest(server=server, column=f"{table}.{name}"):
                            query = f"SELECT {name} FROM {table}"
                            if name in allowed:
                                db.execute(query).fetchone()
                            else:
                                with self.assertRaises(sqlite3.DatabaseError):
                                    db.execute(query)

    def test_what_matters_most_is_not_granted(self):
        for server in ("planning", "engineering"):
            with closing(connect(self.path, server)) as db:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute("SELECT text FROM messages")
        self.assertNotIn("alternates", GRANTS["planning"])
        self.assertNotIn("stock", GRANTS["messages"])

    def test_no_server_can_write_or_open_another_file(self):
        for server in GRANTS:
            with closing(connect(self.path, server)) as db:
                for statement in (
                    "DELETE FROM orders",
                    "UPDATE orders SET quantity = 0",
                    "INSERT INTO orders (order_id) VALUES ('X')",
                    "DROP TABLE orders",
                    "CREATE TABLE copied (x)",
                    "ATTACH DATABASE ':memory:' AS other",
                    "PRAGMA writable_schema = 1",
                ):
                    with self.subTest(server=server, statement=statement):
                        with self.assertRaises(sqlite3.DatabaseError):
                            db.execute(statement)

    def test_the_file_is_opened_read_only_as_well(self):
        with closing(connect(self.path, "planning")) as db:
            db.set_authorizer(None)
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                db.execute("DELETE FROM orders")

    def test_the_answer_key_is_not_in_the_database(self):
        with closing(sqlite3.connect(self.path)) as db:
            found = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            self.assertEqual({name for (name,) in found}, set(TABLES))


class ContentTests(DatabaseCase):
    def test_what_is_read_equals_what_was_generated(self):
        for server, granted in GRANTS.items():
            found = read(self.path, server)
            for table, row in granted.items():
                with self.subTest(server=server, table=table):
                    expected = [
                        tuple(getattr(x, name) for name in columns(row))
                        for x in getattr(SCENARIO.records, table)
                    ]
                    actual = [
                        tuple(getattr(x, name) for name in columns(row))
                        for x in found[table]
                    ]
                    self.assertTrue(expected)
                    self.assertEqual(actual, expected)
                    self.assertIsInstance(found[table][0], row)

    def test_partial_data_gives_the_same_plan_and_alternates(self):
        desks = open_desks(self.path, DAY)
        known = SCENARIO.records.as_of(DAY)
        full = plan(known, planned_supply(known, DAY))
        for name in ("planning", "engineering"):
            self.assertEqual(desks[name].plan.lines, full.lines)
        for line in full.shortages():
            offers = desks["engineering"].alternates(
                line.unit, line.operation_id, line.part_number
            )["approved_for_this_unit"]
            self.assertEqual(
                [x["part_number"] for x in offers],
                [x.part_number for x in alternate_options(known, line)],
            )

    def test_a_scenario_is_written_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = scenario(1, Path(folder))
            written = path.stat().st_mtime_ns
            self.assertEqual(scenario(1, Path(folder)), path)
            self.assertEqual(path.stat().st_mtime_ns, written)
            self.assertEqual(list(Path(folder).iterdir()), [path])


if __name__ == "__main__":
    unittest.main()

"""Talks to the app's Postgres database.

Three jobs:
  1. save_backup / restore_backup: put the database back exactly as it was,
     so every test starts from the same clean state.
  2. take_snapshot: read every row of every table, so two states can be
     compared.
  3. Compare two snapshots and describe the difference in plain words.
"""

from __future__ import annotations

from collections import Counter

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

# The backup copies live in their own corner of the database so they never
# mix with the app's tables.
BACKUP_SCHEMA = "_twicecheck"

# A snapshot is: table name -> list of rows, each row a dict of text values.
Snapshot = dict[str, list[dict[str, str]]]


class DatabaseError(Exception):
    pass


class Database:
    def __init__(self, url: str, schema: str = "public"):
        self.url = url
        self.schema = schema
        self._sequences: list[tuple[str, int | None, int]] = []

    def _connect(self):
        try:
            return psycopg.connect(self.url, autocommit=False)
        except psycopg.OperationalError as error:
            raise DatabaseError(f"Could not connect to the database: {error}")

    def table_names(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = %s "
                "ORDER BY tablename",
                (self.schema,),
            ).fetchall()
        return [row[0] for row in rows]

    # ------------------------------------------------------------------
    # Backup and restore
    # ------------------------------------------------------------------

    def save_backup(self):
        """Copy every table aside, and remember where each counter stands."""
        tables = self.table_names()
        if not tables:
            raise DatabaseError(
                f"No tables found in schema '{self.schema}'. "
                "Is the app started and are its tables created?"
            )
        backup = sql.Identifier(BACKUP_SCHEMA)
        with self._connect() as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(backup))
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(backup))
            for table in tables:
                conn.execute(
                    sql.SQL("CREATE TABLE {}.{} AS TABLE {}.{}").format(
                        backup,
                        sql.Identifier(table),
                        sql.Identifier(self.schema),
                        sql.Identifier(table),
                    )
                )
            # Counters (sequences) hand out the next ID number. Remember them
            # so IDs start from the same number in every test.
            self._sequences = conn.execute(
                "SELECT sequencename, last_value, start_value "
                "FROM pg_sequences WHERE schemaname = %s",
                (self.schema,),
            ).fetchall()

    def restore_backup(self):
        """Put every table and counter back to how save_backup found them."""
        tables = self.table_names()
        if not tables:
            return  # nothing was backed up, so there is nothing to put back
        backup = sql.Identifier(BACKUP_SCHEMA)
        schema = sql.Identifier(self.schema)
        try:
            with self._connect() as conn:
                # Switch off cross-table rule checks while we refill tables,
                # so the order we refill them in does not matter.
                conn.execute("SET LOCAL session_replication_role = replica")
                conn.execute(
                    sql.SQL("TRUNCATE {}").format(
                        sql.SQL(", ").join(
                            sql.SQL("{}.{}").format(schema, sql.Identifier(t))
                            for t in tables
                        )
                    )
                )
                for table in tables:
                    conn.execute(
                        sql.SQL(
                            "INSERT INTO {}.{} OVERRIDING SYSTEM VALUE "
                            "SELECT * FROM {}.{}"
                        ).format(
                            schema,
                            sql.Identifier(table),
                            backup,
                            sql.Identifier(table),
                        )
                    )
                for name, last_value, start_value in self._sequences:
                    full_name = f'"{self.schema}"."{name}"'
                    if last_value is None:
                        # The counter was never used: next ID is the first one.
                        conn.execute(
                            "SELECT setval(%s, %s, false)", (full_name, start_value)
                        )
                    else:
                        conn.execute(
                            "SELECT setval(%s, %s, true)", (full_name, last_value)
                        )
        except psycopg.errors.InsufficientPrivilege:
            raise DatabaseError(
                "The database user is not allowed to reset the tables. "
                "twicecheck needs a superuser on the test database "
                "(the default user in the official Postgres Docker image is one)."
            )

    def drop_backup(self):
        with self._connect() as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(BACKUP_SCHEMA)
                )
            )

    # ------------------------------------------------------------------
    # Snapshots
    # ------------------------------------------------------------------

    def auto_numbered_columns(self) -> dict[str, set[str]]:
        """Columns the database numbers by itself (1, 2, 3, ...), per table.

        Their values depend on which request happened to arrive first, and a
        failed insert still uses up a number. So a different number is not a
        bug by itself, and these columns are left out of comparisons. Columns
        that point at such a column in another table are left out too.
        """
        found: dict[str, set[str]] = {}
        try:
            with self._connect() as conn:
                numbered = conn.execute(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND (column_default LIKE 'nextval(%%' "
                    "OR is_identity = 'YES')",
                    (self.schema,),
                ).fetchall()
                links = conn.execute(
                    "SELECT kcu.table_name, kcu.column_name, "
                    "       ccu.table_name, ccu.column_name "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage kcu "
                    "  ON tc.constraint_name = kcu.constraint_name "
                    " AND tc.table_schema = kcu.table_schema "
                    "JOIN information_schema.constraint_column_usage ccu "
                    "  ON tc.constraint_name = ccu.constraint_name "
                    " AND tc.table_schema = ccu.table_schema "
                    "WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = %s",
                    (self.schema,),
                ).fetchall()
        except psycopg.Error as error:
            raise DatabaseError(f"Could not read the table layout: {error}")

        for table, column in numbered:
            found.setdefault(table, set()).add(column)
        for table, column, target_table, target_column in links:
            if target_column in found.get(target_table, set()):
                found.setdefault(table, set()).add(column)
        return found

    def take_snapshot(self) -> Snapshot:
        """Read every row of every table. All values are turned into text."""
        snapshot: Snapshot = {}
        with self._connect() as conn:
            conn.row_factory = dict_row
            for table in self.table_names():
                rows = conn.execute(
                    sql.SQL("SELECT * FROM {}.{}").format(
                        sql.Identifier(self.schema), sql.Identifier(table)
                    )
                ).fetchall()
                snapshot[table] = [
                    {column: str(value) for column, value in row.items()}
                    for row in rows
                ]
        return snapshot


# ----------------------------------------------------------------------
# Comparing snapshots
# ----------------------------------------------------------------------


def find_changing_columns(first: Snapshot, second: Snapshot) -> dict[str, set[str]]:
    """Find columns whose values differ between two identical normal runs.

    Things like "created at" times or random IDs are different on every
    run, even when nothing is wrong. We must ignore those columns, or
    every test would look like a bug.

    Raises DatabaseError if the two runs differ in a way that cannot be
    ignored (a different number of rows), because then the app's normal
    behaviour is not stable enough to judge.
    """
    changing: dict[str, set[str]] = {}
    for table in first:
        rows_a, rows_b = first[table], second.get(table, [])
        if len(rows_a) != len(rows_b):
            raise DatabaseError(
                f"Two identical normal runs left a different number of rows "
                f"in '{table}' ({len(rows_a)} and {len(rows_b)}). "
                "The app's normal result is not stable, so this cannot be judged."
            )
        columns = rows_a[0].keys() if rows_a else []
        for column in columns:
            values_a = Counter(row[column] for row in rows_a)
            values_b = Counter(row[column] for row in rows_b)
            if values_a != values_b:
                changing.setdefault(table, set()).add(column)
    return changing


def merge_ignored(*groups: dict[str, set[str]]) -> dict[str, set[str]]:
    """Combine several 'columns to ignore' lists into one."""
    merged: dict[str, set[str]] = {}
    for group in groups:
        for table, columns in group.items():
            merged.setdefault(table, set()).update(columns)
    return merged


def _stable_rows(rows: list[dict], ignore: set[str]) -> Counter:
    """Count each distinct row, leaving out the columns we must ignore."""
    return Counter(
        tuple(sorted((c, v) for c, v in row.items() if c not in ignore))
        for row in rows
    )


def describe_difference(
    expected: Snapshot, actual: Snapshot, ignore: dict[str, set[str]]
) -> list[str]:
    """Compare two states. Returns plain sentences, one per table that differs.

    An empty list means the two states are the same.
    """
    problems = []
    for table in sorted(expected):
        skip = ignore.get(table, set())
        want = _stable_rows(expected[table], skip)
        got = _stable_rows(actual.get(table, []), skip)
        if want == got:
            continue

        want_count = sum(want.values())
        got_count = sum(got.values())
        if want_count != got_count:
            problems.append(
                f"table '{table}': expected {want_count} row(s), found {got_count}"
            )
        else:
            problems.append(f"table '{table}': same number of rows, different values")

        missing = list((want - got).elements())[:2]
        extra = list((got - want).elements())[:2]
        for row in missing:
            problems.append(f"    expected row: {dict(row)}")
        for row in extra:
            problems.append(f"    found row:    {dict(row)}")
    return problems

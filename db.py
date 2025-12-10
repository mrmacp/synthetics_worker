"""Reusable database helpers for the worker service."""

import json
import os
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any

import mysql.connector
from dotenv import load_dotenv

load_dotenv()

MYSQL_CONFIG: dict[str, Any] = {
    "host": os.getenv("MYSQL_HOST", "localhost"),
    "user": os.getenv("MYSQL_USER"),
    "password": os.getenv("MYSQL_PASSWORD"),
}
MAIN_DB_NAME = os.getenv("MYSQL_MAIN_DB", "main")
WORLD_DB_NAME = os.getenv("MYSQL_WORLD_DB", MAIN_DB_NAME)


def _connect(database: str):
    return mysql.connector.connect(database=database, **MYSQL_CONFIG)


@contextmanager
def get_conn():
    """Yield a MySQL connection to the main database."""
    conn = _connect(MAIN_DB_NAME)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def get_world_conn():
    """Yield a MySQL connection to the shared world database."""
    conn = _connect(WORLD_DB_NAME)
    try:
        yield conn
    finally:
        conn.close()


def claim_sim(*, worker_id: str, sim_type: str | None = None):
    """Claim a single queued simulation for the given worker."""
    with get_conn() as conn:
        conn.start_transaction()
        cursor = conn.cursor(dictionary=True)

        query = """
            SELECT *
            FROM simulation
            WHERE status = %s
        """
        params: list[object] = ["queued"]
        if sim_type:
            query += " AND type = %s"
            params.append(sim_type)

        query += """
            ORDER BY created
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        """

        cursor.execute(query, tuple(params))
        job = cursor.fetchone()
        if not job:
            conn.commit()
            return None

        cursor.execute(
            """
                UPDATE simulation
                SET status = 'processing',
                    worker = %s,
                    started = UNIX_TIMESTAMP(),
                    heartbeat = UNIX_TIMESTAMP()
                WHERE id = %s
            """,
            (worker_id, job["id"]),
        )
        conn.commit()
        return job


def get_poll_by_simulation_id(simulation_id: int):
    """Return the poll row associated with the simulation, if it exists."""
    with get_conn() as conn:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
                SELECT *
                FROM poll
                WHERE simulation_id = %s
                LIMIT 1
            """,
            (simulation_id,),
        )
        return cursor.fetchone()


def get_population_by_simulation_id(simulation_id: int):
    """Return the population row associated with the simulation, if it exists."""
    with get_conn() as conn:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
                SELECT *
                FROM population
                WHERE simulation_id = %s
                LIMIT 1
            """,
            (simulation_id,),
        )
        return cursor.fetchone()


def get_poll_result(simulation_id: int, poll_id: int):
    """Return the poll_result row for the given simulation/poll ids."""
    with get_conn() as conn:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
                SELECT *
                FROM poll_result
                WHERE simulation_id = %s AND poll_id = %s
                ORDER BY id DESC
                LIMIT 1
            """,
            (simulation_id, poll_id),
        )
        return cursor.fetchone()


def add_poll_results(simulation_id: int, poll_id: int, results):
    """Insert poll results into the poll_result table."""
    payload = results
    if payload is not None and not isinstance(payload, str):
        payload = json.dumps(payload)

    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
                INSERT INTO poll_result (simulation_id, poll_id, results)
                VALUES (%s, %s, %s)
            """,
            (simulation_id, poll_id, payload),
        )
        conn.commit()


def _parse_json(value: Any):
    if value is None or isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode()
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def get_agents_by_filter(filters: Mapping[str, Any] | None):
    """Return agents that match the geo + demo criteria stored on a population row."""

    def _as_json_list(value: Any, field_name: str) -> list[int]:
        if value is None:
            return []
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return []
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError as exc:  # pragma: no cover - sanity guard
                raise ValueError(f"{field_name} must be valid JSON") from exc
        else:
            parsed = value
        if not isinstance(parsed, list):
            raise ValueError(f"{field_name} must be a JSON array")
        result: list[int] = []
        for item in parsed:
            if item is None:
                continue
            result.append(int(item))
        return result

    def _parse_selections(raw_filters: Mapping[str, Any] | None) -> list[list[int]]:
        selections: list[list[int]] = []
        if not raw_filters:
            return selections
        geo_values = _as_json_list(raw_filters.get("geo"), "geo")
        if geo_values:
            selections.append(geo_values)

        demo_raw = raw_filters.get("demo")
        if demo_raw:
            if isinstance(demo_raw, str):
                try:
                    demo_filters = json.loads(demo_raw)
                except json.JSONDecodeError as exc:  # pragma: no cover
                    raise ValueError("demo must be valid JSON") from exc
            else:
                demo_filters = demo_raw
            if not isinstance(demo_filters, Mapping):
                raise ValueError("demo filters must be a JSON object")
            for key, values in demo_filters.items():
                ids = _as_json_list(values, f"demo.{key}")
                if ids:
                    selections.append(ids)
        return selections

    selections = _parse_selections(filters)

    with get_world_conn() as conn:
        cursor = conn.cursor(dictionary=True)
        if not selections:
            cursor.execute("SELECT * FROM agent")
            agents = cursor.fetchall()
            return [
                {
                    **agent,
                    "community_ids": _parse_json(agent.get("community_ids")) or [],
                    "demo": _parse_json(agent.get("demo")) or {},
                    "psycho": _parse_json(agent.get("psycho")) or {},
                    "network": _parse_json(agent.get("network")) or {},
                    "family": _parse_json(agent.get("family")) or {},
                }
                for agent in agents
            ]

        matching_ids: list[int] | None = None
        for ids in selections:
            if not ids:
                continue
            query = """
                SELECT id
                FROM agent
                WHERE JSON_OVERLAPS(community_ids, CAST(%s AS JSON))
            """
            params: list[Any] = [json.dumps(ids)]
            if matching_ids is not None:
                if not matching_ids:
                    return []
                placeholders = ",".join("%s" for _ in matching_ids)
                query += f" AND id IN ({placeholders})"
                params.extend(matching_ids)
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            matching_ids = [row["id"] for row in rows]
            if not matching_ids:
                return []

        if not matching_ids:
            return []

        placeholders = ",".join("%s" for _ in matching_ids)
        cursor.execute(f"SELECT * FROM agent WHERE id IN ({placeholders})", tuple(matching_ids))
        agents = cursor.fetchall()

    for agent in agents:
        agent["community_ids"] = _parse_json(agent.get("community_ids")) or []
        agent["demo"] = _parse_json(agent.get("demo")) or {}
        agent["psycho"] = _parse_json(agent.get("psycho")) or {}
        agent["network"] = _parse_json(agent.get("network")) or {}
        agent["family"] = _parse_json(agent.get("family")) or {}

    return agents


def get_location(lang: str, community_ids: list[int] | tuple[int, ...]) -> str:
    """Return a formatted location string based on geo community ids."""
    if not community_ids:
        return ""

    with get_world_conn() as conn:
        cursor = conn.cursor(dictionary=True)
        placeholders = ",".join("%s" for _ in community_ids)
        cursor.execute(
            f"""
                SELECT name, type
                FROM community
                WHERE category = 'geo'
                  AND id IN ({placeholders})
            """,
            tuple(community_ids),
        )
        rows = cursor.fetchall()

    geo_levels = {row["type"]: row["name"] for row in rows}

    neighborhood = geo_levels.get("neighborhood")
    city = geo_levels.get("city")
    county = geo_levels.get("county")
    state = geo_levels.get("state")
    country = geo_levels.get("country")
    if lang == "en":
        primary = ""
        if neighborhood and city:
            city_part = city
            if county:
                city_part = f"{city} ({county} county)"
            primary = f"{neighborhood}, {city_part}"
        elif city:
            city_part = city
            if county:
                city_part = f"{city} ({county} county)"
            primary = city_part
        elif county:
            primary = f"{county} county"

        location = primary.strip()
        if state:
            location = f"{location} {state}".strip()
        if country:
            separator = ", " if location else ""
            location = f"{location}{separator}{country}"
        return location

    # TODO: add formatting for other languages.
    return " / ".join(str(cid) for cid in community_ids)


def update_sim_status(id, status, timestamp=None, result=None, error_msg=None):
    """Update a simulation row based on the requested status transition."""

    def _timestamp_clause(column: str) -> tuple[str, list[object]]:
        if timestamp is None:
            return f"{column} = UNIX_TIMESTAMP()", []
        return f"{column} = %s", [timestamp]

    updates: list[str] = ["status = %s"]
    params: list[object] = [status]

    if status == "running":
        clause, ts_params = _timestamp_clause("started")
        updates.append(clause)
        params.extend(ts_params)

        clause, ts_params = _timestamp_clause("heartbeat")
        updates.append(clause)
        params.extend(ts_params)
    elif status == "finished":
        clause, ts_params = _timestamp_clause("finished")
        updates.append(clause)
        params.extend(ts_params)
    elif status == "failed":
        clause, ts_params = _timestamp_clause("finished")
        updates.append(clause)
        params.extend(ts_params)

        updates.append("error_msg = %s")
        params.append(error_msg)
    else:
        raise ValueError(f"Unsupported status '{status}'")

    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
                UPDATE simulation
                SET {', '.join(updates)}
                WHERE id = %s
            """,
            (*params, id),
        )
        conn.commit()


def send_heartbeat(id):
    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE simulation
            SET heartbeat = UNIX_TIMESTAMP()
            WHERE id = %s
        """, (id,))
        conn.commit()

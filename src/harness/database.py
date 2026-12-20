import os

import psycopg
from psycopg.types.json import Jsonb

# compose sets DATABASE_URL; running by hand falls back to the harness-db container
DB_URL = os.environ.get(
    "DATABASE_URL",
    "dbname=harness user=postgres password=postgres host=localhost port=5433",
)


def storable(value):
    """The value without the characters PostgreSQL refuses in text: zero bytes and broken emoji halves."""
    if isinstance(value, str):
        return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [storable(item) for item in value]
    if isinstance(value, dict):
        return {storable(key): storable(item) for key, item in value.items()}
    return value


class LostTask(Exception):
    """Another worker has picked up this task, so this one must stop."""


def _check_still_ours(cur, task_id, pickup):
    """Without a pickup number there is nothing to check. Locks the task until the transaction ends."""
    if pickup is None:
        return
    cur.execute("SELECT pickups, status FROM tasks WHERE id = %s FOR UPDATE", (task_id,))
    if cur.fetchone() != (pickup, "running"):
        raise LostTask(f"Task {task_id} was picked up by another worker")


def create_tables():

    with psycopg.connect(DB_URL) as conn:
        # open a cursor to perform database operations
        with conn.cursor() as cur:
            # IF NOT EXISTS: safe to run every time, does nothing if the table is already there
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id serial PRIMARY KEY,
                    prompt text NOT NULL,
                    status text NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT now()
                )
            """)

            cur.execute("""
                ALTER TABLE tasks ADD COLUMN IF NOT EXISTS locked_at timestamptz
            """)

            cur.execute("""
                ALTER TABLE tasks
                    ADD COLUMN IF NOT EXISTS pickups integer NOT NULL DEFAULT 0,
                    ADD COLUMN IF NOT EXISTS reason text
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS steps (
                    task_id integer NOT NULL REFERENCES tasks(id),
                    step_number integer NOT NULL,
                    kind text NOT NULL,
                    content jsonb NOT NULL,
                    tokens integer,
                    PRIMARY KEY (task_id, step_number)
            )""")

            # beside the message, never inside it: content is sent back to the model as it is
            cur.execute("""
                ALTER TABLE steps
                    ADD COLUMN IF NOT EXISTS save_point text,
                    ADD COLUMN IF NOT EXISTS seconds real
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS coder_tasks (
                    task_id integer PRIMARY KEY REFERENCES tasks(id),
                    copy_id text NOT NULL,
                    before jsonb,
                    after jsonb,
                    outcome text
                )
            """)


# is connecting to the database each time the most efficient solution out there?
def add_task(prompt, status):

    with psycopg.connect(DB_URL) as conn:
        # open a cursor to perform database operations
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tasks (prompt, status) VALUES (%s, %s) RETURNING id
            """,
                (prompt, status),
            )
            return cur.fetchone()[0]


def add_coder_task(prompt, copy_id):
    with psycopg.connect(DB_URL) as conn:  # one transaction, so a worker never sees half a task
        task_id = conn.execute(
            "INSERT INTO tasks (prompt, status) VALUES (%s, 'pending') RETURNING id", (prompt,)
        ).fetchone()[0]
        conn.execute("INSERT INTO coder_tasks (task_id, copy_id) VALUES (%s, %s)", (task_id, copy_id))
        return task_id


def get_coder_task(task_id):
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute(
            "SELECT copy_id, before, after, outcome FROM coder_tasks WHERE task_id = %s", (task_id,)
        ).fetchone()
        return row and dict(zip(("copy_id", "before", "after", "outcome"), row))


def copy_is_busy(copy_id):
    with psycopg.connect(DB_URL) as conn:
        return conn.execute(
            """
            SELECT EXISTS (SELECT 1 FROM coder_tasks JOIN tasks ON tasks.id = task_id
                           WHERE copy_id = %s AND status IN ('pending', 'running'))
        """,
            (copy_id,),
        ).fetchone()[0]


def save_coder_task(task_id, pickup, before=None, after=None, outcome=None):
    """Save the values given and leave the others as they are."""
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            _check_still_ours(cur, task_id, pickup)
            cur.execute(
                """
                UPDATE coder_tasks SET before = coalesce(%s, before), after = coalesce(%s, after),
                                       outcome = coalesce(%s, outcome)
                WHERE task_id = %s
            """,
                (before and Jsonb(storable(before)), after and Jsonb(storable(after)), outcome, task_id),
            )


def claim_task():

    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE tasks SET status = 'running', locked_at = now(), pickups = pickups + 1
                WHERE id = (
                    SELECT id FROM tasks
                    WHERE status = 'pending'
                    ORDER BY id
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id, prompt, pickups
            """)

            return cur.fetchone()


def add_step(task_id, step_number, kind, content, tokens, pickup=None, save_point=None, seconds=None):

    with psycopg.connect(DB_URL) as conn:
        # open a cursor to perform database operations
        with conn.cursor() as cur:
            _check_still_ours(cur, task_id, pickup)
            cur.execute(
                """
                INSERT INTO steps (task_id, step_number, kind, content, tokens, save_point, seconds)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
                (task_id, step_number, kind, Jsonb(storable(content)), tokens, save_point, seconds),
            )


def get_task(task_id):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, prompt, status, reason FROM tasks WHERE id = %s
            """,
                (task_id,),
            )

            return cur.fetchone()


def retrieve_last_task():
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, prompt FROM tasks WHERE status = 'running' ORDER BY id DESC LIMIT 1
            """)
            return cur.fetchone()


def update_task_status(task_id, status, pickup=None, reason=None):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            _check_still_ours(cur, task_id, pickup)
            cur.execute(
                "UPDATE tasks SET status = %s, reason = %s WHERE id = %s",
                (status, storable(reason), task_id),
            )


def spent(task_id):
    """What the saved steps used: AI requests, tokens and seconds of work."""
    with psycopg.connect(DB_URL) as conn:
        return conn.execute(
            """
            SELECT count(*) FILTER (WHERE kind = 'model_reply'),
                   coalesce(sum(tokens), 0), coalesce(max(seconds), 0)
            FROM steps WHERE task_id = %s
        """,
            (task_id,),
        ).fetchone()


def last_save_point(task_id):
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute(
            """
            SELECT save_point FROM steps WHERE task_id = %s AND save_point IS NOT NULL
            ORDER BY step_number DESC LIMIT 1
        """,
            (task_id,),
        ).fetchone()
        return row and row[0]


def build_steps_from_task(task_id):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT content FROM steps WHERE task_id = %s ORDER BY step_number
            """,
                (task_id,),
            )
            return [row[0] for row in cur.fetchall()]


def fetch_saved_result(task_id, tool_id):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT content FROM steps where task_id = %s AND content->>'tool_call_id' = %s
            """,
                (task_id, tool_id),
            )

            return cur.fetchone()


def heartbeat(task_id, pickup):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tasks SET locked_at = now() WHERE id = %s AND pickups = %s",
                (task_id, pickup),
            )


def reap_tasks():
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE tasks SET status = 'pending'
                WHERE status = 'running'
                AND locked_at < now() - interval '30 seconds'
            """)
            return cur.rowcount


def delete_steps(task_id):
    with psycopg.connect(DB_URL) as conn:
        conn.execute("DELETE FROM steps WHERE task_id = %s", (task_id,))

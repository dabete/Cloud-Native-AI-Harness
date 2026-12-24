import os
from collections.abc import Iterator
from contextlib import contextmanager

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


class UnknownTask(Exception):
    """There is no Coder task with that ID."""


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

            cur.execute("""
                ALTER TABLE coder_tasks
                    ADD COLUMN IF NOT EXISTS ask jsonb,
                    ADD COLUMN IF NOT EXISTS stop boolean NOT NULL DEFAULT false,
                    ADD COLUMN IF NOT EXISTS base text,
                    ADD COLUMN IF NOT EXISTS packages jsonb,
                    ADD COLUMN IF NOT EXISTS since_step integer NOT NULL DEFAULT 0,
                    ADD COLUMN IF NOT EXISTS crashes_from integer NOT NULL DEFAULT 0
            """)
            cur.execute("ALTER TABLE steps ADD COLUMN IF NOT EXISTS finish_reason text")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS trusted_projects (
                    folder text PRIMARY KEY,
                    trusted_at timestamptz NOT NULL DEFAULT now()
                )
            """)
            # one row, so there is always one to lock
            cur.execute("""
                CREATE TABLE IF NOT EXISTS ai_settings (
                    id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                    address text,
                    key text,
                    model text,
                    message_tokens integer,
                    env_hash text,
                    env_problem text,
                    tested jsonb
                )
            """)
            cur.execute("INSERT INTO ai_settings DEFAULT VALUES ON CONFLICT DO NOTHING")
            # Tasks from before pausing existed ended as done; they are paused ones. Nothing new ends like this.
            cur.execute("""
                UPDATE tasks SET status = 'waiting' FROM coder_tasks
                WHERE tasks.id = coder_tasks.task_id AND status = 'done'
                      AND outcome IN ('out of budget', 'AI limit reached')
            """)
            cur.execute("""
                UPDATE coder_tasks SET ask = jsonb_build_object('kind', 'paused', 'reason', outcome)
                FROM tasks WHERE tasks.id = task_id AND status = 'waiting' AND ask IS NULL
            """)


AI_COLUMNS = ("address", "key", "model", "message_tokens", "env_hash", "env_problem", "tested")


def _ai_settings(conn, lock=""):
    return dict(zip(AI_COLUMNS, conn.execute(f"SELECT {', '.join(AI_COLUMNS)} FROM ai_settings {lock}").fetchone()))


def read_ai_settings() -> dict:
    """It holds the key: show only what ai_settings.view gives."""
    with psycopg.connect(DB_URL) as conn:
        return _ai_settings(conn)


@contextmanager
def locked_ai_settings() -> Iterator[dict]:
    """The same, locked. What is changed in it is saved at the end of the block, or nothing if it raises."""
    with psycopg.connect(DB_URL) as conn:
        row = _ai_settings(conn, "FOR UPDATE")
        yield row
        conn.execute(f"UPDATE ai_settings SET {', '.join(name + ' = %s' for name in AI_COLUMNS)}",
                     [Jsonb(row[name]) if name == "tested" and row[name] else row[name] for name in AI_COLUMNS])


def is_trusted(folder):
    with psycopg.connect(DB_URL) as conn:
        return conn.execute("SELECT 1 FROM trusted_projects WHERE folder = %s", (folder,)).fetchone() is not None


def trust(folder):
    with psycopg.connect(DB_URL) as conn:
        conn.execute("INSERT INTO trusted_projects (folder) VALUES (%s) ON CONFLICT DO NOTHING", (folder,))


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


CODER_COLUMNS = ("copy_id", "before", "after", "outcome", "ask", "stop", "base", "packages", "since_step",
                 "crashes_from")
JSON_COLUMNS = ("before", "after", "ask", "packages")


def get_coder_task(task_id):
    """Read in one query, so that the status and the question are from the same moment."""
    columns = ("prompt", "status", "reason", *CODER_COLUMNS)
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute(
            f"SELECT {', '.join(columns)} FROM coder_tasks JOIN tasks ON id = task_id WHERE task_id = %s", (task_id,)
        ).fetchone()
        return row and dict(zip(columns, row))


def read_task(task_id, after):
    """A Coder task, its steps after number `after`, its save point and the last thing the Coder said without using
    a tool. All from one moment, so the state never belongs to other steps. None if there is no such task."""
    columns = ("prompt", "status", "reason", *CODER_COLUMNS)
    with psycopg.connect(DB_URL) as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        row = conn.execute(
            f"SELECT {', '.join(columns)} FROM coder_tasks JOIN tasks ON id = task_id WHERE task_id = %s", (task_id,)
        ).fetchone()
        if row is None:
            return None
        steps = conn.execute(
            "SELECT step_number, kind, content FROM steps WHERE task_id = %s AND step_number > %s ORDER BY step_number",
            (task_id, after),
        ).fetchall()
        save_point = conn.execute(
            "SELECT save_point FROM steps WHERE task_id = %s AND save_point IS NOT NULL "
            "ORDER BY step_number DESC LIMIT 1", (task_id,)
        ).fetchone()
        answer = conn.execute(
            """
            SELECT content->>'content' FROM steps
            WHERE task_id = %s AND content->>'role' = 'assistant' AND content->>'content' <> ''
                AND coalesce(content->'tool_calls', '[]') IN ('[]', 'null')
            ORDER BY step_number DESC LIMIT 1
        """,
            (task_id,),
        ).fetchone()
        return {"task": dict(zip(columns, row)), "steps": steps, "save_point": save_point and save_point[0],
                "answer": answer and answer[0]}


class LockedTask:
    """A Coder task whose rows stay locked until the `with` block ends. Changes are saved together then."""

    def __init__(self, cur, task_id, status, prompt, pickups, coder, steps):
        self._cur, self.task_id = cur, task_id
        self.status, self.prompt, self.pickups = status, prompt, pickups
        for name, value in coder.items():
            setattr(self, name, value)
        self.kinds = [kind for kind, _, _ in steps]
        self.messages = [content for _, content, _ in steps]
        self.save_point = next((point for _, _, point in reversed(steps) if point), None)

    def add_step(self, kind, content, save_point=None):
        self._cur.execute(
            "INSERT INTO steps (task_id, step_number, kind, content, save_point) VALUES (%s, %s, %s, %s, %s)",
            (self.task_id, len(self.kinds) + 1, kind, Jsonb(storable(content)), save_point),
        )
        self.kinds.append(kind)
        self.messages.append(content)
        self.save_point = save_point or self.save_point

    def change(self, **columns):
        """status and reason are the task's; the rest are coder_tasks columns. None saves NULL."""
        for table, names, key in (("tasks", ("status", "reason"), "id"), ("coder_tasks", CODER_COLUMNS, "task_id")):
            values = {name: value for name, value in columns.items() if name in names}
            if values:
                assignments = ", ".join(f"{name} = %s" for name in values)
                self._cur.execute(
                    f"UPDATE {table} SET {assignments} WHERE {key} = %s",
                    [Jsonb(storable(v)) if n in JSON_COLUMNS and v is not None else storable(v)
                     for n, v in values.items()] + [self.task_id],
                )
        unknown = set(columns) - {"status", "reason", *CODER_COLUMNS}
        assert not unknown, unknown
        for name, value in columns.items():
            setattr(self, name, value)


@contextmanager
def locked_task(task_id, pickup=None) -> Iterator[LockedTask]:
    """Lock a Coder task. Everything changed inside the block is saved at its end, or nothing if it raises."""
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            _check_still_ours(cur, task_id, pickup)
            row = cur.execute(
                f"""
                SELECT tasks.status, tasks.prompt, tasks.pickups, {', '.join('c.' + n for n in CODER_COLUMNS)}
                FROM tasks JOIN coder_tasks c ON c.task_id = tasks.id WHERE tasks.id = %s FOR UPDATE
            """,
                (task_id,),
            ).fetchone()
            if row is None:
                raise UnknownTask("There is no Coder task with that ID.")
            steps = cur.execute(
                "SELECT kind, content, save_point FROM steps WHERE task_id = %s ORDER BY step_number", (task_id,)
            ).fetchall()
            yield LockedTask(cur, task_id, *row[:3], dict(zip(CODER_COLUMNS, row[3:])), steps)


def stop_requested(task_id):
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute("SELECT stop FROM coder_tasks WHERE task_id = %s", (task_id,)).fetchone()
        return bool(row and row[0])


def last_finish_reason(task_id):
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute(
            """
            SELECT finish_reason FROM steps WHERE task_id = %s AND kind = 'model_reply'
            ORDER BY step_number DESC LIMIT 1
        """,
            (task_id,),
        ).fetchone()
        return row and row[0]


def step_kinds(task_id):
    with psycopg.connect(DB_URL) as conn:
        rows = conn.execute("SELECT kind FROM steps WHERE task_id = %s ORDER BY step_number", (task_id,))
        return [kind for (kind,) in rows]


def task_for_copy(copy_id):
    """The Coder task a copy was made for, if any."""
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute("SELECT task_id FROM coder_tasks WHERE copy_id = %s", (copy_id,)).fetchone()
        return row and row[0]


def list_coder_tasks():
    with psycopg.connect(DB_URL) as conn:
        return conn.execute(
            "SELECT id, prompt, status FROM tasks JOIN coder_tasks ON task_id = id ORDER BY id DESC"
        ).fetchall()



def save_coder_task(task_id, pickup, before=None, after=None, outcome=None, packages=None):
    """Save the values given and leave the others as they are."""
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            _check_still_ours(cur, task_id, pickup)
            cur.execute(
                """
                UPDATE coder_tasks SET before = coalesce(%s, before), after = coalesce(%s, after),
                                       outcome = coalesce(%s, outcome), packages = coalesce(%s, packages)
                WHERE task_id = %s
            """,
                (before and Jsonb(storable(before)), after and Jsonb(storable(after)), outcome,
                 packages and Jsonb(packages), task_id),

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


def add_step(task_id, step_number, kind, content, tokens, pickup=None, save_point=None, seconds=None,
             finish_reason=None):

    with psycopg.connect(DB_URL) as conn:
        # open a cursor to perform database operations
        with conn.cursor() as cur:
            _check_still_ours(cur, task_id, pickup)
            cur.execute(
                """
                INSERT INTO steps (task_id, step_number, kind, content, tokens, save_point, seconds, finish_reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
                (task_id, step_number, kind, Jsonb(storable(content)), tokens, save_point, seconds, finish_reason),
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
    """What the steps since the last new budget used: AI requests, tokens and seconds of work."""
    with psycopg.connect(DB_URL) as conn:
        return conn.execute(
            """
            SELECT count(*) FILTER (WHERE kind = 'model_reply'),
                   coalesce(sum(tokens), 0), coalesce(max(seconds), 0)
            FROM steps WHERE task_id = %s
                AND step_number > coalesce((SELECT since_step FROM coder_tasks WHERE task_id = %s), 0)
        """,
            (task_id, task_id),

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

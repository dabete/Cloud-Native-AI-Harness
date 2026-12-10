import os

import psycopg
from psycopg.types.json import Jsonb

# compose sets DATABASE_URL; running by hand falls back to the harness-db container
DB_URL = os.environ.get(
    "DATABASE_URL",
    "dbname=harness user=postgres password=postgres host=localhost port=5433",
)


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
                CREATE TABLE IF NOT EXISTS steps (
                    task_id integer NOT NULL REFERENCES tasks(id),
                    step_number integer NOT NULL,
                    kind text NOT NULL,
                    content jsonb NOT NULL,
                    tokens integer,
                    PRIMARY KEY (task_id, step_number)
            )""")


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


def claim_task():

    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE tasks SET status = 'running', locked_at = now()
                WHERE id = (
                    SELECT id FROM tasks
                    WHERE status = 'pending'
                    ORDER BY id
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id, prompt
            """)

            return cur.fetchone()


def add_step(task_id, step_number, kind, content, tokens):

    with psycopg.connect(DB_URL) as conn:
        # open a cursor to perform database operations
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO steps (task_id, step_number, kind, content, tokens) 
                VALUES (%s, %s, %s, %s, %s)
            """,
                (task_id, step_number, kind, Jsonb(content), tokens),
            )


def get_task(task_id):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, prompt, status FROM tasks WHERE id = %s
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


def update_task_status(task_id, status):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tasks SET status = %s WHERE id = %s",
                (status, task_id),
            )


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


def heartbeat(task_id):
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tasks SET locked_at = now() WHERE id = %s",
                (task_id,),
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

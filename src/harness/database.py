import psycopg

# connect to an existing database
with psycopg.connect(
    "dbname=harness user=postgres password=postgres host=localhost port=5433"
) as conn:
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
            CREATE TABLE IF NOT EXISTS steps (
                task_id integer NOT NULL REFERENCES tasks(id),
                step_number integer NOT NULL,
                kind text NOT NULL,
                content jsonb NOT NULL,
                tokens integer,
                PRIMARY KEY (task_id, step_number)
            )
        """)

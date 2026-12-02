from contextlib import contextmanager
import sqlite3
import os
from flask import current_app, g

def get_connection():
    path = os.path.join(current_app.root_path, "database.db")
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.row_factory = sqlite3.Row
    return con

def execute(sql, params=[]):
    con = get_connection()
    result = con.execute(sql, params)
    con.commit()
    g.last_insert_id = result.lastrowid
    con.close()

@contextmanager
def transaction():
    con = get_connection()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def last_insert_id():
    return g.last_insert_id

def query(sql, params=[]):
    con = get_connection()
    result = con.execute(sql, params).fetchall()
    con.close()
    return result

def migrate_topics():
    con = get_connection()
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS post_topics (
                post_id INTEGER NOT NULL,
                topic TEXT NOT NULL,
                PRIMARY KEY (post_id, topic),
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
                FOREIGN KEY (topic) REFERENCES topics(name)
            )
            """
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_post_topics_topic ON post_topics (topic)"
        )
        con.execute(
            """
            INSERT OR IGNORE INTO post_topics (post_id, topic)
            SELECT posts.id, posts.topic
            FROM posts
            JOIN topics ON topics.name = posts.topic
            WHERE posts.topic IS NOT NULL
            """
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

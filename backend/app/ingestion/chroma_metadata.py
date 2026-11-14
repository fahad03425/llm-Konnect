"""Bounded read-only metadata access; never starts the native vector engine."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time
from app.ingestion.chroma_process import ChromaUnavailable


@contextmanager
def metadata_connection(directory,*,seconds=2):
    connection=open_metadata(directory,seconds=seconds)
    try:
        yield connection
    except sqlite3.Error as exc:
        raise ChromaUnavailable('Knowledge-base metadata is locked, unavailable or exceeded its query budget') from exc
    finally:connection.close()


def open_metadata(directory,*,seconds=2):
    path=Path(directory).resolve()/'chroma.sqlite3'
    if not path.is_file():raise ChromaUnavailable('Knowledge-base database is not present')
    try:connection=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.5)
    except sqlite3.Error as exc:raise ChromaUnavailable('Knowledge-base metadata cannot be opened read-only') from exc
    connection.row_factory=sqlite3.Row
    started=time.monotonic()
    connection.set_progress_handler(lambda:int(time.monotonic()-started>seconds),1000)
    return connection


def collection_stats(directory,name):
    if not (Path(directory)/'chroma.sqlite3').exists():
        return dict(total_chunks=0,collection_name=name,status='not_created')
    with metadata_connection(directory) as connection:
        count=connection.execute('SELECT COUNT(*) FROM embeddings e JOIN segments s ON s.id=e.segment_id JOIN collections c ON c.id=s.collection WHERE c.name=?',(name,)).fetchone()[0]
    return dict(total_chunks=count,collection_name=name,status='ready')

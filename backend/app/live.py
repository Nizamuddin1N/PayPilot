"""Commit notifications carry no business data. Clients fetch fresh authorized views."""
import asyncio
from contextlib import ExitStack
from threading import Condition

from fastapi import HTTPException
import psycopg
from sqlalchemy import event
from starlette.concurrency import run_in_threadpool

from app.auth import staff
from app.database import SessionLocal, engine
from app.models import AuditLog, Order, Product, Reservation, SearchHit, SecurityEvent

changed = Condition()
revision = 0


@event.listens_for(SessionLocal, "after_flush")
def mark_change(db, context):
    tracked = (AuditLog, Order, Product, Reservation, SearchHit, SecurityEvent)
    if any(isinstance(obj, tracked) for obj in db.new | db.dirty | db.deleted):
        if db.get_bind().dialect.name == "postgresql":
            # PostgreSQL delivers and coalesces NOTIFY only on successful commit.
            db.connection().exec_driver_sql("NOTIFY trustrail_changed")
        else:
            db.info["refresh"] = True


@event.listens_for(SessionLocal, "after_rollback")
def discard(db):
    db.info.pop("refresh", None)


@event.listens_for(SessionLocal, "after_commit")
def wake_sqlite(db):
    global revision
    if db.info.pop("refresh", False):
        with changed:
            revision += 1
            changed.notify_all()


def authorize(request):
    # Release the ORM connection immediately, including on long idle streams.
    with SessionLocal() as db:
        staff(request, db)


class Listener:
    def __init__(self, stack):
        self.connection = None
        self.last = revision
        if engine.dialect.name == "postgresql":
            # Hand psycopg decoded parameters, including search_path options with spaces.
            args, params = engine.dialect.create_connect_args(engine.url)
            params.update(autocommit=True, connect_timeout=4)
            self.connection = stack.enter_context(psycopg.connect(*args, **params))
            self.connection.execute("LISTEN trustrail_changed")

    def wait(self):
        if self.connection:
            return bool(list(self.connection.notifies(timeout=2, stop_after=1)))
        with changed:
            dirty = changed.wait_for(lambda: revision != self.last, timeout=2)
            self.last = revision
            return dirty


async def updates(request):
    with ExitStack() as stack:
        listener = await run_in_threadpool(Listener, stack)
        yield "retry: 2500\nevent: refresh\ndata: ready\n\n"
        last = asyncio.get_running_loop().time()
        while not await request.is_disconnected():
            dirty = await run_in_threadpool(listener.wait)
            now = asyncio.get_running_loop().time()
            if not dirty and now - last < 10:
                continue
            try:
                await run_in_threadpool(authorize, request)
            except HTTPException:
                yield "event: signed-out\ndata: expired\n\n"
                return
            last = now
            yield "event: refresh\ndata: changed\n\n" if dirty else ": heartbeat\n\n"

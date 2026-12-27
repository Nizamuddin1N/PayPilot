"""Shared, short-lived Gemini context. Never use Redis to authorize a purchase."""
import logging
import os
from contextlib import contextmanager

from fastapi import HTTPException
from google.genai import types
from pydantic import TypeAdapter
from redis import Redis, RedisError

cache = Redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:56379/0"),
                       socket_timeout=2, socket_connect_timeout=2)
TTL = 1800
MAX_TURNS = 10
turn_codec = TypeAdapter(list[types.Content])
log = logging.getLogger(__name__)


@contextmanager
def conversation(user):
    key = f"trustrail:chat:v1:{user}"
    lock = cache.lock(key + ":busy", timeout=300, blocking=False)
    try:
        if not lock.acquire():
            raise HTTPException(409, "A conversation is in progress. Try again shortly.")
        try:
            yield key, lock
        finally:
            try:
                lock.release()
            except RedisError:
                log.warning("Chat lock release failed or lease expired")
    except RedisError as exc:
        raise HTTPException(503, "Chat memory is unavailable. Use direct checkout or try later.") from exc


def clear(user):
    with conversation(user) as (key, _):
        cache.delete(key)


def run_with_memory(user, run):
    with conversation(user) as (key, lock):
        contents = []
        for raw in cache.lrange(key, -MAX_TURNS, -1):
            try:
                contents.extend(turn_codec.validate_json(raw))
            except ValueError:
                cache.delete(key)
                raise HTTPException(409, "Unreadable chat history cleared. Please resend.") from None
        start = len(contents)
        result = run(contents)
        # Failed Gemini calls leave an incomplete user/tool message. Skip the whole turn.
        if len(contents) > start and contents[-1].role == "model":
            try:
                raw = turn_codec.dump_json(contents[start:], exclude_none=True)
                # Never overwrite a newer conversation after a slow provider call.
                with cache.pipeline() as pipe:
                    pipe.watch(lock.name)
                    if not lock.owned():
                        raise RedisError("Expired conversation lease")
                    pipe.multi()
                    pipe.rpush(key, raw).ltrim(key, -MAX_TURNS, -1).expire(key, TTL).execute()
            except (RedisError, ValueError):
                log.warning("Could not persist completed turn")
                result["reply"] += " Chat memory could not be updated."
        return result

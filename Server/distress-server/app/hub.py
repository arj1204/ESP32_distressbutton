"""Pushes live updates to every open dashboard tab (Server-Sent Events).

publish() can be called from any thread (Telegram worker, web requests).
"""
import asyncio
import json
import threading


class Hub:
    def __init__(self):
        self.loop = None
        self.clients = set()
        self.lock = threading.Lock()

    def attach(self, loop):
        self.loop = loop

    def subscribe(self):
        q = asyncio.Queue(maxsize=1000)
        with self.lock:
            self.clients.add(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.clients.discard(q)

    def publish(self, kind, data):
        if self.loop is None:
            return
        msg = json.dumps({"kind": kind, "data": data}, default=str)
        with self.lock:
            clients = list(self.clients)
        for q in clients:
            self.loop.call_soon_threadsafe(self._put, q, msg)

    @staticmethod
    def _put(q, msg):
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass                  # a stuck tab misses updates; it reloads state on reconnect

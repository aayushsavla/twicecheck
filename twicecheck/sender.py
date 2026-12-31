"""Sends web requests to the app: one by one, or many at the same moment."""

from __future__ import annotations

import json
import shlex
import threading
import time

import httpx

from .config import Request


class Sender:
    def __init__(self, base_url: str, timeout_seconds: float = 30.0):
        self.base_url = base_url
        self.timeout = timeout_seconds

    def wait_until_ready(self, seconds: float) -> bool:
        """Keep knocking until the app answers, or give up after `seconds`."""
        deadline = time.monotonic() + seconds
        while True:
            try:
                httpx.get(self.base_url, timeout=2.0)
                return True
            except httpx.HTTPError:
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.5)

    def _send(self, client: httpx.Client, request: Request) -> str:
        """Send one request. Returns the status code, or a short error text."""
        try:
            response = client.request(
                request.method,
                self.base_url + request.path,
                json=request.json,
                headers=request.headers,
            )
            return str(response.status_code)
        except httpx.HTTPError as error:
            return f"failed ({type(error).__name__})"

    def one_by_one(self, request: Request, times: int) -> list[str]:
        """Send the request `times` times, each after the previous one ends."""
        with httpx.Client(timeout=self.timeout) as client:
            return [self._send(client, request) for _ in range(times)]

    def same_moment(self, request: Request, copies: int) -> list[str]:
        """Send `copies` of the request at the exact same time.

        Each copy gets its own thread (its own worker). They all wait at a
        starting line (the barrier) and are released together.
        """
        results = ["not sent"] * copies
        barrier = threading.Barrier(copies)

        def worker(index: int):
            with httpx.Client(timeout=self.timeout) as client:
                barrier.wait()
                results[index] = self._send(client, request)

        threads = [
            threading.Thread(target=worker, args=(i,)) for i in range(copies)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results

    def together(self, requests: list[Request], head_starts: list[float]) -> list[str]:
        """Send different requests at the same moment.

        head_starts[i] is how many seconds request i waits after the
        starting line. Trying slightly different head starts makes it more
        likely that the requests overlap in the one way that goes wrong.
        """
        results = ["not sent"] * len(requests)
        barrier = threading.Barrier(len(requests))

        def worker(index: int):
            with httpx.Client(timeout=self.timeout) as client:
                barrier.wait()
                if head_starts[index]:
                    time.sleep(head_starts[index])
                results[index] = self._send(client, requests[index])

        threads = [
            threading.Thread(target=worker, args=(i,)) for i in range(len(requests))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results

    def in_order(self, requests: list[Request]) -> list[str]:
        """Send different requests one after another."""
        with httpx.Client(timeout=self.timeout) as client:
            return [self._send(client, request) for request in requests]

    def as_curl(self, request: Request) -> str:
        """The same request written as a command a person can run by hand."""
        parts = ["curl", "-X", request.method, self.base_url + request.path]
        for name, value in request.headers.items():
            parts += ["-H", f"{name}: {value}"]
        if request.json is not None:
            parts += ["-H", "Content-Type: application/json"]
            parts += ["-d", json.dumps(request.json)]
        return " ".join(shlex.quote(part) for part in parts)

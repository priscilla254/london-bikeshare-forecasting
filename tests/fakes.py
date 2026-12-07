"""Fake HTTP objects so tests never call real APIs."""

import json


class FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        return self._payload


class FakeSession:
    """Stands in for requests.Session: returns queued responses in order.

    A queued Exception instance is raised instead of returned.
    """

    def __init__(self, responses: list):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": params, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class RoutedSession:
    """Stands in for requests.Session, answering by URL instead of by call order.

    `routes` maps a URL to a list of responses, served in order (the last one
    repeats), so one API can fail while the other succeeds.
    """

    def __init__(self, routes: dict[str, list]):
        self.routes = {url: list(responses) for url, responses in routes.items()}
        self.calls: list[dict] = []

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": params, "timeout": timeout})
        queue = self.routes[url]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    # Lets it be used as `with requests.Session() as s:` in main().
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

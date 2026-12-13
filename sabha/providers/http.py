"""JSON HTTP requests shared by provider and connector adapters."""

import json
from urllib.request import Request, urlopen


def request_json(url, headers, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = Request(url, data=data, headers={"Accept": "application/json",
                                              "Content-Type": "application/json", **headers})
    with urlopen(request, timeout=20) as response:
        return json.load(response)

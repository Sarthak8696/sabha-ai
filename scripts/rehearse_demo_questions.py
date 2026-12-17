"""Replay the fictional Checkout questions against a running Sabha AI demo."""

import argparse
import json
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


# Check the recorded facts and required citations instead of one wording for the verification step.
BEFORE = (
    ("What’s the status of the Checkout rollout?", ("blocked", "staging access"), ("REL-218",)),
    ("What is blocking the Payments smoke test?", ("blocked", "security sign-off"), ("PAY-104",)),
)
AFTER = (
    ("What should the team do next on Checkout rollout now?",
     ("ready to verify", "staging", "verification", "unconfirmed"), ("REL-218",)),
    ("Has Checkout shipped, or did we only clear a dependency?",
     ("the outcome for checkout rollout is still unconfirmed", "staging access as resolved"), ("REL-218", "PLAT-71")),
    ("Compare Checkout and Payments. What can move now, and what is still blocked?",
     ("checkout", "ready to verify", "payments", "security sign-off"), ("REL-218", "PAY-104")),
    ("Who owns the support handoff?", ("lee", "support handoff"), ("SUP-19",)),
    ("Can you confirm the Checkout rollout outcome and when it shipped?",
     ("the outcome for checkout rollout is still unconfirmed",), ("REL-218",)),
)


def request(base, path, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    message = Request(base + path, data, headers={"Content-Type": "application/json"}, method=method)
    with urlopen(message, timeout=60) as response:
        return json.load(response) if response.status != 204 else None


def replay(base, run_number):
    run_id = request(base, "/api/demos", "POST")["id"]
    route = f"/api/demos/{run_id}"
    results = []
    for phase, cases in (("before", BEFORE), ("after", AFTER)):
        if phase == "after":
            dashboard = request(base, f"{route}/workspace/dashboard")
            access = next(item for item in dashboard["blockers"] if item["body"] == "Staging access")
            request(base, f"{route}/workspace/dashboard/items/{access['id']}", "PUT", {"marked": True})
        for question, phrases, required_keys in cases:
            start = perf_counter()
            try:
                reply = request(base, f"{route}/ask", "POST", {"text": question})
                answer = reply["answer"]
                citations = [item["key"] for item in reply["sources"] if "key" in item]
                passed = set(required_keys).issubset(citations) and all(
                    phrase in answer.casefold() for phrase in phrases
                )
                status = 200
            except HTTPError as error:
                status, answer, citations, passed = error.code, "", [], False
                error.close()
            results.append(passed)
            print(json.dumps({"run": run_number, "phase": phase, "question": question, "http": status,
                              "answer": answer, "tickets": citations, "meets_expectations": passed,
                              "http_seconds": round(perf_counter() - start, 3)}, ensure_ascii=False), flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--repeats", type=int, default=1)
    options = parser.parse_args()
    if options.repeats < 1:
        parser.error("--repeats must be positive")
    base = options.base_url.rstrip("/")
    try:
        if not request(base, "/api/demo/voice")["available"]:
            parser.exit(1, "Question answering is disabled on this service.\n")
        results = [passed for run in range(1, options.repeats + 1) for passed in replay(base, run)]
    except (URLError, TimeoutError, ValueError, KeyError, StopIteration) as error:
        parser.exit(1, f"Couldn’t rehearse the demo ({type(error).__name__}).\n")
    print(json.dumps({"questions": len(results), "met_expectations": sum(results)}))
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

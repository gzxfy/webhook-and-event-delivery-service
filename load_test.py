import json
import os
import random
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()
INGEST_API_KEY = os.environ["INGEST_API_KEY"]
ADMIN_TOKEN = os.environ["ADMIN_TOKEN"]

SERVICE_URL = "http://127.0.0.1:8001"
EVENT_COUNT = 1000


def generate_random_event(event_id):
    return {
        "event_id": event_id,
        "event_type": "quiz_completed",
        "user_id": random.randint(1, 1000),
        "quiz_id": None,
        "attempt_number": random.randint(1, 5),
        "attempt_id": random.randint(1, 10000),
        "score": random.randint(0, 100),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }


def send_event(event):
    """POST one event to the service and return the status code."""
    request = urllib.request.Request(
        f"{SERVICE_URL}/events",
        data=json.dumps(event).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Ingest-Api-Key": INGEST_API_KEY},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status
    except urllib.error.HTTPError as e:  # urllib raises for 4xx/5xx; the status code is on the error
        return e.code


def get_metrics():
    request = urllib.request.Request(f"{SERVICE_URL}/metrics", headers={"X-Admin-Token": ADMIN_TOKEN})
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def run_load_test():
    # new ids every run, far above real Study Hub attempt ids
    start_id = 1_000_000 + int(time.time()) % 100_000 * 1000

    # 1. send, one at a time
    t0 = time.perf_counter()
    status_counts = {}  # e.g. {201: 998, 422: 2}, set up BEFORE the loop
    for i in range(EVENT_COUNT):
        status = send_event(generate_random_event(start_id + i))
        status_counts[status] = status_counts.get(status, 0) + 1
    send_seconds = time.perf_counter() - t0
    print(f"sent {EVENT_COUNT} events in {send_seconds:.1f} s "
          f"({EVENT_COUNT / send_seconds:.0f} events/s), status codes: {status_counts}")

    # 2. watch the worker drain the queue
    while True:
        m = get_metrics()
        print(f"  t={time.perf_counter() - t0:5.1f}s  queue_depth={m['queue_depth']}  "
              f"oldest_age={m['oldest_pending_age_seconds']}")
        if m["queue_depth"] == 0:
            break
        time.sleep(1)

    # 3. result
    print(f"all delivered after {time.perf_counter() - t0:.1f} s")


if __name__ == "__main__":
    run_load_test()

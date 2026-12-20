"""Verify the local orders projection against PostgreSQL, Kafka and MongoDB."""
import argparse
import json
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--project", default="wgops")
args = parser.parse_args()
compose = ["docker", "compose", "-p", args.project, "-f", "docker-compose.yml",
           "-f", "compose.orders.yml", "-f", "compose.ops.yml"]
orders = "http://127.0.0.1:18087"
ops = "http://127.0.0.1:18089"
prefix = uuid.uuid4().hex[:12]


def dc(*command, **options):
    return subprocess.run(compose + list(command), check=True, **options)


def request(url, body=None):
    try:
        with urlopen(Request(url, body, {"Content-Type": "application/json"}), timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()
    except (OSError, URLError):
        return 0, b""


def order(order_id, amount=100):
    return request(orders + "/orders", json.dumps({
        "id": order_id, "amountMinor": amount, "currency": "USD",
    }).encode())[0]


def history(order_id):
    code, body = request(ops + "/api/receipts?id=" + order_id)
    return json.loads(body) if code == 200 else []


def source_receipt(order_id):
    code, body = request(ops + "/api/orders/" + order_id)
    if code == 200:
        result = json.loads(body)
        return result if result["receivedAt"] else None
    return None


def wait_for(check):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.5)
    raise RuntimeError("Timed out waiting for local recovery")


wait_for(lambda: request(ops + "/health")[0] == 200 and request(orders + "/orders/" + prefix)[0] == 404)
assert request(ops)[0] == 200
assert request(ops + "/api/receipts?id=%24ne")[0] == 400
duplicate = prefix + "-duplicate"
with ThreadPoolExecutor(max_workers=12) as pool:
    codes = list(pool.map(order, [duplicate] * 100))
assert codes.count(201) == 1 and codes.count(200) == 99, codes
assert order(duplicate, amount=200) == 409
initial = wait_for(lambda: history(duplicate))
assert len(initial) == 1
source = wait_for(lambda: source_receipt(duplicate))
assert source["publishedAt"] and source["receivedAt"]
assert request(ops + "/api/orders/" + prefix + "-missing")[0] == 404

# Send actual duplicate Kafka deliveries independently of HTTP idempotency.
# Use the same record key for the duplicates and observe their offsets in Kafka
# via the consumer group's end offsets before asserting the stored row is stable.
producer = ["/opt/kafka/bin/kafka-console-producer.sh", "--bootstrap-server", "kafka:9092",
            "--topic", "wg.orders.v1", "--property", "parse.key=true"]
records = "".join(f"{duplicate}\t{duplicate}\n" for _ in range(100))
dc("exec", "-T", "kafka", *producer, input=records, text=True)


def offsets_caught_up():
    result = dc("exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh",
                "--bootstrap-server", "kafka:9092", "--describe", "--group", "wg-ops-v1",
                capture_output=True, text=True)
    rows = [line.split() for line in result.stdout.splitlines()
            if line.startswith("wg-ops-v1") and "wg.orders.v1" in line]
    return len(rows) == 3 and all(row[5] == "0" or row[3:6] == ["-", "0", "-"] for row in rows)


wait_for(offsets_caught_up)
assert history(duplicate) == initial

# Interrupt MongoDB with the consumer still running. The replacement read model
# must catch up without an offset being committed ahead of a successful write.
dc("kill", "mongo")
pending = [prefix + "-recovery-" + str(index) for index in range(50)]
try:
    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(order, pending))
    assert codes == [201] * len(pending), codes
    assert request(ops + "/health")[0] != 200
finally:
    start = time.monotonic()
    dc("start", "mongo")
wait_for(lambda: all(len(history(key)) == 1 for key in pending))
recovery_seconds = round(time.monotonic() - start, 2)
assert history(duplicate) == initial

# Use a fresh consumer group and database to replay the retained Kafka history.
# The original projection and source databases remain available for inspection.
rebuild = "ops_replay_" + prefix
backup_group = "wg-ops-replay-" + prefix
name = args.project + "-replay-" + prefix
start = time.monotonic()
try:
    dc("run", "--detach", "--no-deps", "--name", name,
       "-e", "KAFKA_GROUP=" + backup_group, "-e", "MONGO_DATABASE=" + rebuild, "ops")
    mongo_check = (
        f'const rows = db.getSiblingDB("{rebuild}").receipts; '
        f'print(rows.countDocuments({{_id: {{$regex: "^{prefix}-recovery-"}}}})); '
        f'print(rows.countDocuments({{_id: "{duplicate}"}}));'
    )

    def rebuilt():
        result = dc("exec", "-T", "mongo", "mongosh", "--quiet", "--file", "/dev/stdin", input=mongo_check,
                    capture_output=True, text=True)
        return result.stdout.split() == [str(len(pending)), "1"]

    wait_for(rebuilt)
    replay_seconds = round(time.monotonic() - start, 2)
finally:
    subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True)

print(json.dumps({
    "concurrent_identical_http_requests": 100,
    "conflicting_http_requests_rejected": 1,
    "duplicate_kafka_deliveries": 100,
    "unique_receipts_for_duplicate_order": 1,
    "orders_projected_after_mongodb_restart": len(pending),
    "seconds_restart_to_all_projected": recovery_seconds,
    "orders_rebuilt_from_kafka": len(pending) + 1,
    "seconds_rebuild": replay_seconds,
}))
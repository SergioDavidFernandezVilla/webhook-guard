"""Measure authenticated-free synthetic orders inside the isolated kind lab."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import math
import statistics
import subprocess
import threading
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


K = ["kubectl", "-n", "wg-observability"]
ORDERS = "http://wg-observe-control-plane:30087"
GRAFANA = "http://wg-observe-control-plane:30300"
K6_IMAGE = "grafana/k6:1.0.0"
POST_METRIC = (
    'sum(http_server_request_duration_seconds_count'
    '{service_name="webhook-guard-orders",http_request_method="POST",http_route="/orders"})'
)


def kube(*command, **kwargs):
    return subprocess.run(K + list(command), check=True, text=True, encoding="utf8",
                          capture_output=True, timeout=180, **kwargs).stdout


def http(url, body=None):
    data = json.dumps(body).encode() if body else None
    with urlopen(Request(url, data=data, headers={"Content-Type": "application/json"}), timeout=3) as response:
        return response.status, response.read()


def get_json(url):
    return json.loads(http(url)[1])


def wait_for(check, description, timeout=100):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.4)
    raise TimeoutError(description)


def counts(prefix):
    result = kube("exec", "-i", "wg-pg-0", "--", "psql", "-X", "-At", "-U", "webhook",
                  "-d", "webhook_guard", "-v", "prefix=" + prefix, "-f", "-", input="""
        SELECT count(*), count(o.order_id), count(o.published_at), count(i.order_id)
        FROM purchase_orders p
        LEFT JOIN orders_outbox o USING (order_id)
        LEFT JOIN orders_inbox i USING (order_id)
        WHERE left(p.order_id, length(:'prefix')) = :'prefix';
    """)
    return tuple(map(int, result.strip().split("|")))


def run_load(iterations):
    key = uuid4().hex
    prefix = "lab" + key + "load"
    job = "load-" + key[:12]
    config = {
        "apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": job},
        "spec": {
            "backoffLimit": 0, "activeDeadlineSeconds": 150,
            "template": {"spec": {
                "restartPolicy": "Never", "automountServiceAccountToken": False,
                "containers": [{
                    "name": "k6", "image": K6_IMAGE,
                    "args": ["run", "--quiet", "--no-color", "/bench/k6.js"],
                    "env": [
                        {"name": "BASE_URL", "value": "http://wg-orders:8080"},
                        {"name": "PREFIX", "value": prefix},
                        {"name": "ITERATIONS", "value": str(iterations)},
                    ],
                    "volumeMounts": [{"name": "scenario", "mountPath": "/bench", "readOnly": True}],
                }],
                "volumes": [{"name": "scenario", "configMap": {"name": "wg-benchmark"}}],
            }},
        },
    }
    kube("create", "-f", "-", input=json.dumps(config))

    def completed():
        status = json.loads(kube("get", "job", job, "-o", "json"))["status"]
        if status.get("failed"):
            raise RuntimeError(kube("logs", "job/" + job))
        return status.get("succeeded") == 1

    try:
        wait_for(completed, "k6 job did not complete", timeout=150)
        logs = kube("logs", "job/" + job)
        raw = json.loads(next(line for line in logs.splitlines() if line.startswith("{")))
        metrics = raw["metrics"]
        assert metrics["iterations"]["values"]["count"] == iterations, raw
        assert metrics["http_req_failed"]["values"]["rate"] == 0, raw
        wait_for(lambda: counts(prefix) == (iterations,) * 4, "k6 orders did not all reach the inbox")
        return prefix, {
            "orders": iterations,
            "http_p95_ms": round(metrics["http_req_duration"]["values"]["p(95)"], 3),
            "requests_per_second": round(metrics["http_reqs"]["values"]["rate"], 2),
            "received_orders": iterations,
            "failed_http": 0,
        }
    finally:
        kube("delete", "job", job, "--wait=false")


def ready_pods():
    pods = json.loads(kube("get", "pods", "-l", "app=wg-orders", "-o", "json"))["items"]
    return {item["metadata"]["name"] for item in pods if not item["metadata"].get("deletionTimestamp")
            and any(c["type"] == "Ready" and c["status"] == "True"
                    for c in item["status"].get("conditions", []))}


def pod_recovery():
    before = ready_pods()
    assert len(before) == 2, before
    victim = sorted(before)[0]
    health = []
    stop = threading.Event()

    def monitor():
        while not stop.is_set():
            try:
                ok = http(ORDERS + "/actuator/health/readiness")[0] == 200
            except (URLError, OSError):
                ok = False
            health.append(ok)
            stop.wait(0.15)

    minimum = 2

    def replaced():
        nonlocal minimum
        after = ready_pods()
        minimum = min(minimum, len(after))
        return len(after) == 2 and victim not in after and len(after & before) == 1

    poller = threading.Thread(target=monitor)
    poller.start()
    try:
        started = time.monotonic()
        kube("delete", "pod", victim, "--wait=false")
        wait_for(replaced, "Orders replica did not recover")
        seconds = round(time.monotonic() - started, 3)
    finally:
        stop.set()
        poller.join()
    assert minimum >= 1 and any(health), (minimum, health)
    return {"seconds_to_two_ready": seconds, "min_ready_sampled": minimum,
            "readiness_get_samples": len(health), "failed_readiness_get_samples": health.count(False)}


def kafka_offsets():
    offsets = kube("exec", "wg-kafka-0", "--", "/opt/kafka/bin/kafka-get-offsets.sh",
                   "--bootstrap-server", "localhost:9092", "--topic", "wg.orders.v1")
    rows = [int(line.rsplit(":", 1)[1]) for line in offsets.splitlines() if line.startswith("wg.orders.v1:")]
    assert len(rows) == 3, offsets
    return sum(rows)


def kafka_recovery(size, previous, previous_count):
    before = kafka_offsets()
    prefix = "lab" + uuid4().hex + "fault"
    kube("scale", "statefulset/wg-kafka", "--replicas=0")
    try:
        kube("wait", "--for=delete", "pod/wg-kafka-0", "--timeout=80s")
        def submit(index):
            return http(ORDERS + "/orders", {"id": prefix + str(index), "amountMinor": 1200, "currency": "USD"})[0]
        with ThreadPoolExecutor(max_workers=12) as pool:
            assert list(pool.map(submit, range(size))) == [201] * size
        during = counts(prefix)
        assert during == (size, size, 0, 0), during
    finally:
        started = time.monotonic()
        kube("scale", "statefulset/wg-kafka", "--replicas=1")

    wait_for(lambda: counts(prefix) == (size,) * 4, "Accepted orders did not recover after Kafka restart", timeout=160)
    seconds = round(time.monotonic() - started, 3)
    after = kafka_offsets()
    assert after >= before + size, (before, after)
    assert counts(previous) == (previous_count,) * 4
    return {"accepted_while_kafka_offline": size, "pending_at_restart": during[1] - during[2],
            "verified_receipts": size, "seconds_to_all_receipts": seconds,
            "kafka_end_offsets_before": before, "kafka_end_offsets_after": after}


@contextmanager
def forward(name, ports):
    process = subprocess.Popen(K + ["port-forward", "service/" + name, ports],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        process.terminate()
        process.wait(timeout=5)


def verify_telemetry():
    with forward("wg-prometheus", "19090:9090"), forward("wg-tempo", "13200:3200"):
        def metric():
            try:
                query = get_json("http://127.0.0.1:19090/api/v1/query?" + urlencode({"query": POST_METRIC}))
                value = float(query["data"]["result"][0]["value"][1])
                return int(value) if math.isfinite(value) and value > 0 else None
            except (URLError, OSError, IndexError):
                return None

        def trace():
            try:
                query = get_json("http://127.0.0.1:13200/api/search?" + urlencode(
                    {"q": '{ resource.service.name = "webhook-guard-orders" && span.http.route = "/orders" }', "limit": 5}
                ))
                return query.get("traces", [])
            except (URLError, OSError):
                return None

        exported = wait_for(metric, "Prometheus did not return OpenTelemetry POST counts")
        traces = wait_for(trace, "Tempo did not return matching order traces")
    dashboard = get_json(GRAFANA + "/api/dashboards/uid/wg-orders")
    assert dashboard["dashboard"]["title"] == "Webhook Guard Orders"
    datasource = get_json(GRAFANA + "/api/datasources/uid/wg-prometheus")
    assert datasource["type"] == "prometheus"
    assert get_json(GRAFANA + "/api/datasources/uid/wg-tempo")["type"] == "tempo"
    return {"prometheus_post_orders_counter": exported, "tempo_matching_traces_sample": len(traces),
            "grafana_dashboard_provisioned": True, "grafana_datasources": ["Prometheus", "Tempo"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=1000)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--fault-orders", type=int, default=200)
    args = parser.parse_args()
    if not (1 <= args.runs <= 5 and 20 <= args.iterations <= 5000 and 1 <= args.fault_orders <= 1000):
        parser.error("Use 1–5 runs, 20–5000 orders per run, and 1–1000 fault orders")
    loads = [run_load(args.iterations) for _ in range(args.runs)]
    runs = [result for _, result in loads]
    telemetry = verify_telemetry()
    pod = pod_recovery()
    kafka = kafka_recovery(args.fault_orders, loads[-1][0], args.iterations)
    print(json.dumps({"k6_vus": 20, "load": runs,
                      "median_http_p95_ms": round(statistics.median(run["http_p95_ms"] for run in runs), 3),
                      "pod_recovery": pod, "kafka_recovery": kafka, "telemetry": telemetry}, indent=2))
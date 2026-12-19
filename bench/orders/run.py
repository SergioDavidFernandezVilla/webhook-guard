"""Run only in the dedicated local wgbench6 Compose lab."""
import concurrent.futures
import http.client
import json
import math
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter

DC = "docker compose -p wgbench6 -f docker-compose.yml -f compose.orders.yml".split()
local = threading.local()
clock = time.perf_counter
prefix = "lab" + uuid.uuid4().hex


def compose(*args):
    return subprocess.check_output(DC + list(args), text=True, timeout=90).strip()


def request(key, amount=1200, read=False):
    if not hasattr(local, "http"):
        local.http = http.client.HTTPConnection("127.0.0.1", 18087, timeout=15)
    start = clock()
    if read:
        local.http.request("GET", "/orders/" + key)
    else:
        local.http.request("POST", "/orders", json.dumps(
            dict(id=key, amountMinor=amount, currency="USD")), {"Content-Type": "application/json"})
    response = local.http.getresponse()
    body = response.read()
    return response.status, (clock() - start) * 1000, body


def counts(tag):
    sql = f"""SELECT count(*), count(b.order_id), count(published_at), count(received_at)
              FROM purchase_orders o LEFT JOIN orders_outbox b USING(order_id)
              LEFT JOIN orders_inbox i USING(order_id) WHERE o.order_id LIKE '{prefix}{tag}%'"""
    return list(map(int, compose("exec", "-T", "postgres", "psql", "-U", "webhook",
                                "-d", "webhook_guard", "-Atc", sql).split("|")))


def drain(tag, n, start):
    while clock() - start < 150:
        totals = counts(tag)
        if totals == [n] * 4:
            return round(clock() - start, 3)
        time.sleep(.25)
    raise RuntimeError(totals)


def run(pool, tag, size, duplicate=False, offline=False):
    start = clock()
    rows = list(pool.map(lambda i: request(prefix + tag + str(0 if duplicate else i)), range(size)))
    elapsed = clock() - start
    times = sorted(row[1] for row in rows)
    codes = Counter(row[0] for row in rows)
    expected = {201: 1, 200: size - 1} if duplicate else {201: size}
    assert codes == expected, codes
    result = dict(status=codes, http_seconds=round(elapsed, 3), rps=round(size / elapsed, 2),
                  ms={p: round(times[math.ceil(size*p/100)-1], 2) for p in (50, 95, 99)})
    if not offline:
        result["seconds_from_start_to_verified_drain"] = drain(tag, 1 if duplicate else size, start)
    result["orders_outbox_published_inbox"] = counts(tag)
    return result


def main():
    report = dict(run=prefix, workers=20)
    for _ in range(90):
        try:
            if request(prefix, read=True)[0] == 404:
                break
        except OSError:
            local.http.close()
        time.sleep(1)
    else:
        raise RuntimeError("orders unavailable")
    assert request(prefix, 0)[0] == 400
    with concurrent.futures.ThreadPoolExecutor(20) as pool:
        run(pool, "warm", 200)
        report["unique"] = [run(pool, tag, 2000) for tag in "abc"]
        report["duplicate"] = run(pool, "dup", 1000, duplicate=True)
        assert request(prefix + "dup0", 1300)[0] == 409
        assert json.loads(request(prefix + "dup0", read=True)[2])["received_at"]
        print("Baseline and duplicate checks passed", file=sys.stderr, flush=True)
        if "--fault" in sys.argv:
            try:
                compose("stop", "kafka")
                report["offline"] = run(pool, "down", 200, offline=True)
                assert counts("down") == [200, 200, 0, 0]
                compose("kill", "-s", "SIGKILL", "orders")
            finally:
                start = clock()
                compose("start", "kafka", "orders")
            report["restart_to_drain_s"] = drain("down", 200, start)
            report["after_restart"] = counts("down")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

"""Run only against the isolated wgk6 Compose lab; never removes volumes."""
import json
import pathlib
import subprocess
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[2]
DC = "docker compose -p wgk6 -f docker-compose.yml -f compose.orders.yml".split()
CLOCK = time.perf_counter
prefix = "lab" + uuid.uuid4().hex


def run(args, timeout=100):
    return subprocess.check_output(args, cwd=ROOT, text=True, timeout=timeout).strip()


def compose(*args):
    return run(DC + list(args))


def counts(tag):
    sql = f"""SELECT count(*), count(b.order_id), count(published_at), count(received_at)
              FROM purchase_orders o LEFT JOIN orders_outbox b USING(order_id)
              LEFT JOIN orders_inbox i USING(order_id) WHERE o.order_id LIKE '{prefix}{tag}%'"""
    return list(map(int, compose("exec", "-T", "postgres", "psql", "-U", "webhook",
                                "-d", "webhook_guard", "-Atc", sql).split("|")))


def verified(tag, expected, started):
    while CLOCK() - started < 180:
        if counts(tag) == [expected]*4:
            return round(CLOCK()-started, 3)
        time.sleep(.25)
    raise RuntimeError(f"Incomplete delivery for {tag}")


def load(tag, n, duplicate=False, offline=False):
    scenario = ROOT/"bench/orders/k6.js"
    start = CLOCK()
    args = ["docker", "run", "--rm", "--network", "wgk6_default",
            "--mount", f"type=bind,source={scenario},target=/scenario.js,readonly",
            "--env", f"PREFIX={prefix}{tag}", "--env", f"ITERATIONS={n}",
            "--env", f"DUPLICATE={int(duplicate)}", "grafana/k6:1.0.0",
            "run", "--quiet", "/scenario.js"]
    raw = json.loads(run(args, timeout=135))
    m = raw["metrics"]
    result = dict(requests=m["http_reqs"]["values"]["count"],
                  rps=round(m["http_reqs"]["values"]["rate"], 2),
                  ms=m["http_req_duration"]["values"],
                  status_checks=m["checks"]["values"])
    if not offline:
        result["launch_to_verified_receipts_s"] = verified(tag, 1 if duplicate else n, start)
    expected = [n,n,0,0] if offline else [1 if duplicate else n]*4
    result["counts"] = counts(tag)
    assert result["counts"] == expected, result
    return result


def main():
    load("warm", 200)
    report = dict(tool="Grafana k6 1.0.0", vus=20, bursts=[load(tag,2000) for tag in ["one","two","three"]],
                  duplicate=load("dupe",1000,duplicate=True))
    print("Load and duplicate checks passed", flush=True)
    try:
        compose("stop","kafka")
        report["offline"]=load("down",200,offline=True)
        compose("kill","-s","SIGKILL","orders")
    finally:
        start = CLOCK()
        compose("start","kafka","orders")
    report["restart_to_200_receipts_s"]=verified("down",200,start)
    report["after_restart"]=counts("down")
    (ROOT/"docs/orders-k6-run.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()

"""Replace one pod on the disposable local Kind cluster and time readiness."""
import json
import subprocess
import time

K = ["kubectl", "--kubeconfig", "../wgbench6.config", "--context", "kind-wgbench6"]


def kube(*args):
    return subprocess.check_output(K + list(args), text=True, timeout=120)


def ready():
    pods = json.loads(kube("get", "pods", "-l", "app=wg-orders", "-o", "json"))
    return [p["metadata"]["name"] for p in pods["items"]
            if not p["metadata"].get("deletionTimestamp")
            and any(c["type"] == "Ready" and c["status"] == "True"
                    for c in p["status"].get("conditions", []))]


before = ready()
assert len(before) == 2
start = time.perf_counter()
kube("delete", "pod", before[0], "--wait=false")
minimum = 2
while time.perf_counter() - start < 120:
    after = ready()
    minimum = min(minimum, len(after))
    if len(after) == 2 and before[0] not in after:
        print(json.dumps(dict(before=before, after=after, min_ready_sampled=minimum,
                              seconds=round(time.perf_counter() - start, 3)), indent=2))
        break
    time.sleep(.5)
else:
    raise RuntimeError("Replica did not recover")

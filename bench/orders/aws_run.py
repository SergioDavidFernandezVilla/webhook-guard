import concurrent.futures
import importlib.util
import json
import os
import pathlib
import subprocess
import time

lab=pathlib.Path(os.environ['WG_LAB_OUTPUT']).resolve()
repo=pathlib.Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('base', repo/'bench/orders/run.py')
base=importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
k=['kubectl','--context','webhook-guard-lab','-n','wg-lab']

def kub(*args):
    return subprocess.check_output(k+list(args),text=True,timeout=280).strip()

def shim(*args):
    assert args[:3]==('exec','-T','postgres')
    return kub('exec','deploy/postgres','--',*args[3:])

base.compose=shim

def scale(service,size):
    kub('scale','deployment/'+service,f'--replicas={size}')

def wait_empty(service):
    start=time.monotonic()
    while time.monotonic()-start<100:
        if not kub('get','pods','-l','app='+service,'-o','name'):
            return
        time.sleep(1)
    raise RuntimeError('pods did not terminate')

def ready():
    rows=json.loads(kub('get','pods','-l','app=wg-orders','-o','json'))['items']
    return {r['metadata']['name'] for r in rows if not r['metadata'].get('deletionTimestamp')
            and any(c['type']=='Ready' and c['status']=='True' for c in r['status'].get('conditions',[]))}

results={}
def save():
    (lab/'aws-run.json').write_text(json.dumps(results,indent=2),encoding='utf-8')

with (lab/'forward.log').open('w') as portlog:
    pf=subprocess.Popen(k+['port-forward','svc/wg-orders','18087:8080'],
                        stdout=portlog,stderr=subprocess.STDOUT)
    try:
        for _ in range(30):
            if 'Forwarding from 127.0.0.1:18087' in (lab/'forward.log').read_text():
                break
            if pf.poll() is not None:
                raise RuntimeError('Port-forward failed')
            time.sleep(1)
        assert base.request(base.prefix,0)[0]==400
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            base.run(pool,'warm',200)
            results['unique']=[base.run(pool,letter,2000) for letter in 'abc']
            results['duplicate']=base.run(pool,'dup',1000,duplicate=True)
            assert base.request(base.prefix+'dup0',1300)[0]==409
            save()
            scale('kafka',0)
            wait_empty('kafka')
            results['offline']=base.run(pool,'down',200,offline=True)
            assert base.counts('down')==[200,200,0,0]
            save()
        scale('wg-orders',0)
        wait_empty('wg-orders')
        start=base.clock()
        scale('kafka',1)
        kub('rollout','status','deployment/kafka','--timeout=150s')
        kub('exec','deploy/kafka','--','/opt/kafka/bin/kafka-topics.sh','--bootstrap-server','localhost:9092',
            '--create','--if-not-exists','--topic','wg.orders.v1','--partitions','3','--replication-factor','1')
        scale('wg-orders',2)
        results['restart_to_drain_s']=base.drain('down',200,start)
        results['after_restart']=base.counts('down')
        kub('rollout','status','deployment/wg-orders','--timeout=150s')
        save()
        before=ready()
        assert len(before)==2
        victim=sorted(before)[0]
        start=base.clock()
        kub('delete','pod',victim,'--wait=false')
        minimum=2
        while base.clock()-start<150:
            after=ready()
            minimum=min(minimum,len(after))
            if len(after)==2 and victim not in after:
                results['pod_recovery_s']=round(base.clock()-start,3)
                results['pod_min_ready']=minimum
                break
            time.sleep(.5)
        else:
            raise RuntimeError('A replica did not recover')
        save()
    finally:
        pf.terminate()
print(json.dumps(results,indent=2))

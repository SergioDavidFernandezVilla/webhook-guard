import json, pathlib, re, secrets, subprocess, sys

repo = pathlib.Path(__file__).resolve().parents[2]
image = sys.argv[1]
k = ["kubectl", "--context", "webhook-guard-lab", "-n", "wg-lab"]

def kub(*args, data=None):
    return subprocess.check_output(k+list(args), text=True, input=data, timeout=270)

def apply(obj):
    kub("apply", "--server-side", "-f", "-", data=json.dumps(obj))

def service(name, port):
    apply(dict(apiVersion="v1", kind="Service", metadata=dict(name=name), spec=dict(
        selector={"app":name}, ports=[dict(port=port)])))

def deployment(name, image, variables, port, resources, probe=None):
    c=dict(name=name, image=image, env=[dict(name=x,value=y) for x,y in variables.items()],
           ports=[dict(containerPort=port)], resources={"requests":resources})
    if probe:
        c["readinessProbe"]=dict(tcpSocket={"port":port},periodSeconds=3,timeoutSeconds=2)
    apply(dict(apiVersion="apps/v1",kind="Deployment",metadata=dict(name=name),spec=dict(
        replicas=1,selector={"matchLabels":{"app":name}},template=dict(metadata={"labels":{"app":name}},
            spec={"containers":[c]}))))

kub("create","namespace","wg-lab")
pw = secrets.token_urlsafe(32)
pg = dict(POSTGRES_USER="webhook",POSTGRES_DB="webhook_guard",POSTGRES_PASSWORD=pw)
apply(dict(apiVersion="v1",kind="Secret",metadata=dict(name="orders-runtime"),stringData=dict(
    SPRING_DATASOURCE_URL="jdbc:postgresql://postgres:5432/webhook_guard",
    SPRING_DATASOURCE_USERNAME="webhook", SPRING_DATASOURCE_PASSWORD=pw,
    SPRING_KAFKA_BOOTSTRAP_SERVERS="kafka:9092")))
apply(dict(apiVersion="v1",kind="Secret",metadata=dict(name="pg-auth"),stringData=pg))
service("postgres",5432)
apply(dict(apiVersion="apps/v1",kind="Deployment",metadata=dict(name="postgres"),spec=dict(
    replicas=1,selector={"matchLabels":{"app":"postgres"}},template=dict(
    metadata={"labels":{"app":"postgres"}},spec={"containers":[dict(name="postgres",image="postgres:17-alpine",
    envFrom=[{"secretRef":{"name":"pg-auth"}}],resources={"requests":{"cpu":"150m","memory":"200Mi"}},
    readinessProbe={"exec":{"command":["pg_isready","-U","webhook","-d","webhook_guard"]}})]}))))
service("kafka",9092)
settings=dict(re.findall(r'^\s+(KAFKA_[A-Z_]+):\s*(.+)$',(repo/'compose.orders.yml').read_text(),flags=re.M))
settings={k:v.strip('"') for k,v in settings.items()}
settings["KAFKA_CONTROLLER_QUORUM_VOTERS"]="1@localhost:9093"
settings["KAFKA_HEAP_OPTS"]="-Xms256m -Xmx512m"
settings["KAFKA_AUTO_CREATE_TOPICS_ENABLE"]="false"
deployment("kafka","apache/kafka:3.9.1",settings,9092,{"cpu":"300m","memory":"640Mi"},
           ["/opt/kafka/bin/kafka-topics.sh","--bootstrap-server","localhost:9092","--list"])
kub("rollout","status","deployment/postgres","--timeout=180s")
for f in sorted((repo/'migrations').glob('*.up.sql')):
    kub("exec","-i","deployment/postgres","--","psql","-v","ON_ERROR_STOP=1","-U","webhook","-d","webhook_guard",data=f.read_text())
kub("rollout","status","deployment/kafka","--timeout=180s")
manifest=(repo/'deploy/orders/app.yaml').read_text().replace('wg-orders:local',image)
kub("apply","-f","-",data=manifest)
print(kub("rollout","status","deployment/wg-orders","--timeout=220s"))

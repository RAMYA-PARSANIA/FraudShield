# FraudShield

Real-time credit card fraud detection with an automated MLOps pipeline.

A FastAPI service scores card transactions as genuine or fraudulent, a simulator streams live
traffic, and analysts work the alerts in a web console. Every push to GitHub
retrains the model, checks its quality, scans for leaked secrets and vulnerable packages, publishes
Docker images and rolls them out to Kubernetes without downtime. Logs from every pod flow into
the ELK stack, where a Kibana dashboard tracks fraud trends, latency, model versions and autoscaling.

## Architecture

```mermaid
flowchart LR
    dev[git push] --> gh[GitHub]
    gh -- webhook via ngrok --> jenkins[Jenkins]
    vault[(HashiCorp Vault)] -. Docker Hub token .-> jenkins
    jenkins -- images --> hub[(Docker Hub)]
    jenkins -- ansible-playbook --> k8s

    subgraph k8s[Kubernetes - Minikube]
        sim[simulator] --> api[fraud-api pods<br/>autoscaled 2-8]
        api --> redis[(Redis)]
        fb[Filebeat]
    end
    hub -. pull .-> k8s

    fb --> ls[Logstash] --> es[(Elasticsearch)] --> kb[Kibana]
```

### Pipeline

| Stage | What happens | Stops the release when |
|---|---|---|
| Secret scan | gitleaks scans every commit | a credential is found in history |
| Unit tests | pytest, results published in Jenkins | any test fails |
| Train model | generate transactions, train three candidate models, keep the best | |
| Model quality gate | compare against thresholds and against the model in production | precision or recall too low, or worse than production |
| Build images | API and simulator images tagged `<build>-<commit>` | |
| Image scan | Trivy scans both images | a fixable critical vulnerability is found |
| Push to Docker Hub | credentials read from Vault at run time | |
| Deploy | Ansible roles roll out to Kubernetes and confirm the new build is serving | the rollout or health check fails |

### Model

Training data comes from `ml/generate_data.py`, which models 2,000 cardholders across Indian
cities and four fraud patterns: card testing, account takeover, cloned cards and fraud that mimics
normal spending. Logistic regression, random forest and gradient boosting are trained on the same
split; the one with the best validation average precision is kept and its decision threshold is tuned
for F1. Each model is versioned as `<semver>-<git commit>`, and the version is attached to every
prediction, shown on the dashboard and indexed in Kibana.

### Analyst console

Analysts create an account and sign in; passwords are hashed with scrypt and sessions are kept in
Redis, so every pod recognises them. Five failed sign-ins lock an account for five minutes.

| Page | What it does |
|---|---|
| Overview | live transactions with score, decision and risk signals; totals, throughput and latency |
| Review queue | every flagged transaction opens a case; review it against the card's recent activity, then confirm fraud (optionally blocking the card) or mark it legitimate, with a note |
| Cards | look up a card's recent transactions; block or unblock it. Payments on a blocked card are declined immediately |
| Check transaction | score hand-entered details without recording them |
| Model | candidate comparison from training, the serving model's metrics, and live precision from analyst reviews |

Reviewed cases export as a labelled CSV (`/api/reviews.csv`) for the next training set. Reviews,
blocks, sign-ins and exports are logged as `audit` events and indexed in `fraudshield-app-*`.

## Repository layout

```
app/            FastAPI service, analyst console (app/static), accounts, JSON logging
ml/             data generator, training, quality gate, model wrapper, config.yaml
simulator/      live traffic generator (normal and "Black Friday" surge modes)
tests/          pytest suite
ansible/        deploy.yml, traffic.yml and roles: cluster, redis, fraud_api,
                autoscaling, simulator, log_shipping
vault/          Vault server config, Jenkins policy, setup and unseal scripts
elk/            Elasticsearch, Logstash, Kibana stack and the saved dashboard
Dockerfile      API image; simulator/Dockerfile for the simulator image
Jenkinsfile     CI/CD pipeline
```

## Running it

Requirements: Docker, Minikube, kubectl, Ansible with `kubernetes.core`, Python 3.14, Jenkins,
HashiCorp Vault, ngrok.

### Locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m ml.generate_data && python -m ml.train && python -m ml.evaluate
pytest

docker compose up --build -d          # API + console on http://localhost:8000, Redis, simulator
```

To run one part of the test suite, e.g. the store: `pytest tests/test_store.py -q`.

### Configuration

Everything is set through environment variables, and every one has a default that works locally.

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `REDIS_URL` | API | unset | shared state for all pods; when unset, an in-memory store is used (local runs, tests) |
| `MODEL_PATH` | API | `artifacts/model.joblib` | trained model to serve |
| `APP_VERSION` | API | `dev` | build shown on the dashboard and in logs |
| `POD_NAME` | API | hostname | pod name attached to each prediction |
| `LOG_LEVEL` | API | `INFO` | log verbosity |
| `GIT_COMMIT` | training | `git rev-parse HEAD` | commit hash added to the model version (set by Jenkins) |
| `API_URL`, `RATE`, `MODE` | simulator | `http://localhost:8000`, `5`, `normal` | target, transactions per second, `normal` or `surge` |
| `SURGE_FACTOR`, `FRAUD_RATE` | simulator | `10`, `0.02` | rate multiplier in surge mode, share of fraudulent transactions |
| `CUSTOMERS`, `CONCURRENCY` | simulator | `2000`, `50` | simulated cardholders, requests in flight at once |

### Kubernetes

```bash
minikube start
minikube addons enable metrics-server
cd ansible
ansible-playbook deploy.yml -e registry_user=<docker hub user> -e image_tag=<tag>
```

The console is served at `http://$(minikube ip):30080`.

### Logging

```bash
docker compose -f elk/docker-compose.yml up -d    # start after Minikube
```

Kibana runs at `http://localhost:5601`; the **FraudShield: live fraud monitoring** dashboard is
imported automatically. Filebeat (deployed by the `log_shipping` role) reads the logs of every pod in
the `fraudshield` namespace and sends them to Logstash on the Minikube network. Logstash parses the
JSON lines and writes three daily indices:

| Index | Contents |
|---|---|
| `fraudshield-predictions-*` | every scored transaction: amount, score, decision, risk signals, model version, pod, latency |
| `fraudshield-simulator-*` | ground truth from the simulator: whether each fraud was caught or missed |
| `fraudshield-app-*` | service start-ups, requests, analyst audit events, warnings and errors |

Elasticsearch and Kibana listen on `localhost` only, Logstash only on the Minikube network, and
telemetry and automatic downloads are switched off.

### Secrets

Vault runs as service on `127.0.0.1:8200`. `vault/configure.sh` enables the KV store, the
read-only `jenkins` policy and the AppRole Jenkins logs in with. After a restart, unseal it with
`vault/unseal.sh`. The Docker Hub token is stored at `secret/fraudshield/dockerhub`.

### Jenkins

- Plugins: Pipeline, Git, GitHub, HashiCorp Vault
- Credential `vault-approle` (Vault App Role Credential) with the role and secret ID from
  `vault/configure.sh --new-secret-id`
- Pipeline job from SCM with **GitHub hook trigger for GITScm polling**
- GitHub webhook: `https://<ngrok domain>/github-webhook/`, forwarded with `ngrok http 8080`

### Starting and stopping

Jenkins, Vault and Docker run as system services and start on boot. The rest is started by hand:

```bash
minikube start                                     # API, Redis, simulator and Filebeat come back up
vault/unseal.sh                                    # Vault starts sealed after every restart
docker compose -f elk/docker-compose.yml up -d     # Elasticsearch, Logstash, Kibana
ngrok http 8080 --url=<ngrok domain>               # GitHub webhook to Jenkins; keep it running
```

| Service | Address |
|---|---|
| Analyst console | `http://$(minikube ip):30080` |
| Kibana | `http://localhost:5601` |
| Jenkins | `http://localhost:8080` |
| Vault | `http://127.0.0.1:8200` |

To stop, end ngrok with Ctrl+C, then:

```bash
docker compose -f elk/docker-compose.yml stop      # keeps indices and the saved dashboard
minikube stop
sudo systemctl stop jenkins vault                  # optional
```

Redis keeps its data in memory, so restarting the cluster clears accounts, cases and blocked cards;
logs stay in Elasticsearch.

Controlling traffic while the cluster runs:

```bash
kubectl -n fraudshield scale deploy simulator --replicas=0    # pause traffic (1 to resume)
(cd ansible && ansible-playbook traffic.yml -e mode=surge)    # Black Friday surge
(cd ansible && ansible-playbook traffic.yml -e mode=normal)   # back to normal
kubectl -n fraudshield get hpa -w                             # watch the autoscaler
```

## Demo

| Scenario | How |
|---|---|
| Live update without downtime | change the app, push; refresh the console during the rollout |
| Stop a compromised card | confirm a case with "Block card" ticked; the card's next payment shows as declined |
| Black Friday surge | `cd ansible && ansible-playbook traffic.yml -e mode=surge`, then `kubectl -n fraudshield get hpa -w` |
| Quality gate blocks a weaker model | raise `quality_gate.min_recall` in `ml/config.yaml` above the current recall (or weaken the candidates), push |
| Back to normal traffic | `cd ansible && ansible-playbook traffic.yml -e mode=normal` |

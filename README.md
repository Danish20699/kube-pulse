# kube-pulse

Cloud-native **FastAPI HTTP uptime prober & live Kubernetes probe monitor** built end-to-end to demonstrate **DevSecOps CI/CD**, **hardened containers**, **Kubernetes + Helm + HPA autoscaling**, and **Terraform AWS IaC**.

- **CI/CD & DevSecOps:** GitHub Actions, Ruff, Bandit, Pytest, Trivy (Scan-before-Push), GHCR
- **Containers:** Multi-stage `Dockerfile`, non-root UID `10001`, Uvicorn PID 1, `pip`/`ensurepip` stripped
- **Orchestration:** Kubernetes (`v1.36.1`), Helm (`v4.3.3`), ConfigMap/Secret, probes, rolling updates, `metrics-server`, HPA (`oha`)
- **Cloud IaC:** Terraform (`v1.17.3`), AWS VPC, Public Subnet, IGW, Route Table, Security Group (no SSH `22`), least-privilege SSM IAM Role, EC2 (`IMDSv2` + encrypted `gp3`)

---

## Architecture Overview

### 1. Application & Kubernetes Probes
```mermaid
flowchart LR
    User["Client / oha / Browser"] -->|"GET /dashboard"| UI["1-Page Status UI (static HTML)"]
    User -->|"GET /"| Root["GET / (version, instance)"]
    User -->|"POST /targets"| Targets["Target Store (in-memory per-pod)"]
    User -->|"GET /checks"| Checks["Async httpx Prober (3s timeout)"]
    Checks --> Targets
    Checks --> External["HTTP/HTTPS Target URLs"]
    Kubelet["Kubelet"] -->|"Liveness"| Healthz["GET /healthz (always 200)"]
    Kubelet -->|"Readiness"| Readyz["GET /readyz (200 or 503)"]
    Readyz -->|"PING (1.5s timeout)"| Redis[("Redis Service")]
    Prom["Prometheus"] -->|"Scrape"| Metrics["GET /metrics"]
```

### 2. DevSecOps CI/CD Pipeline (GitHub Actions -> Trivy -> GHCR)
```mermaid
flowchart LR
    Event["Push main / PR"] --> Ruff["Ruff lint + format"]
    subgraph Job1["Job 1: quality (contents: read)"]
        direction TB
        Ruff --> Bandit["Bandit SAST (app/)"]
        Bandit --> Pytest["Pytest (9 offline tests)"]
    end
    subgraph Job2["Job 2: build-scan-push (packages: write)"]
        direction TB
        Build["Buildx local load"] --> Trivy["Trivy CVE scan (HIGH/CRITICAL)"]
        Trivy -->|"Exit 0 + main"| Push["Push immutable sha-XXXX to GHCR"]
    end
    Pytest -->|"needs: quality"| Build
    Trivy -.->|"Fixable CVE"| Fail["Block Release"]
```

### 3. Kubernetes + Helm + HPA Architecture
```mermaid
flowchart LR
    Load["oha / Client"] --> Svc["Service: kube-pulse (:80 -> :8000)"]
    Svc -->|"Ready pods only"| Pod1["Pod 1 (non-root 10001)"]
    Svc -->|"Ready pods only"| Pod2["Pod 2..5 (HPA scaled)"]
    CM["ConfigMap (APP_VERSION)"] -.->|"envFrom"| Pod1
    Sec["Secret (REDIS_URL)"] -.->|"envFrom"| Pod1
    Pod1 -->|"PING :6379"| Redis[("Redis Deployment + Service")]
    MS["metrics-server"] -->|"CPU %"| HPA["HPA (min 2, max 5 @ 50% CPU)"]
    HPA -.->|"Scale"| Deploy["Deployment: kube-pulse"]
    Deploy --> Pod1
    Deploy --> Pod2
```

### 4. Terraform AWS Infrastructure (`ap-southeast-2`)
```mermaid
flowchart LR
    Internet["Browser / Client"] -->|"HTTP :80"| IGW["Internet Gateway"]
    IGW --> RT["Public Route Table"]
    RT --> SG["Security Group (TCP 80 only)"]
    SG --> EC2["EC2 t3.micro (Public Subnet 10.0.1.0/24)"]
    IAM["IAM Role (AmazonSSMManagedInstanceCore)"] -.->|"No SSH port 22"| EC2
    EC2 --> App["Docker: kube-pulse (:80 -> :8000)"]
    App -->|"PING :6379"| Redis[("Docker: redis:7-alpine")]
    GHCR["GHCR (sha-ee2aa28)"] -.->|"docker pull"| App
```

---

## Verified Results

| Area | Result |
|---|---|
| **Lint / SAST / Tests** | Ruff clean, Bandit `0` issues (`0` `#nosec`), Pytest `9/9` passed |
| **Container Hardening** | Multi-stage `python:3.13-slim`, UID `10001:10001`, Uvicorn PID 1, `pip`/`setuptools`/`wheel`/`ensurepip` removed, `~62 MB` compressed |
| **Trivy Image Scan** | `0` fixable `HIGH`/`CRITICAL` CVEs after removing unused `pip`/`ensurepip` (no `.trivyignore` bypass) |
| **Helm Chart** | `helm lint`: `0` errors; `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities: drop: [ALL]` |
| **Readiness Failover** | Scaling Redis to `0` -> `/readyz` returned `503` (`unavailable`), `/healthz` stayed `200` (`alive`), pods went `0/1 Running` with `0` new restarts |
| **Rolling Update** | `helm upgrade --set appVersion=v2` triggered automatic rollout via `checksum/config` (`maxSurge: 1`, `maxUnavailable: 0`) |
| **HPA Load Test (`oha`)** | `90s`, `25` concurrent clients against `/metrics` -> `100.00%` success (`1,761` HTTP `200`s, `p50: 1.21s`, `p95: 2.01s`, `19.84 req/s`); HPA scaled **`2 -> 4 -> 5` pods** (`~275 Mi` RAM total incl. Redis) |
| **Terraform AWS** | `10` resources created cleanly in `ap-southeast-2` (`3/3` checks, live HTTP `200` with `v2` + `redis: connected`), then torn down via `terraform destroy` (`10 destroyed`) |

---

## Real Engineering Issues Solved (Interview Highlights)

1. **Trivy blocked CI on 5 `HIGH` CVEs (`msgpack`, `setuptools`, `urllib3`)**
   - OS (`debian 13.8`) and all `/opt/venv` app packages had `0` CVEs. Traced the hits to unused `pip`/`ensurepip` internals and SBOM metadata.
   - Instead of silencing them in `.trivyignore`, stripped `pip`, `setuptools`, `wheel`, and `ensurepip` from both `/opt/venv` and the runtime stage — hardening the container against in-pod `pip install` and passing Trivy cleanly.
2. **Docker Desktop `kind-registry-mirror` returned `500` (`ImagePullBackOff`)**
   - Used `kubectl get events --sort-by='.lastTimestamp'` to isolate an infrastructure mirror fault rather than a chart/auth bug. Verified host `docker pull` worked for both GHCR and Redis, then switched Docker Desktop to `Kubeadm`.
3. **AWS Organizations SCP explicit `Deny` in `us-east-1`**
   - Even with `AmazonEC2FullAccess`, `terraform plan` failed with `403` in `us-east-1` due to a region-restriction SCP. Switched `aws_region` default to `ap-southeast-2` (Sydney), validated `10 to add`, verified live, and destroyed cleanly.
4. **Windows -> Linux CI pitfalls**
   - Fixed lowercase `dockerfile` -> `Dockerfile` casing before CI ran on case-sensitive Ubuntu runners.
   - Stripped `\r\n` -> `\n` in Terraform `user_data` so bash executes cleanly on Amazon Linux 2023.

---

## Screenshots

### GitHub Actions CI/CD (Quality Gates + Trivy + GHCR Push)
![GitHub Actions Green Pipeline](docs/screenshots/01-ci-green.png)

### Live Dashboard Inside Kubernetes (Healthy vs Redis Failover)
![Dashboard Healthy](docs/screenshots/02-dashboard-healthy.png)
![Readiness 503 vs Liveness 200](docs/screenshots/03-readiness-failover-503.png)

### `oha` Load Test & HPA Status (Scaled Back Down to `2` After Load)
![oha Load Test TUI](docs/screenshots/04-oha-load-test.png)
![HPA Status](docs/screenshots/04b-hpa-status.png)

### Terraform AWS EC2 (`ap-southeast-2`, `3/3` Checks, No Port `22`)
![AWS EC2 Running](docs/screenshots/05-aws-ec2-running.png)

---

## Project Structure

```text
kube-pulse/
├── .github/workflows/ci.yml      # Ruff, Bandit, Pytest, Buildx, Trivy, GHCR push
├── app/
│   ├── main.py                   # FastAPI service (/ , /dashboard, /healthz, /readyz, /targets, /checks, /metrics)
│   └── static/index.html         # Self-contained status dashboard (zero external deps, XSS-safe DOM APIs)
├── tests/test_main.py            # Offline unit/integration tests (FakeRedis + httpx.MockTransport)
├── charts/kube-pulse/            # Helm chart (ConfigMap, Secret, Redis, Deployment, Service, HPA, Ingress)
├── terraform/                    # AWS VPC, Subnet, IGW, RT, SG, SSM IAM Role, EC2, outputs
├── Dockerfile                    # Multi-stage hardened non-root image
├── requirements.txt              # Pinned runtime dependencies
└── requirements-dev.txt          # Pinned local/CI test, lint, and SAST dependencies
```

---

## Quick Start (Windows PowerShell)

### Local App & Quality Gates
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m ruff check app tests
python -m ruff format --check app tests
python -m bandit -r app
python -m pytest -v
python -m uvicorn app.main:app --reload --port 8095
```
Open `http://127.0.0.1:8095/dashboard`.

### Kubernetes + Helm
```powershell
helm lint charts\kube-pulse
helm upgrade --install kube-pulse charts\kube-pulse --namespace kube-pulse --create-namespace --wait --timeout 2m
kubectl port-forward svc/kube-pulse 8095:80 -n kube-pulse
```

### Terraform AWS (Destroy Immediately After Verifying!)
```powershell
Set-Location terraform
terraform init
terraform validate
terraform plan
terraform apply
# Capture proof, then clean up:
terraform destroy
```

---

## Security Notes & Known Trade-offs
- `app.state.targets` is stored in memory (per-pod) to keep the demo lightweight; production multi-replica deployments should persist targets in Redis or PostgreSQL.
- Plain Kubernetes `Secret`s are base64-encoded, not encrypted at rest; production clusters should integrate AWS Secrets Manager / External Secrets Operator.
- Public URL probers in production should enforce egress allowlists / SSRF IP blocking (on AWS, EC2 already enforces IMDSv2 with `hop_limit = 1`).
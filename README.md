# Inventory CI/CD Project

## Overview
Full technical documentation (architecture, pipeline, Kubernetes, troubleshooting, security, evidence): [docs/TECHNICAL.md](docs/TECHNICAL.md).

![Architecture](docs/architecture.png)

A simple inventory application is developed with Python and Flask.
Inventory data is stored in memory and is reset when the application restarts.

## Requirements
Python 3, pip, and Git are required.

## Installation
From the project directory, run:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
```

## Run the application
```bash
python -m flask --app app.main run --host 127.0.0.1 --port 5000
```

## Endpoints
- GET /items
- GET /items/<id>
- GET /inventory/summary
- GET /inventory/low-stock?threshold=N (default from `LOW_STOCK_THRESHOLD`, 5 if unset)
- GET /health
- GET /version

## Verification
```bash
python -m pytest -v
ruff check app tests
```
## Example request

The application health status is checked with:

```bash
curl http://127.0.0.1:5000/health
```

Expected response:

```json
{"status":"ok"}
```

## Docker
```bash
docker build -t inventory-app:local .
docker run --rm -p 5000:5000 inventory-app:local
curl http://127.0.0.1:5000/version
```
Release images are published as `bniyibizi/inventory-app:vX.Y.Z`, where `X.Y.Z` comes from the `VERSION` file.
A tag is never overwritten: if the tag already exists, CI skips publishing (with a warning) and CD deploys the existing image. New code therefore needs a `VERSION` bump to be released.

## CI/CD pipeline
| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | push to `develop`/`main`, PR to `main` | lint (ruff) → tests (pytest) → Docker build → Trivy scan → on `main` only: publish `vX.Y.Z` |
| `cd.yml` | CI succeeded on a push to `main` | create Secret → apply manifests with new image → wait for rollout → verify `/version` → roll back on failure |

A failing test stops CI, so no image is published and CD never starts.

Workflow: feature branch → PR into `develop` → PR from `develop` into `main` (with a `VERSION` bump) → automatic release and deploy.

## Kubernetes (minikube)

### Check what is running (cluster already managed by CD)
After the first CD run, the CD workflow manages the deployed version. To inspect it, do **not** re-apply the manifests; just look:
```bash
kubectl get deployment inventory-app -o wide
kubectl rollout history deployment/inventory-app
curl "http://$(minikube ip):30080/version"
```

### First-time manual deployment (fresh cluster)
`k8s/deployment.yaml` in Git contains a placeholder image tag (`v1.0.0`). CD replaces it with the version from `VERSION` before applying, so the manual steps below do the same. Applying `k8s/deployment.yaml` unchanged would deploy (or downgrade to) v1.0.0.
```bash
minikube start
kubectl create secret generic inventory-secret --from-literal=API_TOKEN=dev-token \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f k8s/configmap.yaml -f k8s/service.yaml
sed "s|image: bniyibizi/inventory-app:.*|image: bniyibizi/inventory-app:v$(cat VERSION)|" k8s/deployment.yaml \
  | kubectl apply -f -
kubectl rollout status deployment/inventory-app
curl "http://$(minikube ip):30080/version"
```
`minikube service inventory-app --url` also prints a URL, but with the Docker driver it is a tunnel that only works while that terminal stays open.

| Manifest | Purpose |
|---|---|
| `deployment.yaml` | 2 replicas, RollingUpdate (maxUnavailable 0), readiness and liveness probes on `/health`, CPU/memory requests and limits |
| `service.yaml` | NodePort 30080 → Service port 80 → container port 5000 (named `http`) |
| `configmap.yaml` | Non-sensitive settings (`APP_ENV`, `LOG_LEVEL`, `PORT`, `LOW_STOCK_THRESHOLD`) |
| `secret.example.yaml` | Example only. The real Secret is created by CD from the GitHub secret `APP_API_TOKEN` |

Rollback: `kubectl rollout undo deployment/inventory-app`

## Required GitHub configuration
- Secrets: `DOCKERHUB_TOKEN` and `APP_API_TOKEN`
- Environments: `dockerhub-publish` and `production`
- A self-hosted runner on the machine running minikube, with labels `self-hosted, linux, minikube`

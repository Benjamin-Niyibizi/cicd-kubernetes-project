# Technical documentation: Inventory CI/CD pipeline

Repository: <https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project>
Image: `bniyibizi/inventory-app` on Docker Hub
Releases delivered by the pipeline: **v1.0.0 → v1.1.0 → v1.2.0**

## 1. Architecture and application overview

![Architecture](architecture.png)

The application is a small inventory REST API written in Python 3.12 with Flask and served by gunicorn.
Data is held in memory, which is acceptable because the assignment evaluates automation, not persistence.

| Endpoint | Purpose |
|---|---|
| `GET /items` | List all items |
| `GET /items/<id>` | One item, or 404 |
| `GET /inventory/summary` | Item count and total stock |
| `GET /inventory/low-stock?threshold=N` | Items at or below a threshold (added in v1.1.0); default from the ConfigMap |
| `GET /health` | Health check used by Docker and by Kubernetes probes |
| `GET /version` | Running version, read from the `VERSION` file baked into the image |

The flow has five parts (see diagram):

1. **Source control:** work happens on `feature/*` or `fix/*` branches, is merged into `develop` by pull request, and is released by a second pull request from `develop` into `main`. `main` is protected: merging requires the `validate` CI check to pass.
2. **CI** (`.github/workflows/ci.yml`, GitHub-hosted runner): lint, test, build, scan, and on `main` only publish.
3. **Registry:** Docker Hub stores one immutable tag per release.
4. **CD** (`.github/workflows/cd.yml`, self-hosted runner on the WSL machine that runs minikube): deploys the published version and verifies it.
5. **Kubernetes** (minikube): Deployment, Service, ConfigMap and Secret.

## 2. CI/CD stages and Docker image tagging

### CI: `ci.yml`
Triggers: push to `develop` or `main`, and pull requests into `develop` or `main`.

| # | Stage | Tool | Fails the run when |
|---|---|---|---|
| 1 | Checkout, install dependencies | `actions/checkout`, pip | dependency cannot be installed |
| 2 | Code quality | `ruff check app tests` | any lint error |
| 3 | Automated tests | `pytest` (9 tests) | any test fails |
| 4 | Build image | `docker build` | Dockerfile error |
| 5 | Vulnerability scan | Trivy (`aquasecurity/trivy-action@v0.36.0`), HIGH/CRITICAL, fixable only | a fixable HIGH or CRITICAL CVE is found |
| 6 | Publish (job `publish`, `main` only) | `docker push`, GitHub environment `dockerhub-publish` | push fails |

Stages run in order. A failure stops the job, so later stages are skipped and **nothing is published**.
The image that is published is the exact image that was scanned: the `validate` job saves it as an artifact and `publish` loads that file instead of rebuilding.

### CD: `cd.yml`
Trigger: `workflow_run` when CI **completes successfully** for a **push to `main`**. A failed CI run never starts CD.

1. Check out the exact commit CI validated (`workflow_run.head_sha`).
2. Read `VERSION` and build the image name `bniyibizi/inventory-app:vX.Y.Z`.
3. Create or update the Kubernetes Secret from the GitHub secret `APP_API_TOKEN`.
4. Write the new image tag into `k8s/deployment.yaml` and `kubectl apply` the ConfigMap, Service and Deployment. If a new rollout started (the Deployment's `deployment.kubernetes.io/revision` increased), record a `change-cause` with version and commit. A deploy that leaves the pod template unchanged keeps the existing one.
5. `kubectl rollout status` (timeout 120 s).
6. Port-forward to the Service and check `/health` and that `/version` equals the released version.
7. If a step fails **after this run started a new rollout**: `kubectl rollout undo` to the previous revision. The apply step outputs `can_roll_back=true` only when it changed an existing Deployment, so a failed run that changed nothing (e.g. a docs-only release) never downgrades the running version.
8. Write the deployment, pods and rollout history into the run summary.

A `concurrency` group ensures two deployments never run at the same time.

### Tagging strategy
- The version lives in the `VERSION` file (semantic versioning). Changing it is a deliberate commit ("Bump version to 1.1.0").
- Tags are `vX.Y.Z`. `latest` is never used, so every running pod can be traced to one release and one commit.
- Tags are **immutable**: before pushing, CI checks whether the tag already exists on Docker Hub. If it does, publishing is skipped with a warning and nothing is overwritten. New code therefore requires a `VERSION` bump to be released.
- Each release commit on `main` carries an annotated Git tag with the same name (`v1.0.0` → `f1a1868`, `v1.1.0` → `907aab0`, `v1.2.0` → `e7e2839`). The tag message records the PRs, CI and CD run IDs and the image. `git log --oneline --decorate --first-parent main` shows the release history. Tag pushes do not trigger CI, because `ci.yml` only runs on branch pushes.
- `kubectl rollout history` links each Kubernetes revision to its version and commit:

```
1  CD v1.0.0 (f1a1868…)
2  CD v1.1.0 (907aab0…)
3  CD v1.2.0 (e7e2839…)
```

## 3. Kubernetes components and their roles

| Component | File | Role and key settings |
|---|---|---|
| Deployment `inventory-app` | `k8s/deployment.yaml` | Runs **2 replicas**. `RollingUpdate` with `maxUnavailable: 0`, `maxSurge: 1`, so there are always 2 ready pods during an update. Requests 50m CPU / 64Mi, limits 250m CPU / 128Mi. |
| Readiness probe | same | `GET /health` every 5 s. A pod receives traffic only after it passes. |
| Liveness probe | same | `GET /health` every 10 s after 10 s. Three failures restart the container. |
| `preStop` hook | same | `sleep 5` keeps a terminating pod serving while the Service removes it from its endpoints, so no requests are dropped. |
| Pod security | same | `runAsNonRoot`, `runAsUser: 1000`, `allowPrivilegeEscalation: false`. |
| Service `inventory-app` | `k8s/service.yaml` | NodePort 30080 → container port 5000. Load-balances across ready pods only. |
| ConfigMap `inventory-config` | `k8s/configmap.yaml` | Non-sensitive settings: `APP_ENV`, `LOG_LEVEL`, `PORT`, `LOW_STOCK_THRESHOLD`, injected with `envFrom`. |
| Secret `inventory-secret` | created by CD; `k8s/secret.example.yaml` is a placeholder | `API_TOKEN`, injected with `secretKeyRef`. The real value is never in Git. |

**Readiness vs. liveness:** readiness answers "may this pod receive traffic now?" and failing it only removes the pod from the Service. Liveness answers "is this process stuck?" and failing it restarts the container.

## 4. Deployment, updates, tests and troubleshooting

### Releases delivered

| Version | Change | Path | Evidence |
|---|---|---|---|
| v1.0.0 | Initial release | PR #4 `develop → main`, CI run 46313761509, CD run 46313851710 | first deployment from Docker Hub image |
| v1.1.0 | Feature: `/inventory/low-stock` | PR #5 `feature/low-stock-endpoint → develop`, PR #6 `develop → main`, CD run 46314890150 | zero-downtime rolling update (below) |
| v1.2.0 | Bug fix: threshold validation | PR #7 `fix/threshold-validation → develop`, PR #8 `develop → main`, CD run 46315543990 | intentional CI failure, then fix (below) |

### Rolling update without downtime (v1.1.0)
During the v1.1.0 release a pod inside the cluster called `/version` through the Service every 0.25 s.
All **484 requests returned HTTP 200**. Both versions answered for about 7 seconds while pods were replaced, then only 1.1.0.
Log: [`evidence/v1.1.0-rolling-update-traffic.txt`](evidence/v1.1.0-rolling-update-traffic.txt).

### Tests
`tests/test_app.py` contains 9 pytest tests covering every endpoint, the 404 case, the ConfigMap-driven default threshold, invalid input (400), and a regression test for the v1.2.0 bug.

### Intentional CI failure and fix (v1.2.0)
- **Bug:** in v1.1.0, `GET /inventory/low-stock?threshold=²` returned **500**. `str.isdigit()` accepts Unicode digits such as `²`, which `int()` cannot parse.
- **Failing run:** the regression test was pushed before the fix. CI run **46315170520** failed with `assert 500 == 400`. Docker build, Trivy scan, artifact upload and `publish` were all **skipped**. No CD run started, no `v1.2.0` tag existed, and the cluster stayed on v1.1.0.
- **Fix:** require `raw_threshold.isascii() and raw_threshold.isdigit()`. CI run **46315242538** passed (9/9), then v1.2.0 was released. On the live cluster `?threshold=²` now returns **400**.
- Details: [`evidence/ci-failure-run.txt`](evidence/ci-failure-run.txt).

### Troubleshooting log

| Problem | Symptom | Cause | Fix |
|---|---|---|---|
| Pods never started | `CreateContainerConfigError`: "container has runAsNonRoot and image has non-numeric user (appuser)" | Kubernetes cannot verify that a named user is non-root | Set `runAsUser: 1000` / `runAsGroup: 1000` (the UID of `appuser`) |
| Requests dropped during rolling update | about 5 of 306 requests failed | a terminating pod stopped serving before the Service removed it | `preStop: sleep 5` and `terminationGracePeriodSeconds: 30`. Re-test: 300/300 OK |
| Self-hosted runner would not register | `Runner.Listener` crashed in `CultureInfo` | .NET runtime needs ICU (`libicu`), missing on WSL Ubuntu | `sudo ./bin/installdependencies.sh` |
| Feature PRs had no CI | PR into `develop` showed no checks | `ci.yml` only listed `main` under `pull_request` | Added `develop` to `pull_request.branches` |
| Release of an existing tag | v1.0.0 was already on Docker Hub | republishing would overwrite an existing release | CI skips publishing existing tags. CD deploys the existing image |
| Wrong commit in rollout history | after a docs-only merge, revision 3 showed `CD v1.2.0 (3effddf…)` instead of `e7e2839…` | CD wrote the change-cause on every run, even when `kubectl apply` changed nothing | Annotate only when the Deployment `metadata.generation` changes. Restored the correct value on revision 3 |
| Rollback could downgrade a healthy release | found in review: `Roll back on failure` ran `rollout undo` after any failed step | a run that changed nothing (docs-only merge, or `kubectl cluster-info` failing) would still undo the last rollout, e.g. v1.2.0 → v1.1.0 | Roll back only when the apply step started a new rollout (`can_roll_back`). PR #13 / #14. CD run 46763482229: spec unchanged, rollback step skipped, app stayed on v1.2.0 |
| Manual apply downgraded the cluster | after following the README's manual steps, `/version` returned `1.0.0` instead of `1.2.0` | `k8s/deployment.yaml` keeps a placeholder tag (`v1.0.0`); only CD substitutes the released tag, so applying the file unchanged rolled back to v1.0.0 | `kubectl rollout undo` restored v1.2.0 with no downtime; the wrong revision was relabelled "manual apply … rolled back". README now separates "check what is running" from "first-time deployment", which substitutes the tag from `VERSION` like CD (verified with `kubectl diff`: no change) |
| CD mistook a config sync for a rollout | after the manual `rollout undo`, a docs-only CD run relabelled revision 5 with the docs commit `b9d18cc`, and set `can_roll_back` | the check compared `metadata.generation`, which also increases when `kubectl apply` re-syncs the stored config without changing the pod template. A failed verify would have undone to revision 4 (v1.0.0) | Compare the Deployment's `revision` instead, which only increases on a real rollout. Tested in a separate namespace: first deploy, new version, same version, and manual apply + undo (generation 6 → 7, revision unchanged, correctly no rollout). Revision 5 relabelled to `e7e2839` |
| Rolling update test looked like downtime | `kubectl port-forward` returned errors during an update | port-forward pins to one pod and breaks when it terminates | Measure from a pod inside the cluster through the Service |

Useful commands:

```bash
kubectl get deploy,pods,svc -l app=inventory-app
kubectl describe pod <pod>                       # events: probe failures, image pull errors
kubectl logs deploy/inventory-app
kubectl rollout status deployment/inventory-app
kubectl rollout history deployment/inventory-app
kubectl rollout undo deployment/inventory-app    # back to previous revision
gh run list --workflow CI ; gh run view <id> --log-failed
```

## 5. Security considerations

- **No secrets in Git.** Docker Hub token (`DOCKERHUB_TOKEN`) and application token (`APP_API_TOKEN`) are GitHub **environment secrets**. `.gitignore` excludes `.env*` and `k8s/secret.yaml`. `secret.example.yaml` contains only a placeholder.
- **Environments limit who can use secrets.** `dockerhub-publish` and `production` only allow the `main` branch, so a feature branch cannot publish or deploy.
- **Least privilege in workflows.** Both workflows run with `permissions: contents: read`.
- **Branch protection.** `main` requires a pull request and a passing `validate` check. Force-push and deletion are blocked.
- **Supply chain.** Trivy blocks images with fixable HIGH/CRITICAL vulnerabilities. A Trivy finding in `libzstd1` was first fixed by upgrading that one package. When new `libc6` and `openssl` fixes later failed the v1.4.0 build, the Dockerfile was changed to `apt-get upgrade`, so every Debian security fix published since the base image was built gets applied. The scanned image is the one that is published (no rebuild).
- **Immutable, traceable images.** Version tags are never overwritten and each Kubernetes revision records its commit.
- **Container hardening.** Slim base image, non-root user (UID 1000), no privilege escalation, CPU/memory limits.
- **Self-hosted runner on a public repository.** The runner executes workflow code on the developer machine, so it is only targeted by `cd.yml`, which runs only after CI succeeds on protected `main`. Workflows from fork pull requests need maintainer approval for first-time contributors (repository setting). Setting this to "all external contributors" would be stricter. The runner is only online while `run.sh` is running.
- **Secret handling in Kubernetes.** The Secret is created from the GitHub secret at deploy time with `kubectl create secret … --dry-run=client -o yaml | kubectl apply -f -`, so the value is never written to a file. Evidence files were checked and do not contain the value.
- **Known limitation.** Kubernetes Secrets are only base64-encoded in etcd. Production clusters should enable encryption at rest or use an external secret manager.

## 6. Evidence index

| File | Shows |
|---|---|
| [`architecture.png`](architecture.png) | Architecture diagram |
| [`evidence/pipeline-runs.txt`](evidence/pipeline-runs.txt) | All CI and CD runs, including the failed one, and Docker Hub tags with push times |
| [`evidence/ci-failure-run.txt`](evidence/ci-failure-run.txt) | Failed run: skipped steps, failing assertion, and the passing run after the fix |
| [`evidence/kubernetes-state.txt`](evidence/kubernetes-state.txt) | Pods, Service, rollout history, image digests, probes, limits, env sources |
| [`evidence/v1.1.0-rolling-update-traffic.txt`](evidence/v1.1.0-rolling-update-traffic.txt) | 484 requests during the v1.1.0 update, all 200 |

Links to the live records behind these logs:

| What | Link |
|---|---|
| All workflow runs | <https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions> |
| Failed CI run (intentional, v1.2.0) | <https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46315170520> |
| Passing CI run after the fix | <https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46315242538> |
| v1.0.0: CI / CD | [46313761509](https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46313761509) / [46313851710](https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46313851710) |
| v1.1.0: CI / CD | [46314799082](https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46314799082) / [46314890150](https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46314890150) |
| v1.2.0: CI / CD | [46315432131](https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46315432131) / [46315543990](https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/actions/runs/46315543990) |
| Pull requests | <https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/pulls?q=is%3Apr> |
| Git release tags | <https://github.com/Benjamin-Niyibizi/cicd-kubernetes-project/tags> |
| Docker Hub tags | <https://hub.docker.com/r/bniyibizi/inventory-app/tags> |

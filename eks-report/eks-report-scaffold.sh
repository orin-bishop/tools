#!/usr/bin/env bash
# Scaffold: creates ./eks-report/ with 10 files.
# Use either way:
#   1) save as scaffold.sh, then:  bash scaffold.sh [target-dir]
#   2) paste this whole block into a bash or zsh terminal
[ -n "${BASH_VERSION:-}" ] && set +H
[ -n "${ZSH_VERSION:-}" ] && setopt NO_BANG_HIST 2>/dev/null
T="${1:-eks-report}"
mkdir -p "$T" && cd "$T" || return 1 2>/dev/null || exit 1
echo "Creating files in $(pwd)"

mkdir -p "."
cat > "README.md" <<'__EOF_000__'
# EKS platform report

Read-only inventory and health report for one or more EKS clusters, built
from `kubectl` (plus the AWS EKS API when the `aws` CLI is available).
Produces HTML reports plus CSV and JSON for every table.

## Quick start

```bash
./bin/run.sh --demo          # fake data, no cluster needed; open out-demo/report/index.html
./bin/run.sh                 # real: uses the current kube context
KUBE_CONTEXTS="ctx-a ctx-b" ./bin/run.sh    # several clusters
```

Needs `bash`, `python3` (3.8+, standard library only) and `kubectl`. The `aws`
CLI v2 is optional; it adds the EKS control plane section.

## Output (`out/report/`)

| File | What |
|---|---|
| `index.html` | Fleet summary: every cluster, totals, critical/high findings |
| `<cluster>/summary.html` | One page per cluster: KPIs, top findings, capacity, versions, AZs, add-ons |
| `<cluster>/detail.html` | Everything, with linkable sections (`#nodes`, `#workloads`, `#security`, ...) |
| `<cluster>/csv/*.csv` | Every table as CSV (`pods.csv` has all pods) |
| `<cluster>/model.json` | Everything, machine-readable, for merging with other data |
| `fleet_clusters.csv`, `fleet_findings.csv` | Cross-cluster rollups |

HTML is self-contained (no CDN, no external calls). JS only adds sorting and
filtering, so pages still read fine if Confluence strips scripts.

## What's collected

| Section | Source | Content |
|---|---|---|
| Control plane | `aws eks describe-cluster` | version, platform version, endpoint access, logging, KMS encryption, auth mode, support policy, health |
| Node groups | `aws eks describe-nodegroup` + node labels | AMI type/release, instance types, scaling min/desired/max, AZ spread, health |
| Add-ons | `aws eks describe-addon` | versions, status, IAM role |
| Nodes | `kubectl get nodes`, `kubectl top nodes` | readiness, pressure, kubelet/OS/kernel/runtime, capacity, requested %, used %, pods/max, taints |
| Namespaces | pods, quotas, limitranges, netpols | requests/limits/usage, quota, PSA label, NetworkPolicy count |
| Workloads | deployments/statefulsets/daemonsets, HPA, PDB | readiness, missing requests/limits/probes, PDB/HPA coverage, service account |
| Pods | `kubectl get pods -A` | problem pods (Pending, CrashLoop, OOM, restarts) and a full pod CSV |
| Images | pod specs | registry breakdown, public vs private ECR, unpinned tags |
| Storage | storageclasses, PVs, PVCs | default class, gp2 vs gp3, encryption, Pending/Released volumes |
| Network | services, ingresses | LoadBalancer scheme (internet-facing vs internal), TLS, NodePorts |
| Security | clusterrolebindings, pod specs | cluster-admin subjects, privileged/hostNetwork/hostPath pods |
| Platform | system workloads, webhooks, CRDs | what's installed and its versions |
| Events | Warning events | top reasons, recent |

Secrets and ConfigMaps are never read.

## Configuration (env vars)

| Var | Default | Use |
|---|---|---|
| `KUBE_CONTEXTS` | current context | space-separated contexts |
| `EKS_CLUSTER_MAP` | | `ctx=eksName@region ...` when contexts are not EKS ARNs (e.g. Rancher contexts) |
| `AWS_REGION` | | fallback region |
| `COLLECT_AWS` | `auto` | `true`/`false` |
| `SYSTEM_NAMESPACES` | see `bin/analyze.py` | namespaces exempt from app-hygiene rules |
| `REPORT_TITLE` | `EKS Platform Report` | page titles |
| `MAX_HTML_ROWS` | `1500` | rows per HTML table (CSV is always complete) |
| `REQUEST_TIMEOUT`, `EVENT_LIMIT` | `60s`, `300` | collector limits |

## Permissions

- Kubernetes: `deploy/readonly-rbac.yaml` (get/list only, no Secrets/ConfigMaps).
- AWS: `deploy/iam-readonly-policy.json` (eks Describe/List only).

## Harness

See `deploy/harness-step.yaml`. Run `bin/run.sh`, then pass `out/report/`
to your existing Confluence publishing steps.

## Extending

- New finding: add a `find(...)` call in `bin/analyze.py`.
- New table: add rows to `tables` in `analyze.py`, a column spec in
  `C` in `bin/build_report.py`, and a section in `cluster_pages()`.
- New resource: add a `get <file> <kind>` line in `bin/collect.sh` (and a
  RBAC rule).

Findings are heuristics meant to start a conversation, not compliance verdicts.
__EOF_000__

mkdir -p "bin"
cat > "bin/analyze.py" <<'__EOF_001__'
#!/usr/bin/env python3
"""
analyze.py - turns one cluster's raw kubectl/aws JSON into a report model:
tables (rows of dicts) + findings. Python 3.8+ standard library only.

The model is a plain dict so it can be dumped to model.json and reused
(merge with other data, feed other reports, diff between runs).
"""
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

SYSTEM_NS = set(os.environ.get(
    "SYSTEM_NAMESPACES",
    "kube-system kube-public kube-node-lease amazon-cloudwatch amazon-guardduty "
    "aws-observability karpenter cert-manager cattle-system cattle-fleet-system "
    "cattle-impersonation-system cattle-monitoring-system calico-system tigera-operator "
    "gatekeeper-system kyverno istio-system monitoring logging",
).split())
PUBLIC_REGISTRIES = {"docker.io", "quay.io", "ghcr.io", "registry.k8s.io", "k8s.gcr.io",
                     "gcr.io", "public.ecr.aws", "mcr.microsoft.com", "registry.gitlab.com"}
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

# ----------------------------------------------------------------------------- helpers

def load(d, name, default=None):
    p = os.path.join(d, name)
    if not os.path.exists(p):
        return default if default is not None else {"items": []}
    with open(p) as f:
        txt = f.read().strip()
    if not txt:
        return default if default is not None else {"items": []}
    if name.endswith(".json"):
        try:
            return json.loads(txt)
        except json.JSONDecodeError:
            return default if default is not None else {"items": []}
    return txt


def items(d, name):
    return load(d, name + ".json").get("items", []) or []


_CPU = {"n": 1e-9, "u": 1e-6, "m": 1e-3}
_MEM = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "Pi": 2**50,
        "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15}


def cpu(q):
    """CPU quantity -> cores (float)."""
    if q in (None, ""):
        return 0.0
    q = str(q)
    if q[-1] in _CPU:
        return float(q[:-1]) * _CPU[q[-1]]
    return float(q)


def mem(q):
    """Memory quantity -> bytes (float)."""
    if q in (None, ""):
        return 0.0
    q = str(q)
    for suf in sorted(_MEM, key=len, reverse=True):
        if q.endswith(suf):
            return float(q[: -len(suf)]) * _MEM[suf]
    return float(q)


def gib(b):
    return round(b / 2**30, 2)


def pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def parse_ts(s):
    if not s:
        return None
    try:
        return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def age_days(s, now):
    t = parse_ts(s)
    return (now - t).days if t else None


def minor(v):
    m = re.search(r"v?(\d+)\.(\d+)", v or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def image_parts(img):
    """-> (registry, repo, tag) with docker.io default and digest-aware tag."""
    ref = img.split("@")[0]
    first = ref.split("/")[0]
    if "/" in ref and ("." in first or ":" in first or first == "localhost"):
        reg, rest = first, ref[len(first) + 1:]
    else:
        reg, rest = "docker.io", ref
    tag = ""
    if ":" in rest.split("/")[-1]:
        rest, tag = rest.rsplit(":", 1)
    if "@" in img:
        tag = tag or "@digest"
    return reg, rest, tag


def registry_kind(reg):
    if ".dkr.ecr." in reg and reg.endswith(".amazonaws.com"):
        return "private-ecr"
    if reg in PUBLIC_REGISTRIES:
        return "public"
    return "other"


def owner_of(pod):
    refs = pod["metadata"].get("ownerReferences") or []
    if not refs:
        return "Pod", pod["metadata"]["name"]
    o = refs[0]
    kind, name = o.get("kind", ""), o.get("name", "")
    if kind == "ReplicaSet":  # collapse RS -> Deployment by trimming the hash
        return "Deployment", re.sub(r"-[a-z0-9]{6,10}$", "", name)
    if kind == "Job" and re.search(r"-\d{8,}$", name):
        return "CronJob", re.sub(r"-\d{8,}$", "", name)
    return kind, name


def pod_requests(spec):
    c = m = 0.0
    lc = lm = 0.0
    for ct in spec.get("containers", []):
        r = (ct.get("resources") or {}).get("requests") or {}
        lim = (ct.get("resources") or {}).get("limits") or {}
        c += cpu(r.get("cpu"))
        m += mem(r.get("memory"))
        lc += cpu(lim.get("cpu"))
        lm += mem(lim.get("memory"))
    init_c = max([cpu(((x.get("resources") or {}).get("requests") or {}).get("cpu")) for x in spec.get("initContainers", [])] or [0])
    init_m = max([mem(((x.get("resources") or {}).get("requests") or {}).get("memory")) for x in spec.get("initContainers", [])] or [0])
    return max(c, init_c), max(m, init_m), lc, lm


def pod_reason(pod):
    """Best single reason string for a pod's state (CrashLoopBackOff, Pending, ...)."""
    st = pod.get("status", {})
    for cs in (st.get("initContainerStatuses") or []) + (st.get("containerStatuses") or []):
        w = (cs.get("state") or {}).get("waiting")
        if w and w.get("reason") not in (None, "PodInitializing", "ContainerCreating"):
            return w["reason"]
        t = (cs.get("state") or {}).get("terminated")
        if t and t.get("reason") not in (None, "Completed"):
            return t["reason"]
    if st.get("reason"):
        return st["reason"]
    if st.get("phase") == "Pending":
        for cond in st.get("conditions") or []:
            if cond.get("type") == "PodScheduled" and cond.get("status") == "False":
                return "Unschedulable"
    return st.get("phase", "")


# ----------------------------------------------------------------------------- analysis

def analyze(raw_dir):
    now = datetime.now(timezone.utc)
    F = []  # findings

    def find(sev, cat, resource, msg, fix=""):
        F.append({"severity": sev, "category": cat, "resource": resource,
                  "finding": msg, "recommendation": fix})

    name = os.path.basename(os.path.normpath(raw_dir))
    version = load(raw_dir, "version.json", {})
    cp_ver = (version.get("serverVersion") or {}).get("gitVersion", "")
    collected = load(raw_dir, "collected_at.txt", "") or now.strftime("%Y-%m-%dT%H:%M:%SZ")
    context = load(raw_dir, "context.txt", "")
    errors = [l for l in (load(raw_dir, "_errors.txt", "") or "").splitlines() if l.strip()]

    nodes = items(raw_dir, "nodes")
    pods = items(raw_dir, "pods")
    aws_cluster = (load(raw_dir, "aws_cluster.json", {}) or {}).get("cluster", {}) or {}
    aws_ngs = (load(raw_dir, "aws_nodegroups.json", {}) or {}).get("nodegroups", []) or []
    aws_addons = (load(raw_dir, "aws_addons.json", {}) or {}).get("addons", []) or []
    aws_fargate = (load(raw_dir, "aws_fargate.json", {}) or {}).get("fargateProfiles", []) or []

    # live usage from kubectl top
    top_nodes = {}
    for line in (load(raw_dir, "top_nodes.txt", "") or "").splitlines():
        p = line.split()
        if len(p) >= 5:
            top_nodes[p[0]] = (cpu(p[1]), mem(p[3]))
    top_pods = {}
    for line in (load(raw_dir, "top_pods.txt", "") or "").splitlines():
        p = line.split()
        if len(p) >= 4:
            top_pods[(p[0], p[1])] = (cpu(p[2]), mem(p[3]))
    has_metrics = bool(top_nodes)

    # ---------------------------------------------------------------- pods pass
    node_req = defaultdict(lambda: [0.0, 0.0, 0])  # cpu, mem, pod count
    ns_agg = defaultdict(lambda: {"pods": 0, "running": 0, "cpu_req": 0.0, "mem_req": 0.0,
                                  "cpu_lim": 0.0, "mem_lim": 0.0, "cpu_use": 0.0, "mem_use": 0.0,
                                  "restarts": 0, "no_requests": 0})
    pod_rows, problem_pods, images = [], [], defaultdict(lambda: {"pods": 0, "namespaces": set(), "workloads": set()})
    sec_rows = []
    phase_count = Counter()

    for p in pods:
        md, spec, st = p["metadata"], p.get("spec", {}), p.get("status", {})
        ns, pname = md.get("namespace", ""), md["name"]
        phase = st.get("phase", "Unknown")
        phase_count[phase] += 1
        kind, owner = owner_of(p)
        rc, rm, lc, lm = pod_requests(spec)
        restarts = sum(cs.get("restartCount", 0) for cs in st.get("containerStatuses") or [])
        reason = pod_reason(p)
        active = phase not in ("Succeeded", "Failed")
        a = ns_agg[ns]
        a["pods"] += 1
        if active:
            a["cpu_req"] += rc; a["mem_req"] += rm; a["cpu_lim"] += lc; a["mem_lim"] += lm
            if spec.get("nodeName"):
                nr = node_req[spec["nodeName"]]
                nr[0] += rc; nr[1] += rm; nr[2] += 1
        if phase == "Running":
            a["running"] += 1
        a["restarts"] += restarts
        if (ns, pname) in top_pods:
            a["cpu_use"] += top_pods[(ns, pname)][0]; a["mem_use"] += top_pods[(ns, pname)][1]
        missing_req = [c["name"] for c in spec.get("containers", [])
                       if not ((c.get("resources") or {}).get("requests"))]
        if missing_req and active:
            a["no_requests"] += 1

        row = {"namespace": ns, "pod": pname, "owner_kind": kind, "owner": owner, "node": spec.get("nodeName", ""),
               "phase": phase, "reason": reason if reason != phase else "", "restarts": restarts,
               "cpu_req_m": round(rc * 1000), "mem_req_mib": round(rm / 2**20),
               "cpu_lim_m": round(lc * 1000), "mem_lim_mib": round(lm / 2**20),
               "qos": st.get("qosClass", ""), "age_days": age_days(md.get("creationTimestamp"), now),
               "images": ";".join(c.get("image", "") for c in spec.get("containers", []))}
        pod_rows.append(row)
        bad = (phase in ("Pending", "Failed", "Unknown") or reason in
               ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "OOMKilled", "Error",
                "CreateContainerConfigError", "Evicted", "Unschedulable") or restarts >= 10)
        if bad and not (phase == "Failed" and kind in ("Job", "CronJob")):
            problem_pods.append(row)

        for c in spec.get("containers", []) + spec.get("initContainers", []):
            im = images[c.get("image", "")]
            im["pods"] += 1; im["namespaces"].add(ns); im["workloads"].add(f"{kind}/{owner}")

        # security posture per pod (non-system namespaces only)
        if ns not in SYSTEM_NS:
            flags = []
            if spec.get("hostNetwork"): flags.append("hostNetwork")
            if spec.get("hostPID"): flags.append("hostPID")
            if spec.get("hostIPC"): flags.append("hostIPC")
            if any("hostPath" in v for v in spec.get("volumes") or []): flags.append("hostPath")
            for c in spec.get("containers", []):
                sc = c.get("securityContext") or {}
                if sc.get("privileged"): flags.append(f"privileged({c['name']})")
                caps = ((sc.get("capabilities") or {}).get("add")) or []
                risky = [x for x in caps if x in ("SYS_ADMIN", "NET_ADMIN", "ALL", "SYS_PTRACE", "NET_RAW")]
                if risky: flags.append(f"caps {','.join(risky)}({c['name']})")
            if flags:
                sec_rows.append({"namespace": ns, "pod": pname, "owner": f"{kind}/{owner}", "flags": "; ".join(flags)})

    # pod findings
    reasons = Counter(r["reason"] or r["phase"] for r in problem_pods)
    for r in problem_pods:
        sev = "high" if r["reason"] in ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "OOMKilled") else "medium"
        if r["restarts"] >= 10 and r["phase"] == "Running" and not r["reason"]:
            sev = "low"
        find(sev, "Workloads", f"pod {r['namespace']}/{r['pod']}",
             f"{r['phase']}{' / ' + r['reason'] if r['reason'] else ''}, {r['restarts']} restarts",
             "kubectl describe pod / logs --previous to find the cause")
    for r in sec_rows:
        sev = "high" if "privileged" in r["flags"] or "SYS_ADMIN" in r["flags"] else "medium"
        find(sev, "Security", f"{r['owner']} ({r['namespace']})", f"Elevated pod settings: {r['flags']}",
             "Restrict with Pod Security Admission (restricted/baseline) or a policy engine")

    # ---------------------------------------------------------------- nodes
    node_rows = []
    cp_minor = minor(cp_ver)
    for n in nodes:
        md, st, spec = n["metadata"], n.get("status", {}), n.get("spec", {})
        lb = md.get("labels") or {}
        info = st.get("nodeInfo") or {}
        cap, alloc = st.get("capacity") or {}, st.get("allocatable") or {}
        conds = {c["type"]: c["status"] for c in st.get("conditions") or []}
        ready = conds.get("Ready", "Unknown")
        pressures = [t for t in ("MemoryPressure", "DiskPressure", "PIDPressure", "NetworkUnavailable") if conds.get(t) == "True"]
        ng = (lb.get("eks.amazonaws.com/nodegroup") or lb.get("karpenter.sh/nodepool")
              or lb.get("alpha.eksctl.io/nodegroup-name") or lb.get("node.kubernetes.io/nodegroup") or "")
        compute = "fargate" if lb.get("eks.amazonaws.com/compute-type") == "fargate" else (
            "karpenter" if lb.get("karpenter.sh/nodepool") else ("managed" if lb.get("eks.amazonaws.com/nodegroup") else "self-managed/other"))
        a_cpu, a_mem, a_pods = cpu(alloc.get("cpu")), mem(alloc.get("memory")), int(alloc.get("pods", 0) or 0)
        rq = node_req.get(md["name"], [0.0, 0.0, 0])
        use = top_nodes.get(md["name"])
        provider = spec.get("providerID", "")
        inst_id = provider.rsplit("/", 1)[-1] if provider.startswith("aws://") else ""
        row = {
            "node": md["name"], "nodegroup": ng or "(none)", "compute": compute,
            "instance_type": lb.get("node.kubernetes.io/instance-type") or lb.get("beta.kubernetes.io/instance-type", ""),
            "capacity_type": lb.get("eks.amazonaws.com/capacityType") or lb.get("karpenter.sh/capacity-type", ""),
            "zone": lb.get("topology.kubernetes.io/zone") or lb.get("failure-domain.beta.kubernetes.io/zone", ""),
            "instance_id": inst_id, "ready": ready, "schedulable": "no" if spec.get("unschedulable") else "yes",
            "pressure": ",".join(pressures), "kubelet": info.get("kubeletVersion", ""),
            "os_image": info.get("osImage", ""), "kernel": info.get("kernelVersion", ""),
            "runtime": info.get("containerRuntimeVersion", ""), "arch": info.get("architecture", ""),
            "ami_type": lb.get("eks.amazonaws.com/nodegroup-image", ""),
            "cpu_alloc": round(a_cpu, 2), "mem_alloc_gib": gib(a_mem), "pods_max": a_pods,
            "pods": rq[2], "pods_pct": pct(rq[2], a_pods),
            "cpu_req_pct": pct(rq[0], a_cpu), "mem_req_pct": pct(rq[1], a_mem),
            "cpu_use_pct": pct(use[0], a_cpu) if use else None, "mem_use_pct": pct(use[1], a_mem) if use else None,
            "taints": ";".join(f"{t.get('key')}={t.get('value', '')}:{t.get('effect')}" for t in spec.get("taints") or []),
            "age_days": age_days(md.get("creationTimestamp"), now),
            "_cpu": a_cpu, "_mem": a_mem, "_rcpu": rq[0], "_rmem": rq[1],
            "_ucpu": use[0] if use else 0, "_umem": use[1] if use else 0,
        }
        node_rows.append(row)
        if ready != "True":
            find("critical", "Nodes", f"node {md['name']}", f"Node is NotReady (Ready={ready})",
                 "Check kubelet, instance health and the node group in the AWS console")
        if pressures:
            find("high", "Nodes", f"node {md['name']}", "Node condition(s): " + ", ".join(pressures),
                 "Investigate resource exhaustion; consider larger instances or eviction thresholds")
        if spec.get("unschedulable"):
            find("medium", "Nodes", f"node {md['name']}", "Node is cordoned (unschedulable)",
                 "Uncordon or finish draining/replacing it")
        km = minor(row["kubelet"])
        if cp_minor and km and km != cp_minor:
            skew = cp_minor[1] - km[1]
            sev = "high" if skew >= 3 or skew < 0 else "medium" if skew == 2 else "low"
            find(sev, "Versions", f"node {md['name']}",
                 f"kubelet {row['kubelet']} is {skew} minor version(s) behind control plane {cp_ver}",
                 "Update the node group AMI / roll nodes to match the control plane")
        if row["cpu_req_pct"] and row["cpu_req_pct"] > 90:
            find("medium", "Capacity", f"node {md['name']}", f"CPU requests at {row['cpu_req_pct']}% of allocatable",
                 "Scale out the node group or rebalance workloads")
        if row["pods_pct"] and row["pods_pct"] > 90:
            find("medium", "Capacity", f"node {md['name']}", f"{rq[2]}/{a_pods} pod slots used",
                 "Enable VPC CNI prefix delegation or use larger instances")

    # node groups (k8s view)
    ng_rows = []
    by_ng = defaultdict(list)
    for r in node_rows:
        by_ng[r["nodegroup"]].append(r)
    for ng, rs in sorted(by_ng.items()):
        c, m_ = sum(r["_cpu"] for r in rs), sum(r["_mem"] for r in rs)
        ng_rows.append({
            "nodegroup": ng, "compute": rs[0]["compute"], "nodes": len(rs),
            "ready": sum(1 for r in rs if r["ready"] == "True"),
            "instance_types": ", ".join(f"{k}×{v}" for k, v in Counter(r["instance_type"] for r in rs).most_common()),
            "capacity_type": ", ".join(sorted({r["capacity_type"] for r in rs if r["capacity_type"]})),
            "zones": ", ".join(f"{k}×{v}" for k, v in sorted(Counter(r["zone"] for r in rs).items())),
            "kubelet": ", ".join(sorted({r["kubelet"] for r in rs})),
            "cpu_alloc": round(c, 1), "mem_alloc_gib": gib(m_),
            "cpu_req_pct": pct(sum(r["_rcpu"] for r in rs), c), "mem_req_pct": pct(sum(r["_rmem"] for r in rs), m_),
            "cpu_use_pct": pct(sum(r["_ucpu"] for r in rs), c) if has_metrics else None,
            "mem_use_pct": pct(sum(r["_umem"] for r in rs), m_) if has_metrics else None,
        })

    zones = Counter(r["zone"] for r in node_rows if r["compute"] != "fargate")
    if len([z for z in zones if z]) == 1 and sum(zones.values()) > 1:
        find("medium", "Resilience", "cluster", f"All EC2 nodes are in one availability zone ({next(iter(zones))})",
             "Spread node groups across at least 2-3 AZs")
    for ng, rs in by_ng.items():
        if len({r["zone"] for r in rs}) == 1 and len(rs) > 1 and rs[0]["compute"] != "fargate" and len(zones) > 1:
            find("low", "Resilience", f"nodegroup {ng}", f"All {len(rs)} nodes in {rs[0]['zone']}",
                 "Configure the node group subnets across multiple AZs")

    tot_cpu, tot_mem = sum(r["_cpu"] for r in node_rows), sum(r["_mem"] for r in node_rows)
    tot_rcpu, tot_rmem = sum(r["_rcpu"] for r in node_rows), sum(r["_rmem"] for r in node_rows)
    cpu_req_pct, mem_req_pct = pct(tot_rcpu, tot_cpu), pct(tot_rmem, tot_mem)
    if cpu_req_pct and cpu_req_pct > 85:
        find("medium", "Capacity", "cluster", f"Cluster CPU requests at {cpu_req_pct}% of allocatable",
             "Add capacity or check the autoscaler can scale out")
    if mem_req_pct and mem_req_pct > 85:
        find("medium", "Capacity", "cluster", f"Cluster memory requests at {mem_req_pct}% of allocatable",
             "Add capacity or check the autoscaler can scale out")
    if cpu_req_pct is not None and cpu_req_pct < 25 and len(node_rows) > 3:
        find("low", "Cost", "cluster", f"Only {cpu_req_pct}% of CPU is requested across {len(node_rows)} nodes",
             "Right-size node groups or consolidate (Karpenter consolidation / smaller instances)")

    # ---------------------------------------------------------------- namespaces
    ns_items = items(raw_dir, "namespaces")
    quotas = {q["metadata"]["namespace"] for q in items(raw_dir, "resourcequotas")}
    limitranges = {q["metadata"]["namespace"] for q in items(raw_dir, "limitranges")}
    netpols = Counter(q["metadata"]["namespace"] for q in items(raw_dir, "networkpolicies"))
    ns_rows = []
    for nsi in ns_items:
        ns = nsi["metadata"]["name"]
        a = ns_agg.get(ns, ns_agg.default_factory())
        lb = nsi["metadata"].get("labels") or {}
        ns_rows.append({
            "namespace": ns, "system": "yes" if ns in SYSTEM_NS else "", "pods": a["pods"], "running": a["running"],
            "cpu_req": round(a["cpu_req"], 2), "mem_req_gib": gib(a["mem_req"]),
            "cpu_lim": round(a["cpu_lim"], 2), "mem_lim_gib": gib(a["mem_lim"]),
            "cpu_use": round(a["cpu_use"], 2) if has_metrics else None,
            "mem_use_gib": gib(a["mem_use"]) if has_metrics else None,
            "cpu_req_share_pct": pct(a["cpu_req"], tot_rcpu), "restarts": a["restarts"],
            "pods_no_requests": a["no_requests"], "quota": "yes" if ns in quotas else "",
            "limitrange": "yes" if ns in limitranges else "", "netpols": netpols.get(ns, 0),
            "pod_security": lb.get("pod-security.kubernetes.io/enforce", ""),
            "age_days": age_days(nsi["metadata"].get("creationTimestamp"), now),
        })
    app_ns = [r for r in ns_rows if not r["system"] and r["pods"] > 0]
    no_np = [r["namespace"] for r in app_ns if not r["netpols"]]
    if no_np:
        find("medium", "Network", f"{len(no_np)} namespace(s)", "No NetworkPolicy in: " + ", ".join(no_np[:15]) + ("…" if len(no_np) > 15 else ""),
             "Add default-deny + allow-list NetworkPolicies (needs a policy-capable CNI / VPC CNI network policy)")
    no_psa = [r["namespace"] for r in app_ns if not r["pod_security"]]
    if no_psa:
        find("low", "Security", f"{len(no_psa)} namespace(s)", "No Pod Security Admission enforce label: " + ", ".join(no_psa[:15]),
             "Label namespaces pod-security.kubernetes.io/enforce=baseline or restricted")
    no_quota = [r["namespace"] for r in app_ns if not r["quota"]]
    if no_quota:
        find("info", "Governance", f"{len(no_quota)} namespace(s)", "No ResourceQuota: " + ", ".join(no_quota[:15]),
             "Add quotas for shared clusters")
    default_ns = ns_agg.get("default")
    if default_ns and default_ns["pods"] > 0:
        find("low", "Governance", "namespace default", f"{default_ns['pods']} pod(s) running in the default namespace",
             "Move workloads into dedicated namespaces")

    # ---------------------------------------------------------------- workloads
    pdbs = items(raw_dir, "pdbs")
    hpas = items(raw_dir, "hpas")
    hpa_targets = {(h["metadata"]["namespace"], (h["spec"].get("scaleTargetRef") or {}).get("name")) for h in hpas}

    def pdb_covers(ns, labels):
        for pdb in pdbs:
            if pdb["metadata"]["namespace"] != ns:
                continue
            ml = ((pdb.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
            if ml and all(labels.get(k) == v for k, v in ml.items()):
                return True
        return False

    wl_rows = []
    for kind, fname in (("Deployment", "deployments"), ("StatefulSet", "statefulsets"), ("DaemonSet", "daemonsets")):
        for w in items(raw_dir, fname):
            md, spec, st = w["metadata"], w.get("spec", {}), w.get("status", {})
            ns = md["namespace"]
            tpl = (spec.get("template") or {})
            tspec = tpl.get("spec") or {}
            labels = (tpl.get("metadata") or {}).get("labels") or {}
            cs = tspec.get("containers", [])
            if kind == "DaemonSet":
                desired, ready = st.get("desiredNumberScheduled", 0), st.get("numberReady", 0)
            else:
                desired, ready = spec.get("replicas", 1) if spec.get("replicas") is not None else 1, st.get("readyReplicas", 0) or 0
            no_req = [c["name"] for c in cs if not (c.get("resources") or {}).get("requests")]
            no_lim = [c["name"] for c in cs if not ((c.get("resources") or {}).get("limits") or {}).get("memory")]
            no_ready = [c["name"] for c in cs if not c.get("readinessProbe")]
            no_live = [c["name"] for c in cs if not c.get("livenessProbe")]
            latest = [c["image"] for c in cs if image_parts(c.get("image", ""))[2] in ("", "latest")]
            row = {
                "kind": kind, "namespace": ns, "name": md["name"], "system": "yes" if ns in SYSTEM_NS else "",
                "desired": desired, "ready": ready, "healthy": "yes" if ready >= desired else "NO",
                "hpa": "yes" if (ns, md["name"]) in hpa_targets else "",
                "pdb": "yes" if pdb_covers(ns, labels) else "",
                "containers": len(cs), "no_requests": ",".join(no_req), "no_mem_limit": ",".join(no_lim),
                "no_readiness": ",".join(no_ready), "no_liveness": ",".join(no_live),
                "images": ";".join(c.get("image", "") for c in cs),
                "service_account": tspec.get("serviceAccountName", "default"),
                "age_days": age_days(md.get("creationTimestamp"), now),
            }
            wl_rows.append(row)
            res = f"{kind.lower()} {ns}/{md['name']}"
            if ready < desired:
                find("high" if ready == 0 else "medium", "Workloads", res, f"{ready}/{desired} replicas ready",
                     "Check pod events and rollout status")
            if ns in SYSTEM_NS:
                continue
            if no_req:
                find("medium", "Reliability", res, "Containers without resource requests: " + ", ".join(no_req),
                     "Set CPU/memory requests so scheduling and autoscaling work")
            if no_lim:
                find("low", "Reliability", res, "Containers without memory limits: " + ", ".join(no_lim),
                     "Set memory limits to contain leaks")
            if latest:
                find("medium", "Supply chain", res, "Unpinned image tag: " + ", ".join(latest),
                     "Pin to an immutable version tag or digest")
            if kind == "Deployment" and desired == 1:
                find("low", "Resilience", res, "Single replica", "Run 2+ replicas for anything user-facing")
            if kind != "DaemonSet" and desired >= 2 and not row["pdb"]:
                find("low", "Resilience", res, "No PodDisruptionBudget", "Add a PDB so node upgrades don't take all replicas down")
            if kind != "DaemonSet" and no_ready:
                find("low", "Reliability", res, "No readiness probe: " + ", ".join(no_ready),
                     "Add readiness probes so traffic only hits ready pods")
            if row["service_account"] == "default":
                find("info", "Security", res, "Uses the default service account",
                     "Use a dedicated service account (and IRSA / Pod Identity for AWS access)")

    # ---------------------------------------------------------------- images
    img_rows = []
    for img, v in images.items():
        reg, repo, tag = image_parts(img)
        img_rows.append({"image": img, "registry": reg, "registry_kind": registry_kind(reg), "repository": repo,
                         "tag": tag or "(none)", "pods": v["pods"], "namespaces": ", ".join(sorted(v["namespaces"])),
                         "workloads": len(v["workloads"])})
    img_rows.sort(key=lambda r: (-r["pods"], r["image"]))
    public_imgs = [r for r in img_rows if r["registry_kind"] == "public"]
    if public_imgs:
        find("medium", "Supply chain", f"{len(public_imgs)} image(s)",
             "Images pulled directly from public registries: " + ", ".join(sorted({r['registry'] for r in public_imgs})),
             "Mirror into private ECR (or an approved registry/pull-through cache) and pull from there")
    reg_rows = [{"registry": k, "registry_kind": registry_kind(k), "images": v,
                 "pods": sum(r["pods"] for r in img_rows if r["registry"] == k)}
                for k, v in Counter(r["registry"] for r in img_rows).most_common()]

    # ---------------------------------------------------------------- storage
    sc_rows, pv_rows, pvc_rows = [], [], []
    for sc in items(raw_dir, "storageclasses"):
        md = sc["metadata"]
        ann = md.get("annotations") or {}
        params = sc.get("parameters") or {}
        default = ann.get("storageclass.kubernetes.io/is-default-class") == "true"
        row = {"name": md["name"], "default": "yes" if default else "", "provisioner": sc.get("provisioner", ""),
               "type": params.get("type", ""), "encrypted": params.get("encrypted", ""),
               "kms_key": "yes" if params.get("kmsKeyId") else "", "reclaim": sc.get("reclaimPolicy", ""),
               "binding": sc.get("volumeBindingMode", ""), "expand": "yes" if sc.get("allowVolumeExpansion") else ""}
        sc_rows.append(row)
        if default and (row["type"] == "gp2" or row["provisioner"] == "kubernetes.io/aws-ebs"):
            find("low", "Storage", f"storageclass {md['name']}", "Default StorageClass is gp2 / in-tree EBS",
                 "Make an ebs.csi.aws.com gp3 class the default (cheaper, faster)")
        if "ebs" in row["provisioner"] and row["encrypted"] != "true":
            find("medium", "Storage", f"storageclass {md['name']}", "EBS StorageClass does not set encrypted=true",
                 "Set parameters.encrypted: \"true\" (and kmsKeyId if a CMK is required); or confirm account-level EBS default encryption")
    for pv in items(raw_dir, "pvs"):
        md, spec, st = pv["metadata"], pv.get("spec", {}), pv.get("status", {})
        claim = spec.get("claimRef") or {}
        csi = spec.get("csi") or {}
        pv_rows.append({"name": md["name"], "capacity": (spec.get("capacity") or {}).get("storage", ""),
                        "status": st.get("phase", ""), "storageclass": spec.get("storageClassName", ""),
                        "reclaim": spec.get("persistentVolumeReclaimPolicy", ""),
                        "claim": f"{claim.get('namespace', '')}/{claim.get('name', '')}" if claim else "",
                        "driver": csi.get("driver", ""), "volume_id": csi.get("volumeHandle", ""),
                        "zone": (md.get("labels") or {}).get("topology.kubernetes.io/zone", ""),
                        "age_days": age_days(md.get("creationTimestamp"), now)})
        if st.get("phase") in ("Released", "Failed"):
            find("low", "Storage", f"pv {md['name']}", f"PersistentVolume is {st.get('phase')}",
                 "Reclaim or delete it (it may still cost money as an EBS volume)")
    for pvc in items(raw_dir, "pvcs"):
        md, spec, st = pvc["metadata"], pvc.get("spec", {}), pvc.get("status", {})
        pvc_rows.append({"namespace": md["namespace"], "name": md["name"], "status": st.get("phase", ""),
                         "requested": ((spec.get("resources") or {}).get("requests") or {}).get("storage", ""),
                         "capacity": (st.get("capacity") or {}).get("storage", ""),
                         "storageclass": spec.get("storageClassName", ""), "volume": spec.get("volumeName", ""),
                         "access": ",".join(spec.get("accessModes") or [])})
        if st.get("phase") == "Pending":
            find("medium", "Storage", f"pvc {md['namespace']}/{md['name']}", "PVC is Pending",
                 "Check the StorageClass, CSI driver and AZ of the consuming pod")

    # ---------------------------------------------------------------- networking
    svc_rows, ing_rows = [], []
    for s in items(raw_dir, "services"):
        md, spec, st = s["metadata"], s.get("spec", {}), s.get("status", {})
        ann = md.get("annotations") or {}
        lb = [i.get("hostname") or i.get("ip") for i in ((st.get("loadBalancer") or {}).get("ingress") or [])]
        scheme = ann.get("service.beta.kubernetes.io/aws-load-balancer-scheme", "")
        internal = ann.get("service.beta.kubernetes.io/aws-load-balancer-internal", "")
        if spec.get("type") == "LoadBalancer" and not scheme:
            scheme = "internal" if internal in ("true", "0.0.0.0/0") else "internet-facing (default)"
        svc_rows.append({"namespace": md["namespace"], "name": md["name"], "type": spec.get("type", ""),
                         "cluster_ip": spec.get("clusterIP", ""), "ports": ", ".join(
                             f"{p.get('port')}/{p.get('protocol', 'TCP')}" for p in spec.get("ports") or []),
                         "lb_scheme": scheme if spec.get("type") == "LoadBalancer" else "",
                         "lb_type": ann.get("service.beta.kubernetes.io/aws-load-balancer-type", "") if spec.get("type") == "LoadBalancer" else "",
                         "external": ", ".join(x for x in lb if x) or ", ".join(spec.get("externalIPs") or [])})
        if spec.get("type") == "LoadBalancer" and scheme.startswith("internet-facing"):
            find("high", "Network", f"service {md['namespace']}/{md['name']}",
                 "Internet-facing load balancer" + (" (no scheme annotation, so the AWS default applies)" if "default" in scheme else ""),
                 "Confirm this is approved; otherwise set aws-load-balancer-scheme: internal")
        if spec.get("type") == "NodePort" and md["namespace"] not in SYSTEM_NS:
            find("low", "Network", f"service {md['namespace']}/{md['name']}", "NodePort service",
                 "Prefer ClusterIP behind an ingress/load balancer")
    for i in items(raw_dir, "ingresses"):
        md, spec = i["metadata"], i.get("spec", {})
        ann = md.get("annotations") or {}
        hosts = sorted({r.get("host", "*") for r in spec.get("rules") or []})
        tls = bool(spec.get("tls")) or "certificate-arn" in " ".join(ann.keys())
        scheme = ann.get("alb.ingress.kubernetes.io/scheme", "")
        ing_rows.append({"namespace": md["namespace"], "name": md["name"],
                         "class": spec.get("ingressClassName") or ann.get("kubernetes.io/ingress.class", ""),
                         "hosts": ", ".join(hosts), "tls": "yes" if tls else "NO", "alb_scheme": scheme,
                         "address": ", ".join(x.get("hostname") or x.get("ip", "") for x in
                                              ((i.get("status") or {}).get("loadBalancer") or {}).get("ingress") or [])})
        if not tls:
            find("medium", "Network", f"ingress {md['namespace']}/{md['name']}", "Ingress has no TLS configured",
                 "Terminate TLS (ACM certificate on the ALB or a tls: block)")
        if scheme == "internet-facing":
            find("high", "Network", f"ingress {md['namespace']}/{md['name']}", "Internet-facing ALB",
                 "Confirm this is approved for the system boundary")

    # ---------------------------------------------------------------- RBAC
    rbac_rows = []
    for b in items(raw_dir, "clusterrolebindings"):
        role = (b.get("roleRef") or {}).get("name", "")
        if role not in ("cluster-admin", "admin"):
            continue
        for s in b.get("subjects") or []:
            subj = f"{s.get('kind')}:{(s.get('namespace') + '/') if s.get('namespace') else ''}{s.get('name')}"
            system = s.get("name", "").startswith("system:") or s.get("namespace") in SYSTEM_NS
            rbac_rows.append({"binding": b["metadata"]["name"], "role": role, "subject": subj,
                              "system": "yes" if system else ""})
            if not system:
                find("high", "Security", f"clusterrolebinding {b['metadata']['name']}", f"{subj} has {role}",
                     "Confirm need; prefer scoped Roles and EKS access entries with least privilege")

    # ---------------------------------------------------------------- events
    ev_rows = []
    for e in items(raw_dir, "events"):
        io = e.get("involvedObject") or {}
        ev_rows.append({"last_seen": e.get("lastTimestamp") or e.get("eventTime") or "", "namespace": e["metadata"].get("namespace", ""),
                        "object": f"{io.get('kind', '')}/{io.get('name', '')}", "reason": e.get("reason", ""),
                        "count": e.get("count") or 1, "message": (e.get("message") or "")[:300]})
    ev_rows.sort(key=lambda r: r["last_seen"], reverse=True)
    ev_reasons = [{"reason": k, "events": v} for k, v in Counter(r["reason"] for r in ev_rows).most_common(15)]

    # ---------------------------------------------------------------- platform components
    comp_rows = []
    for r in wl_rows:
        if r["system"]:
            comp_rows.append({"component": r["name"], "namespace": r["namespace"], "kind": r["kind"],
                              "ready": f"{r['ready']}/{r['desired']}", "images": r["images"]})
    crd_groups = Counter((c.get("spec") or {}).get("group", "") for c in items(raw_dir, "crds"))
    crd_rows = [{"api_group": k, "crds": v} for k, v in crd_groups.most_common()]
    hook_rows = []
    for kind, fname in (("Validating", "webhooks_validating"), ("Mutating", "webhooks_mutating")):
        for w in items(raw_dir, fname):
            for h in w.get("webhooks") or []:
                svc = ((h.get("clientConfig") or {}).get("service") or {})
                hook_rows.append({"type": kind, "config": w["metadata"]["name"], "webhook": h.get("name", ""),
                                  "failure_policy": h.get("failurePolicy", ""), "timeout_s": h.get("timeoutSeconds", ""),
                                  "service": f"{svc.get('namespace', '')}/{svc.get('name', '')}" if svc else "url"})

    # ---------------------------------------------------------------- AWS control plane
    aws_rows, aws_ng_rows, addon_rows, fargate_rows = [], [], [], []
    if aws_cluster:
        vpc = aws_cluster.get("resourcesVpcConfig") or {}
        logging_types = [t for lg in ((aws_cluster.get("logging") or {}).get("clusterLogging") or [])
                         if lg.get("enabled") for t in lg.get("types", [])]
        enc = aws_cluster.get("encryptionConfig") or []
        access = aws_cluster.get("accessConfig") or {}
        upg = aws_cluster.get("upgradePolicy") or {}
        facts = [
            ("EKS cluster name", aws_cluster.get("name")), ("ARN", aws_cluster.get("arn")),
            ("Status", aws_cluster.get("status")), ("Kubernetes version", aws_cluster.get("version")),
            ("Platform version", aws_cluster.get("platformVersion")), ("Created", aws_cluster.get("createdAt")),
            ("Support policy", upg.get("supportType", "")),
            ("Endpoint public access", vpc.get("endpointPublicAccess")),
            ("Endpoint private access", vpc.get("endpointPrivateAccess")),
            ("Public access CIDRs", ", ".join(vpc.get("publicAccessCidrs") or [])),
            ("VPC", vpc.get("vpcId")), ("Subnets", len(vpc.get("subnetIds") or [])),
            ("Cluster security group", vpc.get("clusterSecurityGroupId")),
            ("Service IPv4 CIDR", (aws_cluster.get("kubernetesNetworkConfig") or {}).get("serviceIpv4Cidr")),
            ("IP family", (aws_cluster.get("kubernetesNetworkConfig") or {}).get("ipFamily")),
            ("Control plane logging", ", ".join(logging_types) or "none"),
            ("Secrets envelope encryption", "yes (KMS)" if enc else "no"),
            ("Authentication mode", access.get("authenticationMode", "")),
            ("OIDC issuer", ((aws_cluster.get("identity") or {}).get("oidc") or {}).get("issuer")),
            ("Health issues", len(((aws_cluster.get("health") or {}).get("issues")) or [])),
        ]
        aws_rows = [{"setting": k, "value": "" if v is None else str(v)} for k, v in facts]
        if vpc.get("endpointPublicAccess"):
            cidrs = vpc.get("publicAccessCidrs") or []
            sev = "high" if "0.0.0.0/0" in cidrs else "medium"
            find(sev, "Control plane", "EKS endpoint", f"API endpoint is publicly accessible (CIDRs: {', '.join(cidrs)})",
                 "Disable public access (private endpoint only) or restrict CIDRs")
        missing = [t for t in ("api", "audit", "authenticator") if t not in logging_types]
        if missing:
            find("medium", "Control plane", "EKS logging", "Control plane log types not enabled: " + ", ".join(missing),
                 "Enable api, audit and authenticator logs to CloudWatch (usually required for ATO evidence)")
        if not enc:
            find("high", "Control plane", "EKS encryption", "Kubernetes secrets are not envelope-encrypted with KMS",
                 "Enable encryptionConfig with a customer-managed KMS key")
        if access.get("authenticationMode") == "CONFIG_MAP":
            find("low", "Control plane", "EKS access", "Authentication mode is CONFIG_MAP (aws-auth only)",
                 "Move to API_AND_CONFIG_MAP / API and use EKS access entries")
        if upg.get("supportType") == "EXTENDED":
            find("info", "Versions", "EKS version", f"Cluster is on the EXTENDED support policy (version {aws_cluster.get('version')})",
                 "Extended support costs more per hour; plan the upgrade")
        for iss in ((aws_cluster.get("health") or {}).get("issues")) or []:
            find("high", "Control plane", "EKS health", f"{iss.get('code')}: {iss.get('message')}", "See EKS console > Health")
        for ng in aws_ngs:
            sc = ng.get("scalingConfig") or {}
            issues = ((ng.get("health") or {}).get("issues")) or []
            lt = ng.get("launchTemplate") or {}
            aws_ng_rows.append({"nodegroup": ng.get("nodegroupName"), "status": ng.get("status"),
                                "version": ng.get("version"), "release": ng.get("releaseVersion"),
                                "ami_type": ng.get("amiType"), "capacity": ng.get("capacityType"),
                                "instance_types": ", ".join(ng.get("instanceTypes") or []),
                                "min": sc.get("minSize"), "desired": sc.get("desiredSize"), "max": sc.get("maxSize"),
                                "disk_gb": ng.get("diskSize", ""), "subnets": len(ng.get("subnets") or []),
                                "launch_template": f"{lt.get('name', '')}:{lt.get('version', '')}" if lt else "",
                                "health_issues": "; ".join(f"{i.get('code')}: {i.get('message')}" for i in issues)})
            if issues:
                find("high", "Nodes", f"nodegroup {ng.get('nodegroupName')}", f"{len(issues)} health issue(s): {issues[0].get('code')}",
                     "See the node group Health tab in the EKS console")
            if ng.get("version") and aws_cluster.get("version") and ng["version"] != aws_cluster["version"]:
                find("medium", "Versions", f"nodegroup {ng.get('nodegroupName')}",
                     f"Node group on {ng['version']}, control plane on {aws_cluster['version']}", "Update the node group")
            if sc.get("desiredSize") == sc.get("maxSize") and sc.get("maxSize"):
                find("low", "Capacity", f"nodegroup {ng.get('nodegroupName')}", "Desired size equals max size (no headroom)",
                     "Raise maxSize so the autoscaler can add nodes")
        for ad in aws_addons:
            issues = ((ad.get("health") or {}).get("issues")) or []
            addon_rows.append({"addon": ad.get("addonName"), "version": ad.get("addonVersion"), "status": ad.get("status"),
                               "service_account_role": "yes" if ad.get("serviceAccountRoleArn") or ad.get("podIdentityAssociations") else "",
                               "health_issues": "; ".join(i.get("code", "") for i in issues)})
            if ad.get("status") not in ("ACTIVE", None) or issues:
                find("medium", "Add-ons", f"addon {ad.get('addonName')}", f"Status {ad.get('status')} {' '.join(i.get('code', '') for i in issues)}",
                     "Check the add-on in the EKS console")
        for fp in aws_fargate:
            fargate_rows.append({"profile": fp.get("fargateProfileName"), "status": fp.get("status"),
                                 "selectors": "; ".join(f"{s.get('namespace')}{(' ' + json.dumps(s.get('labels'))) if s.get('labels') else ''}"
                                                        for s in fp.get("selectors") or []),
                                 "subnets": len(fp.get("subnets") or [])})
    elif not any("aws" in e for e in errors):
        errors.append("aws: AWS CLI data not collected (no aws CLI or COLLECT_AWS=false); control-plane checks skipped")

    # ---------------------------------------------------------------- versions
    ver_rows = [{"component": "control plane", "version": cp_ver, "count": 1}]
    ver_rows += [{"component": "kubelet", "version": k, "count": v} for k, v in Counter(r["kubelet"] for r in node_rows).most_common()]
    ver_rows += [{"component": "OS image", "version": k, "count": v} for k, v in Counter(r["os_image"] for r in node_rows).most_common()]
    ver_rows += [{"component": "container runtime", "version": k, "count": v} for k, v in Counter(r["runtime"] for r in node_rows).most_common()]
    if len({r["os_image"] for r in node_rows}) > 2:
        find("info", "Versions", "nodes", f"{len({r['os_image'] for r in node_rows})} different OS images in use",
             "Converge on one AMI release per node group")

    # ---------------------------------------------------------------- wrap up
    for r in node_rows:
        for k in [k for k in r if k.startswith("_")]:
            del r[k]
    F.sort(key=lambda f: (SEV_ORDER[f["severity"]], f["category"], f["resource"]))
    sev_counts = Counter(f["severity"] for f in F)
    ready_nodes = sum(1 for r in node_rows if r["ready"] == "True")

    summary = {
        "cluster": name, "context": context, "collected_at": collected,
        "is_eks": "-eks-" in cp_ver or any(r["instance_id"].startswith("i-") for r in node_rows) or bool(aws_cluster),
        "control_plane": cp_ver, "eks_platform": aws_cluster.get("platformVersion", ""),
        "region": (aws_cluster.get("arn", "").split(":")[3] if aws_cluster.get("arn") else
                   (node_rows[0]["zone"][:-1] if node_rows and node_rows[0]["zone"] else "")),
        "nodes": len(node_rows), "nodes_ready": ready_nodes,
        "nodegroups": len(ng_rows), "zones": len([z for z in zones if z]),
        "spot_nodes": sum(1 for r in node_rows if r["capacity_type"].upper() == "SPOT"),
        "fargate_nodes": sum(1 for r in node_rows if r["compute"] == "fargate"),
        "namespaces": len(ns_rows), "app_namespaces": len(app_ns),
        "pods": len(pod_rows), "pods_running": phase_count.get("Running", 0),
        "pods_pending": phase_count.get("Pending", 0), "pods_failed": phase_count.get("Failed", 0),
        "problem_pods": len(problem_pods), "workloads": len(wl_rows),
        "workloads_unhealthy": sum(1 for r in wl_rows if r["healthy"] == "NO"),
        "cpu_alloc": round(tot_cpu, 1), "mem_alloc_gib": gib(tot_mem),
        "cpu_req_pct": cpu_req_pct, "mem_req_pct": mem_req_pct,
        "cpu_use_pct": pct(sum(v[0] for v in top_nodes.values()), tot_cpu) if has_metrics else None,
        "mem_use_pct": pct(sum(v[1] for v in top_nodes.values()), tot_mem) if has_metrics else None,
        "has_metrics": has_metrics, "has_aws": bool(aws_cluster),
        "images": len(img_rows), "public_images": len(public_imgs),
        "pvs": len(pv_rows), "storage_gib": round(sum(mem(r["capacity"]) for r in pv_rows) / 2**30, 1),
        "lb_services": sum(1 for r in svc_rows if r["type"] == "LoadBalancer"), "ingresses": len(ing_rows),
        "warning_events": len(ev_rows),
        "findings": {s: sev_counts.get(s, 0) for s in SEV_ORDER},
        "collection_warnings": len(errors),
    }

    return {
        "summary": summary,
        "findings": F,
        "tables": {
            "nodes": node_rows, "nodegroups": ng_rows, "aws_nodegroups": aws_ng_rows, "namespaces": ns_rows,
            "workloads": wl_rows, "problem_pods": problem_pods, "pods": pod_rows, "images": img_rows,
            "registries": reg_rows, "storageclasses": sc_rows, "pvs": pv_rows, "pvcs": pvc_rows,
            "services": svc_rows, "ingresses": ing_rows, "security_pods": sec_rows, "admin_bindings": rbac_rows,
            "events": ev_rows, "event_reasons": ev_reasons, "components": comp_rows, "crd_groups": crd_rows,
            "webhooks": hook_rows, "aws_cluster": aws_rows, "aws_addons": addon_rows, "fargate": fargate_rows,
            "versions": ver_rows, "zones": [{"zone": k or "(none)", "nodes": v} for k, v in sorted(zones.items())],
            "collection_warnings": [{"warning": e} for e in errors],
        },
    }
__EOF_001__
chmod +x "bin/analyze.py"

mkdir -p "bin"
cat > "bin/build_report.py" <<'__EOF_002__'
#!/usr/bin/env python3
"""
build_report.py - render HTML + CSV reports from collect.sh output.

  python3 bin/build_report.py --raw out/raw --out out/report [--title "Program X"]

Output:
  out/report/index.html                fleet summary (all clusters)
  out/report/fleet_clusters.csv        one row per cluster
  out/report/fleet_findings.csv        every finding, every cluster
  out/report/<cluster>/summary.html    one-page cluster summary
  out/report/<cluster>/detail.html     full detail, every section linkable (#nodes, #workloads, ...)
  out/report/<cluster>/csv/*.csv       every table as CSV
  out/report/<cluster>/model.json      everything, machine-readable

HTML is fully self-contained (inline CSS/JS, no external requests). Tables read
fine with JS stripped (e.g. in Confluence); JS only adds sort + filter.
"""
import argparse
import csv
import html
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import analyze, SEV_ORDER  # noqa: E402

MAX_HTML_ROWS = int(os.environ.get("MAX_HTML_ROWS", "1500"))

# ----------------------------------------------------------------------------- column specs
# (key, label, kind)  kind: text | num | pct | sev | flag
C = {
    "findings": [("severity", "Severity", "sev"), ("category", "Category", "text"), ("resource", "Resource", "text"),
                 ("finding", "Finding", "text"), ("recommendation", "Recommendation", "text")],
    "nodes": [("node", "Node", "text"), ("nodegroup", "Node group", "text"), ("compute", "Compute", "text"),
              ("instance_type", "Instance", "text"), ("capacity_type", "Capacity", "text"), ("zone", "AZ", "text"),
              ("ready", "Ready", "flag"), ("schedulable", "Sched.", "flag"), ("pressure", "Pressure", "text"),
              ("kubelet", "Kubelet", "text"), ("os_image", "OS image", "text"), ("kernel", "Kernel", "text"),
              ("runtime", "Runtime", "text"), ("cpu_alloc", "CPU alloc", "num"), ("mem_alloc_gib", "Mem GiB", "num"),
              ("cpu_req_pct", "CPU req %", "pct"), ("mem_req_pct", "Mem req %", "pct"),
              ("cpu_use_pct", "CPU use %", "pct"), ("mem_use_pct", "Mem use %", "pct"),
              ("pods", "Pods", "num"), ("pods_max", "Max pods", "num"), ("taints", "Taints", "text"),
              ("instance_id", "Instance ID", "text"), ("age_days", "Age (d)", "num")],
    "nodegroups": [("nodegroup", "Node group", "text"), ("compute", "Compute", "text"), ("nodes", "Nodes", "num"),
                   ("ready", "Ready", "num"), ("instance_types", "Instance types", "text"),
                   ("capacity_type", "Capacity", "text"), ("zones", "AZs", "text"), ("kubelet", "Kubelet", "text"),
                   ("cpu_alloc", "vCPU", "num"), ("mem_alloc_gib", "Mem GiB", "num"),
                   ("cpu_req_pct", "CPU req %", "pct"), ("mem_req_pct", "Mem req %", "pct"),
                   ("cpu_use_pct", "CPU use %", "pct"), ("mem_use_pct", "Mem use %", "pct")],
    "aws_nodegroups": [("nodegroup", "Node group", "text"), ("status", "Status", "flag"), ("version", "K8s", "text"),
                       ("release", "AMI release", "text"), ("ami_type", "AMI type", "text"), ("capacity", "Capacity", "text"),
                       ("instance_types", "Instance types", "text"), ("min", "Min", "num"), ("desired", "Desired", "num"),
                       ("max", "Max", "num"), ("disk_gb", "Disk GB", "num"), ("subnets", "Subnets", "num"),
                       ("launch_template", "Launch template", "text"), ("health_issues", "Health issues", "text")],
    "namespaces": [("namespace", "Namespace", "text"), ("system", "System", "text"), ("pods", "Pods", "num"),
                   ("running", "Running", "num"), ("cpu_req", "CPU req", "num"), ("mem_req_gib", "Mem req GiB", "num"),
                   ("cpu_lim", "CPU lim", "num"), ("mem_lim_gib", "Mem lim GiB", "num"), ("cpu_use", "CPU use", "num"),
                   ("mem_use_gib", "Mem use GiB", "num"), ("cpu_req_share_pct", "% of cluster CPU req", "pct"),
                   ("restarts", "Restarts", "num"), ("pods_no_requests", "Pods w/o requests", "num"),
                   ("quota", "Quota", "text"), ("limitrange", "LimitRange", "text"), ("netpols", "NetPols", "num"),
                   ("pod_security", "PSA enforce", "text"), ("age_days", "Age (d)", "num")],
    "workloads": [("kind", "Kind", "text"), ("namespace", "Namespace", "text"), ("name", "Name", "text"),
                  ("desired", "Desired", "num"), ("ready", "Ready", "num"), ("healthy", "Healthy", "flag"),
                  ("hpa", "HPA", "text"), ("pdb", "PDB", "text"), ("no_requests", "No requests", "text"),
                  ("no_mem_limit", "No mem limit", "text"), ("no_readiness", "No readiness", "text"),
                  ("no_liveness", "No liveness", "text"), ("service_account", "Service account", "text"),
                  ("images", "Images", "text"), ("age_days", "Age (d)", "num")],
    "problem_pods": [("namespace", "Namespace", "text"), ("pod", "Pod", "text"), ("owner_kind", "Owner kind", "text"),
                     ("owner", "Owner", "text"), ("node", "Node", "text"), ("phase", "Phase", "flag"),
                     ("reason", "Reason", "text"), ("restarts", "Restarts", "num"), ("age_days", "Age (d)", "num")],
    "pods": [("namespace", "Namespace", "text"), ("pod", "Pod", "text"), ("owner_kind", "Owner kind", "text"),
             ("owner", "Owner", "text"), ("node", "Node", "text"), ("phase", "Phase", "flag"), ("reason", "Reason", "text"),
             ("restarts", "Restarts", "num"), ("cpu_req_m", "CPU req m", "num"), ("mem_req_mib", "Mem req MiB", "num"),
             ("cpu_lim_m", "CPU lim m", "num"), ("mem_lim_mib", "Mem lim MiB", "num"), ("qos", "QoS", "text"),
             ("age_days", "Age (d)", "num"), ("images", "Images", "text")],
    "images": [("image", "Image", "text"), ("registry", "Registry", "text"), ("registry_kind", "Registry kind", "flag"),
               ("tag", "Tag", "text"), ("pods", "Pods", "num"), ("workloads", "Workloads", "num"),
               ("namespaces", "Namespaces", "text")],
    "registries": [("registry", "Registry", "text"), ("registry_kind", "Kind", "flag"), ("images", "Images", "num"),
                   ("pods", "Pods", "num")],
    "storageclasses": [("name", "Name", "text"), ("default", "Default", "text"), ("provisioner", "Provisioner", "text"),
                       ("type", "Type", "text"), ("encrypted", "Encrypted", "flag"), ("kms_key", "KMS key", "text"),
                       ("reclaim", "Reclaim", "text"), ("binding", "Binding mode", "text"), ("expand", "Expandable", "text")],
    "pvs": [("name", "PV", "text"), ("capacity", "Size", "text"), ("status", "Status", "flag"),
            ("storageclass", "StorageClass", "text"), ("claim", "Claim", "text"), ("driver", "Driver", "text"),
            ("volume_id", "Volume ID", "text"), ("zone", "AZ", "text"), ("reclaim", "Reclaim", "text"),
            ("age_days", "Age (d)", "num")],
    "pvcs": [("namespace", "Namespace", "text"), ("name", "PVC", "text"), ("status", "Status", "flag"),
             ("requested", "Requested", "text"), ("capacity", "Capacity", "text"), ("storageclass", "StorageClass", "text"),
             ("access", "Access", "text"), ("volume", "Volume", "text")],
    "services": [("namespace", "Namespace", "text"), ("name", "Service", "text"), ("type", "Type", "text"),
                 ("ports", "Ports", "text"), ("lb_scheme", "LB scheme", "flag"), ("lb_type", "LB type", "text"),
                 ("external", "External address", "text"), ("cluster_ip", "Cluster IP", "text")],
    "ingresses": [("namespace", "Namespace", "text"), ("name", "Ingress", "text"), ("class", "Class", "text"),
                  ("hosts", "Hosts", "text"), ("tls", "TLS", "flag"), ("alb_scheme", "ALB scheme", "flag"),
                  ("address", "Address", "text")],
    "security_pods": [("namespace", "Namespace", "text"), ("pod", "Pod", "text"), ("owner", "Owner", "text"),
                      ("flags", "Elevated settings", "text")],
    "admin_bindings": [("binding", "ClusterRoleBinding", "text"), ("role", "Role", "text"), ("subject", "Subject", "text"),
                       ("system", "System", "text")],
    "events": [("last_seen", "Last seen", "text"), ("namespace", "Namespace", "text"), ("object", "Object", "text"),
               ("reason", "Reason", "text"), ("count", "Count", "num"), ("message", "Message", "text")],
    "event_reasons": [("reason", "Reason", "text"), ("events", "Events", "num")],
    "components": [("component", "Component", "text"), ("namespace", "Namespace", "text"), ("kind", "Kind", "text"),
                   ("ready", "Ready", "text"), ("images", "Images", "text")],
    "crd_groups": [("api_group", "API group", "text"), ("crds", "CRDs", "num")],
    "webhooks": [("type", "Type", "text"), ("config", "Configuration", "text"), ("webhook", "Webhook", "text"),
                 ("failure_policy", "Failure policy", "text"), ("timeout_s", "Timeout s", "num"), ("service", "Service", "text")],
    "aws_cluster": [("setting", "Setting", "text"), ("value", "Value", "text")],
    "aws_addons": [("addon", "Add-on", "text"), ("version", "Version", "text"), ("status", "Status", "flag"),
                   ("service_account_role", "IAM role", "text"), ("health_issues", "Health issues", "text")],
    "fargate": [("profile", "Profile", "text"), ("status", "Status", "flag"), ("selectors", "Selectors", "text"),
                ("subnets", "Subnets", "num")],
    "versions": [("component", "Component", "text"), ("version", "Version", "text"), ("count", "Nodes", "num")],
    "zones": [("zone", "Availability zone", "text"), ("nodes", "Nodes", "num")],
    "collection_warnings": [("warning", "Warning", "text")],
}

BAD_FLAGS = {"False", "Unknown", "no", "NO", "Pending", "Failed", "Released", "public", "internet-facing",
             "internet-facing (default)", "DEGRADED", "CREATE_FAILED", "UPDATE_FAILED", "", "false"}
GOOD_FLAGS = {"True", "yes", "Running", "Bound", "Available", "ACTIVE", "private-ecr", "internal", "true", "Succeeded"}

# ----------------------------------------------------------------------------- HTML bits
CSS = """
:root{--bg:#f6f7f9;--surface:#fff;--ink:#191919;--ink2:#5c5c5c;--line:#e3e5e8;--accent:#257de0;--track:#e9edf2;
--crit:#dc3c3d;--high:#f18a59;--med:#fbb315;--good:#0aac23;--low:#8a94a3}
@media (prefers-color-scheme:dark){:root{--bg:#111;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--line:#2c2c2c;
--accent:#338ced;--track:#2a2f36;--low:#7d8794}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;
background:var(--bg);color:var(--ink)}a{color:var(--accent)}
header{background:var(--surface);border-bottom:1px solid var(--line);padding:18px 28px}
header h1{margin:0 0 4px;font-size:22px}header .meta{color:var(--ink2);font-size:13px}
nav{position:sticky;top:0;z-index:5;background:var(--surface);border-bottom:1px solid var(--line);padding:8px 28px;
display:flex;flex-wrap:wrap;gap:4px 14px;font-size:13px}nav a{text-decoration:none}
main{padding:20px 28px;max-width:1700px}section{margin:0 0 30px}
h2{font-size:18px;margin:0 0 10px;padding-top:6px}h3{font-size:15px;margin:18px 0 8px}
.note{color:var(--ink2);font-size:13px;margin:0 0 8px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px;margin:0 0 20px}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.tile .k{color:var(--ink2);font-size:12px}.tile .v{font-size:24px;font-weight:600;margin-top:2px;font-variant-numeric:tabular-nums}
.tile .s{color:var(--ink2);font-size:12px}
.meter{height:8px;background:var(--track);border-radius:4px;margin-top:8px;overflow:hidden}
.meter i{display:block;height:100%;background:var(--accent);border-radius:4px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:18px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:14px 16px;overflow:auto}
.tw{background:var(--surface);border:1px solid var(--line);border-radius:8px;overflow:auto;max-height:640px}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th,td{padding:6px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{position:sticky;top:0;background:var(--surface);font-weight:600;white-space:nowrap;cursor:pointer;user-select:none}
th.n,td.n{text-align:right;font-variant-numeric:tabular-nums}tbody tr:hover{background:rgba(37,125,224,.06)}
table{width:auto;min-width:100%}td{white-space:nowrap}
td.w{white-space:normal;min-width:240px;max-width:560px;overflow-wrap:anywhere}
section{scroll-margin-top:70px}
.filter{margin:0 0 8px;padding:6px 10px;border:1px solid var(--line);border-radius:6px;width:300px;
background:var(--surface);color:var(--ink)}
.sev{display:inline-flex;align-items:center;gap:5px;font-weight:600;white-space:nowrap}
.sev:before{content:"";width:10px;height:10px;border-radius:50%;background:var(--low)}
.sev.critical:before{background:var(--crit)}.sev.high:before{background:var(--high)}
.sev.medium:before{background:var(--med)}.sev.info:before{background:transparent;border:2px solid var(--low);width:6px;height:6px}
.bad{color:var(--crit);font-weight:600}.ok{color:inherit}
.pc{display:inline-flex;align-items:center;gap:6px}.pc b{display:inline-block;width:44px;height:6px;background:var(--track);border-radius:3px;overflow:hidden}
.pc b i{display:block;height:100%;background:var(--accent)}.pc.hot b i{background:var(--crit)}
.sevbar{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px}
.fleet td:first-child a{font-weight:600}
footer{color:var(--ink2);font-size:12px;padding:10px 28px 30px}
@media print{nav{display:none}.tw{max-height:none}th{position:static}}
"""

JS = """
document.querySelectorAll('table.t').forEach(function(t){
  var ths=t.tHead.rows[0].cells;
  Array.prototype.forEach.call(ths,function(th,i){th.addEventListener('click',function(){
    var dir=th.dataset.dir==='a'?'d':'a';Array.prototype.forEach.call(ths,function(x){delete x.dataset.dir});th.dataset.dir=dir;
    var rows=Array.prototype.slice.call(t.tBodies[0].rows);
    rows.sort(function(a,b){var x=a.cells[i].dataset.v||a.cells[i].textContent,y=b.cells[i].dataset.v||b.cells[i].textContent;
      var nx=parseFloat(x),ny=parseFloat(y);var c=(!isNaN(nx)&&!isNaN(ny))?nx-ny:x.localeCompare(y);return dir==='a'?c:-c});
    rows.forEach(function(r){t.tBodies[0].appendChild(r)});});});
  var f=document.querySelector('input[data-for="'+t.id+'"]');
  if(f)f.addEventListener('input',function(){var q=f.value.toLowerCase();
    Array.prototype.forEach.call(t.tBodies[0].rows,function(r){r.style.display=r.textContent.toLowerCase().indexOf(q)>-1?'':'none'})});
});
"""

e = lambda s: html.escape("" if s is None else str(s))


def cell(v, kind):
    if kind == "sev":
        return f'<td data-v="{SEV_ORDER.get(v, 9)}"><span class="sev {e(v)}">{e(v.upper())}</span></td>'
    if kind == "pct":
        if v is None:
            return '<td class="n" data-v="-1">–</td>'
        hot = " hot" if v >= 90 else ""
        return (f'<td class="n" data-v="{v}"><span class="pc{hot}"><b><i style="width:{min(v, 100)}%"></i></b>'
                f'{v:.0f}%</span></td>')
    if kind == "num":
        return f'<td class="n">{"–" if v in (None, "") else e(v)}</td>'
    if kind == "flag":
        s = "" if v is None else str(v)
        cls = "bad" if s in BAD_FLAGS and s != "" else ""
        return f'<td class="{cls}">{e(s)}</td>'
    return f'<td class="w">{e(v)}</td>' if kind == "wrap" else f"<td>{e(v)}</td>"


WRAP = {"finding", "recommendation", "message", "images", "namespaces", "taints", "flags", "selectors",
        "health_issues", "value", "warning", "instance_types", "zones", "kubelet", "image", "resource"}


def table(tid, rows, cols, filt=True, limit=MAX_HTML_ROWS, csv_name=None):
    if not rows:
        return '<p class="note">None found.</p>'
    cols = [(k, l, "wrap" if kind == "text" and k in WRAP else kind) for k, l, kind in cols]
    head = "".join(f'<th class="{"n" if k in ("num", "pct") else ""}">{e(lbl)}</th>' for _, lbl, k in cols)
    body = "".join("<tr>" + "".join(cell(r.get(key), kind) for key, _, kind in cols) + "</tr>" for r in rows[:limit])
    more = ""
    if len(rows) > limit:
        more = f'<p class="note">Showing {limit} of {len(rows)} rows. Full data in csv/{csv_name or tid}.csv.</p>'
    f = (f'<input class="filter" placeholder="Filter {len(rows)} rows…" data-for="{tid}">' if filt and len(rows) > 8 else "")
    return f'{f}<div class="tw"><table class="t" id="{tid}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{more}'


def tile(k, v, s="", meter=None):
    m = f'<div class="meter"><i style="width:{min(meter, 100)}%"></i></div>' if meter is not None else ""
    return f'<div class="tile"><div class="k">{e(k)}</div><div class="v">{e(v)}</div><div class="s">{e(s)}</div>{m}</div>'


def sev_line(counts):
    return '<div class="sevbar">' + "".join(
        f'<span class="sev {s}">{counts.get(s, 0)} {s}</span>' for s in SEV_ORDER) + "</div>"


def page(title, subtitle, nav, body):
    navh = "".join(f'<a href="{e(h)}">{e(t)}</a>' for t, h in nav)
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{e(title)}</title><style>{CSS}</style></head><body><header><h1>{e(title)}</h1>"
            f'<div class="meta">{subtitle}</div></header><nav>{navh}</nav><main>{body}</main>'
            f'<footer>Generated read-only from kubectl{" and the AWS EKS API" if "AWS" in subtitle else ""}. '
            f"Click a column header to sort.</footer><script>{JS}</script></body></html>")


def fmt_pct(v):
    return "–" if v is None else f"{v:.0f}%"


# ----------------------------------------------------------------------------- pages
def cluster_pages(m, title_prefix):
    s, t, F = m["summary"], m["tables"], m["findings"]
    sub = (f'Context <b>{e(s["context"])}</b> · Kubernetes <b>{e(s["control_plane"])}</b>'
           f'{" · EKS platform " + e(s["eks_platform"]) if s["eks_platform"] else ""}'
           f'{" · " + e(s["region"]) if s["region"] else ""} · collected {e(s["collected_at"])}'
           f'{" · AWS API data included" if s["has_aws"] else ""}')

    tiles = "".join([
        tile("Nodes ready", f'{s["nodes_ready"]}/{s["nodes"]}', f'{s["nodegroups"]} groups · {s["zones"]} AZs'),
        tile("Pods running", f'{s["pods_running"]}/{s["pods"]}', f'{s["pods_pending"]} pending · {s["problem_pods"]} with issues'),
        tile("Workloads", s["workloads"], f'{s["workloads_unhealthy"]} not fully ready'),
        tile("CPU requested", fmt_pct(s["cpu_req_pct"]), f'of {s["cpu_alloc"]} vCPU allocatable', s["cpu_req_pct"]),
        tile("Memory requested", fmt_pct(s["mem_req_pct"]), f'of {s["mem_alloc_gib"]} GiB', s["mem_req_pct"]),
        tile("CPU in use", fmt_pct(s["cpu_use_pct"]), "live (metrics-server)" if s["has_metrics"] else "metrics-server not available", s["cpu_use_pct"]),
        tile("Memory in use", fmt_pct(s["mem_use_pct"]), "live (metrics-server)" if s["has_metrics"] else "metrics-server not available", s["mem_use_pct"]),
        tile("Images", s["images"], f'{s["public_images"]} from public registries'),
        tile("Persistent storage", f'{s["storage_gib"]} GiB', f'{s["pvs"]} volumes'),
        tile("Exposure", f'{s["lb_services"]} LB · {s["ingresses"]} ing', "LoadBalancer services · ingresses"),
    ])
    top = [f for f in F if f["severity"] in ("critical", "high")][:20] or F[:10]

    summary_body = f"""
<section id="overview"><div class="tiles">{tiles}</div>
<div class="card"><b>Findings</b>{sev_line(s["findings"])}
<p class="note" style="margin-top:8px">Full list: <a href="detail.html#findings">detail report › Findings</a>.
{"Collection warnings: " + str(s["collection_warnings"]) + " (see detail report)." if s["collection_warnings"] else ""}</p></div></section>
<section id="top-findings"><h2>Top findings</h2>{table("top_findings", top, C["findings"], filt=False)}</section>
<section id="capacity"><h2>Capacity by node group</h2>
<p class="note">Requested = sum of pod requests ÷ allocatable. In use needs metrics-server. <a href="detail.html#nodes">Per-node detail</a></p>
{table("ng_summary", t["nodegroups"], C["nodegroups"], filt=False)}</section>
<div class="grid2">
<section id="versions"><h2>Versions</h2>{table("versions_s", t["versions"], C["versions"], filt=False)}</section>
<section id="zones"><h2>Availability zones</h2>{table("zones_s", t["zones"], C["zones"], filt=False)}
{("<h3>EKS add-ons</h3>" + table("addons_s", t["aws_addons"], C["aws_addons"], filt=False)) if t["aws_addons"] else ""}</section>
</div>
<section id="namespaces"><h2>Top namespaces by CPU requested</h2>
{table("ns_s", sorted(t["namespaces"], key=lambda r: -r["cpu_req"])[:12], C["namespaces"][:12], filt=False)}
<p class="note"><a href="detail.html#namespaces">All namespaces</a></p></section>
"""
    summary_nav = [("Overview", "#overview"), ("Top findings", "#top-findings"), ("Capacity", "#capacity"),
                   ("Versions", "#versions"), ("AZs", "#zones"), ("Namespaces", "#namespaces"),
                   ("Detail report ›", "detail.html"), ("All clusters", "../index.html")]
    summary_html = page(f"{title_prefix}{s['cluster']} · Summary", sub, summary_nav, summary_body)

    sections = [
        ("findings", "Findings", f'{sev_line(s["findings"])}<p class="note">Rules are heuristics: review before acting.</p>'
                                 + table("findings", F, C["findings"])),
        ("aws", "EKS control plane (AWS API)",
         (table("aws_cluster", t["aws_cluster"], C["aws_cluster"], filt=False)
          + "<h3>Managed node groups</h3>" + table("aws_nodegroups", t["aws_nodegroups"], C["aws_nodegroups"])
          + "<h3>EKS add-ons</h3>" + table("aws_addons", t["aws_addons"], C["aws_addons"])
          + "<h3>Fargate profiles</h3>" + table("fargate", t["fargate"], C["fargate"]))
         if s["has_aws"] else '<p class="note">Not collected. Run with the aws CLI available and EKS_CLUSTER_MAP set if contexts are not EKS ARNs.</p>'),
        ("nodes", "Nodes", table("nodes", t["nodes"], C["nodes"])),
        ("nodegroups", "Node groups (from node labels)", table("nodegroups", t["nodegroups"], C["nodegroups"])),
        ("namespaces", "Namespaces", table("namespaces", t["namespaces"], C["namespaces"])),
        ("workloads", "Workloads", '<p class="note">Deployments, StatefulSets and DaemonSets. Hygiene columns list the containers missing each setting.</p>'
                                   + table("workloads", t["workloads"], C["workloads"])),
        ("pods", "Pods with problems", '<p class="note">Pending, failing, crash-looping or ≥10 restarts. Every pod is in csv/pods.csv.</p>'
                                       + table("problem_pods", t["problem_pods"], C["problem_pods"])),
        ("images", "Images", "<h3>By registry</h3>" + table("registries", t["registries"], C["registries"], filt=False)
                             + "<h3>All images</h3>" + table("images", t["images"], C["images"])),
        ("storage", "Storage", "<h3>StorageClasses</h3>" + table("storageclasses", t["storageclasses"], C["storageclasses"], filt=False)
                               + "<h3>PersistentVolumeClaims</h3>" + table("pvcs", t["pvcs"], C["pvcs"])
                               + "<h3>PersistentVolumes</h3>" + table("pvs", t["pvs"], C["pvs"])),
        ("network", "Networking", "<h3>Services</h3>" + table("services", t["services"], C["services"])
                                  + "<h3>Ingresses</h3>" + table("ingresses", t["ingresses"], C["ingresses"])),
        ("security", "Security", "<h3>cluster-admin / admin bindings</h3>" + table("admin_bindings", t["admin_bindings"], C["admin_bindings"])
                                 + "<h3>Pods with elevated settings (non-system namespaces)</h3>"
                                 + table("security_pods", t["security_pods"], C["security_pods"])),
        ("platform", "Platform components", "<h3>System workloads</h3>" + table("components", t["components"], C["components"])
                                            + "<h3>Admission webhooks</h3>" + table("webhooks", t["webhooks"], C["webhooks"])
                                            + "<h3>CRDs by API group</h3>" + table("crd_groups", t["crd_groups"], C["crd_groups"])),
        ("events", "Warning events", "<h3>Top reasons</h3>" + table("event_reasons", t["event_reasons"], C["event_reasons"], filt=False)
                                     + "<h3>Recent</h3>" + table("events", t["events"], C["events"])),
        ("collection", "Collection warnings", table("collection_warnings", t["collection_warnings"], C["collection_warnings"], filt=False)),
    ]
    detail_body = "".join(f'<section id="{sid}"><h2>{e(title)}</h2>{body}</section>' for sid, title, body in sections)
    detail_nav = [(title.split(" (")[0], f"#{sid}") for sid, title, _ in sections] + [("‹ Summary", "summary.html"), ("All clusters", "../index.html")]
    detail_html = page(f"{title_prefix}{s['cluster']} · Detail", sub, detail_nav, detail_body)
    return summary_html, detail_html


def fleet_page(models, title, unreachable=()):
    rows = []
    for m in models:
        s = m["summary"]
        rows.append(s)
    cols = [("cluster", "Cluster", "text"), ("control_plane", "Kubernetes", "text"), ("region", "Region", "text"),
            ("nodes", "Nodes", "num"), ("nodes_ready", "Ready", "num"), ("pods", "Pods", "num"),
            ("problem_pods", "Problem pods", "num"), ("cpu_alloc", "vCPU", "num"), ("cpu_req_pct", "CPU req %", "pct"),
            ("mem_req_pct", "Mem req %", "pct"), ("cpu_use_pct", "CPU use %", "pct"),
            ("f_critical", "Critical", "num"), ("f_high", "High", "num"), ("f_medium", "Medium", "num"),
            ("f_low", "Low", "num"), ("collected_at", "Collected", "text")]
    head = "".join(f'<th class="{"n" if k in ("num", "pct") else ""}">{e(l)}</th>' for _, l, k in cols)
    body = ""
    for s in rows:
        r = dict(s, **{f"f_{k}": v for k, v in s["findings"].items()})
        tds = "".join(cell(r.get(k), kind) for k, _, kind in cols[1:])
        body += (f'<tr><td><a href="{e(s["cluster"])}/summary.html">{e(s["cluster"])}</a> · '
                 f'<a href="{e(s["cluster"])}/detail.html">detail</a></td>{tds}</tr>')
    for u in unreachable:
        body += (f'<tr><td><b>{e(u["cluster"])}</b></td><td class="bad" colspan="{len(cols) - 1}">'
                 f'UNREACHABLE: {e(u["error"])}</td></tr>')
    tot = {k: sum(m["summary"]["findings"][k] for m in models) for k in SEV_ORDER}
    tiles = "".join([
        tile("Clusters", len(models) + len(unreachable), f"{len(unreachable)} unreachable" if unreachable else "all reachable"),
        tile("Nodes", sum(m["summary"]["nodes"] for m in models), f'{sum(m["summary"]["nodes_ready"] for m in models)} ready'),
        tile("Pods", sum(m["summary"]["pods"] for m in models), f'{sum(m["summary"]["problem_pods"] for m in models)} with issues'),
        tile("vCPU allocatable", round(sum(m["summary"]["cpu_alloc"] for m in models), 1)),
        tile("Critical + high findings", tot["critical"] + tot["high"]),
    ])
    allf = [dict(f, cluster=m["summary"]["cluster"]) for m in models for f in m["findings"]]
    allf.sort(key=lambda f: (SEV_ORDER[f["severity"]], f["cluster"]))
    fcols = [("cluster", "Cluster", "text")] + C["findings"]
    top = [f for f in allf if f["severity"] in ("critical", "high")]
    body_html = f"""
<section id="overview"><div class="tiles">{tiles}</div><div class="card"><b>Findings, all clusters</b>{sev_line(tot)}</div></section>
<section id="clusters"><h2>Clusters</h2><div class="tw fleet"><table class="t" id="clusters_t"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div></section>
<section id="findings"><h2>Critical and high findings</h2>{table("fleet_findings", top, fcols)}
<p class="note">Every finding: fleet_findings.csv</p></section>"""
    when = max((m["summary"]["collected_at"] for m in models), default="")
    return page(f"{title} · Fleet summary", f"{len(models)} cluster(s) · collected {e(when)}",
                [("Overview", "#overview"), ("Clusters", "#clusters"), ("Findings", "#findings")], body_html)


def write_csv(path, rows, cols=None):
    if cols is None:
        keys = []
        for r in rows:
            for k in r:
                if k not in keys:
                    keys.append(k)
        cols = keys
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", default="out/raw")
    ap.add_argument("--out", default="out/report")
    ap.add_argument("--title", default=os.environ.get("REPORT_TITLE", "EKS Platform Report"))
    a = ap.parse_args()

    dirs = sorted(d for d in os.listdir(a.raw) if os.path.isdir(os.path.join(a.raw, d)))
    clusters = [d for d in dirs if os.path.exists(os.path.join(a.raw, d, "version.json"))]
    unreachable = []
    for d in dirs:
        if d in clusters:
            continue
        err = open(os.path.join(a.raw, d, "_errors.txt")).read().strip() if os.path.exists(os.path.join(a.raw, d, "_errors.txt")) else ""
        unreachable.append({"cluster": d, "error": err[:400]})
        print(f"  {d}: UNREACHABLE")
    if not clusters and not unreachable:
        sys.exit(f"No cluster data in {a.raw} (run collect.sh first)")
    models = []
    for c in clusters:
        m = analyze(os.path.join(a.raw, c))
        models.append(m)
        od = os.path.join(a.out, c)
        os.makedirs(os.path.join(od, "csv"), exist_ok=True)
        sh, dh = cluster_pages(m, f"{a.title} · ")
        open(os.path.join(od, "summary.html"), "w").write(sh)
        open(os.path.join(od, "detail.html"), "w").write(dh)
        write_csv(os.path.join(od, "csv", "findings.csv"), m["findings"], [k for k, _, _ in C["findings"]])
        for name, rows in m["tables"].items():
            write_csv(os.path.join(od, "csv", f"{name}.csv"), rows,
                      [k for k, _, _ in C[name]] if name in C and name != "pods" else None)
        json.dump(m, open(os.path.join(od, "model.json"), "w"), indent=1, default=str)
        s = m["summary"]
        print(f"  {c}: {s['nodes']} nodes, {s['pods']} pods, findings "
              + " ".join(f"{k}={v}" for k, v in s["findings"].items() if v))

    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "index.html"), "w").write(fleet_page(models, a.title, unreachable))
    flat = []
    for m in models:
        s = dict(m["summary"])
        for k, v in s.pop("findings").items():
            s[f"findings_{k}"] = v
        s["status"] = "OK"
        flat.append(s)
    for u in unreachable:
        flat.append({"cluster": u["cluster"], "status": "UNREACHABLE", "error": u["error"]})
    write_csv(os.path.join(a.out, "fleet_clusters.csv"), flat)
    write_csv(os.path.join(a.out, "fleet_findings.csv"),
              [dict(f, cluster=m["summary"]["cluster"]) for m in models for f in m["findings"]]
              + [{"cluster": u["cluster"], "severity": "critical", "category": "Collection", "resource": "cluster",
                  "finding": "Cluster API unreachable: " + u["error"], "recommendation": "Check network path and credentials"}
                 for u in unreachable],
              ["cluster"] + [k for k, _, _ in C["findings"]])
    print(f"Reports written to {a.out}/ (open index.html)")


if __name__ == "__main__":
    main()
__EOF_002__
chmod +x "bin/build_report.py"

mkdir -p "bin"
cat > "bin/collect.sh" <<'__EOF_003__'
#!/usr/bin/env bash
# =============================================================================
# collect.sh - READ-ONLY inventory of one or more EKS clusters.
#
# Writes raw JSON per cluster into $RAW_DIR/<cluster>/ for build_report.py.
# Never reads Secrets or ConfigMap contents. Never changes anything.
#
# Env:
#   KUBE_CONTEXTS      space-separated kubeconfig contexts (default: current context)
#   RAW_DIR            default ./out/raw
#   REQUEST_TIMEOUT    kubectl timeout per call, default 60s
#   COLLECT_AWS        auto|true|false  (default auto = use aws CLI if present)
#   EKS_CLUSTER_MAP    "context=eksName@region ..." when the context name is not
#                      an EKS ARN (for example Rancher contexts)
#   AWS_REGION         fallback region for the aws CLI
#   EVENT_LIMIT        max Warning events kept per cluster, default 300
#
# Requires: kubectl. Optional: aws CLI v2 (adds control-plane / nodegroup / add-on data).
# =============================================================================
set -uo pipefail

RAW_DIR="${RAW_DIR:-./out/raw}"
REQUEST_TIMEOUT="${REQUEST_TIMEOUT:-60s}"
COLLECT_AWS="${COLLECT_AWS:-auto}"
EKS_CLUSTER_MAP="${EKS_CLUSTER_MAP:-}"
EVENT_LIMIT="${EVENT_LIMIT:-300}"

log()  { echo "[$(date -u +%H:%M:%S)] $*"; }
warn() { echo "[$(date -u +%H:%M:%S)] WARN: $*" >&2; }

command -v kubectl >/dev/null 2>&1 || { echo "ERROR: kubectl not found" >&2; exit 1; }

if [[ -z "${KUBE_CONTEXTS:-}" ]]; then
  KUBE_CONTEXTS="$(kubectl config current-context 2>/dev/null || true)"
  [[ -n "$KUBE_CONTEXTS" ]] || { echo "ERROR: no current context; set KUBE_CONTEXTS" >&2; exit 1; }
fi

use_aws=false
if [[ "$COLLECT_AWS" == "true" ]] || { [[ "$COLLECT_AWS" == "auto" ]] && command -v aws >/dev/null 2>&1; }; then
  use_aws=true
fi

safe_name() { echo "$1" | sed -E 's#^arn:aws[a-z-]*:eks:[^:]+:[0-9]+:cluster/##; s#[^A-Za-z0-9._-]+#_#g'; }

# Resolve "eksName region" for a context: explicit map, then ARN-style context name.
eks_target() {
  local ctx="$1" pair
  for pair in $EKS_CLUSTER_MAP; do
    if [[ "${pair%%=*}" == "$ctx" ]]; then
      local v="${pair#*=}"
      echo "${v%@*} ${v#*@}"; return 0
    fi
  done
  if [[ "$ctx" =~ ^arn:aws[a-z-]*:eks:([^:]+):[0-9]+:cluster/(.+)$ ]]; then
    echo "${BASH_REMATCH[2]} ${BASH_REMATCH[1]}"; return 0
  fi
  return 1
}

FAILED=0
for ctx in $KUBE_CONTEXTS; do
  name="$(safe_name "$ctx")"
  dir="$RAW_DIR/$name"
  mkdir -p "$dir"
  : > "$dir/_errors.txt"
  log "=== Cluster: $name (context: $ctx)"

  k() { kubectl --context "$ctx" --request-timeout="$REQUEST_TIMEOUT" "$@"; }

  # get <file> <kubectl args...>  -> JSON list; on failure an empty list + error note
  get() {
    local file="$1"; shift
    if ! k get "$@" -o json > "$dir/$file.json" 2> "$dir/.err"; then
      echo "$file: $(tr '\n' ' ' < "$dir/.err")" >> "$dir/_errors.txt"
      echo '{"items":[]}' > "$dir/$file.json"
      warn "$name: could not read $file"
    fi
  }

  # Reachability check first; skip the cluster if the API is down.
  if ! k version -o json > "$dir/version.json" 2> "$dir/.err"; then
    warn "$name: API not reachable, skipping ($(head -c 200 "$dir/.err"))"
    echo "version: $(tr '\n' ' ' < "$dir/.err")" >> "$dir/_errors.txt"
    rm -f "$dir/version.json" "$dir/.err"
    echo "$ctx" > "$dir/context.txt"
    date -u +%Y-%m-%dT%H:%M:%SZ > "$dir/unreachable.txt"
    FAILED=$((FAILED + 1)); continue
  fi

  get nodes                 nodes
  get namespaces            namespaces
  get pods                  pods -A
  get deployments           deployments -A
  get statefulsets          statefulsets -A
  get daemonsets            daemonsets -A
  get jobs                  jobs -A
  get cronjobs              cronjobs -A
  get hpas                  horizontalpodautoscalers -A
  get pdbs                  poddisruptionbudgets -A
  get services              services -A
  get ingresses             ingresses -A
  get networkpolicies       networkpolicies -A
  get pvs                   persistentvolumes
  get pvcs                  persistentvolumeclaims -A
  get storageclasses        storageclasses
  get resourcequotas        resourcequotas -A
  get limitranges           limitranges -A
  get clusterrolebindings   clusterrolebindings
  get priorityclasses       priorityclasses
  get crds                  customresourcedefinitions
  get webhooks_validating   validatingwebhookconfigurations
  get webhooks_mutating     mutatingwebhookconfigurations

  # Warning events only, newest last; trimmed to EVENT_LIMIT
  get events_all events -A --field-selector type=Warning
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$dir/events_all.json" "$dir/events.json" "$EVENT_LIMIT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
items = sorted(d.get("items", []), key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
json.dump({"items": items[-int(sys.argv[3]):]}, open(sys.argv[2], "w"))
PY
    rm -f "$dir/events_all.json"
  else
    mv "$dir/events_all.json" "$dir/events.json"
  fi

  # Live usage (needs metrics-server). Plain text; absence is fine.
  k top nodes --no-headers > "$dir/top_nodes.txt" 2>/dev/null || : > "$dir/top_nodes.txt"
  k top pods -A --no-headers > "$dir/top_pods.txt" 2>/dev/null || : > "$dir/top_pods.txt"

  # API server health checks
  k get --raw '/readyz?verbose' > "$dir/readyz.txt" 2>/dev/null || : > "$dir/readyz.txt"

  # ---- AWS side (control plane config, node groups, add-ons, Fargate) -------
  echo "{}" > "$dir/aws_cluster.json"
  echo '{"nodegroups":[]}' > "$dir/aws_nodegroups.json"
  echo '{"addons":[]}' > "$dir/aws_addons.json"
  echo '{"fargateProfiles":[]}' > "$dir/aws_fargate.json"
  if $use_aws; then
    if target="$(eks_target "$ctx")"; then
      read -r eks region <<< "$target"
      region="${region:-${AWS_REGION:-}}"
      log "$name: aws eks describe ($eks in ${region:-default region})"
      a() { aws --region "$region" --output json "$@"; }
      if a eks describe-cluster --name "$eks" > "$dir/aws_cluster.json" 2> "$dir/.err"; then
        python3 - "$eks" "$region" "$dir" <<'PY' 2>> "$dir/_errors.txt" || true
import json, subprocess, sys
eks, region, d = sys.argv[1:4]
def aws(*args):
    out = subprocess.run(["aws", "--region", region, "--output", "json", *args],
                         capture_output=True, text=True)
    if out.returncode != 0:
        print("aws " + " ".join(args) + ": " + out.stderr.strip().replace("\n", " "))
        return None
    return json.loads(out.stdout or "{}")
ngs = (aws("eks", "list-nodegroups", "--cluster-name", eks) or {}).get("nodegroups", [])
json.dump({"nodegroups": [x["nodegroup"] for n in ngs
           if (x := aws("eks", "describe-nodegroup", "--cluster-name", eks, "--nodegroup-name", n))]},
          open(f"{d}/aws_nodegroups.json", "w"))
ads = (aws("eks", "list-addons", "--cluster-name", eks) or {}).get("addons", [])
json.dump({"addons": [x["addon"] for n in ads
           if (x := aws("eks", "describe-addon", "--cluster-name", eks, "--addon-name", n))]},
          open(f"{d}/aws_addons.json", "w"))
fps = (aws("eks", "list-fargate-profiles", "--cluster-name", eks) or {}).get("fargateProfileNames", [])
json.dump({"fargateProfiles": [x["fargateProfile"] for n in fps
           if (x := aws("eks", "describe-fargate-profile", "--cluster-name", eks, "--fargate-profile-name", n))]},
          open(f"{d}/aws_fargate.json", "w"))
PY
      else
        echo "aws describe-cluster: $(tr '\n' ' ' < "$dir/.err")" >> "$dir/_errors.txt"
        echo "{}" > "$dir/aws_cluster.json"
        warn "$name: aws describe-cluster failed (check IAM: eks:Describe*/List*)"
      fi
    else
      echo "aws: no EKS name for context '$ctx' (set EKS_CLUSTER_MAP)" >> "$dir/_errors.txt"
      warn "$name: skipping AWS calls, context is not an EKS ARN and not in EKS_CLUSTER_MAP"
    fi
  fi

  date -u +%Y-%m-%dT%H:%M:%SZ > "$dir/collected_at.txt"
  echo "$ctx" > "$dir/context.txt"
  rm -f "$dir/.err"
  errs=$(grep -c . "$dir/_errors.txt" || true)
  log "$name: done (${errs} collection warnings)"
done

log "Raw data in $RAW_DIR"
[[ "$FAILED" -gt 0 ]] && warn "$FAILED cluster(s) unreachable"
exit 0
__EOF_003__
chmod +x "bin/collect.sh"

mkdir -p "bin"
cat > "bin/run.sh" <<'__EOF_004__'
#!/usr/bin/env bash
# run.sh - collect + build in one go. All collect.sh env vars apply.
#   ./bin/run.sh                 real clusters (current kube context, or KUBE_CONTEXTS)
#   ./bin/run.sh --demo          fake data, no cluster needed (to see the reports)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$ROOT/out}"

if [[ "${1:-}" == "--demo" ]]; then
  export PATH="$ROOT/test/fake-bin:$PATH"
  export KUBE_CONTEXTS="${KUBE_CONTEXTS:-arn:aws:eks:us-gov-west-1:111122223333:cluster/demo-prod arn:aws:eks:us-gov-west-1:111122223333:cluster/demo-dev}"
  export REPORT_TITLE="${REPORT_TITLE:-EKS Platform Report (DEMO DATA)}"
  OUT_DIR="$ROOT/out-demo"
fi

command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 is required" >&2; exit 1; }
rm -rf "$OUT_DIR/raw" "$OUT_DIR/report"
RAW_DIR="$OUT_DIR/raw" "$ROOT/bin/collect.sh"
python3 "$ROOT/bin/build_report.py" --raw "$OUT_DIR/raw" --out "$OUT_DIR/report"
echo
echo "Open: $OUT_DIR/report/index.html"
__EOF_004__
chmod +x "bin/run.sh"

mkdir -p "deploy"
cat > "deploy/harness-step.yaml" <<'__EOF_005__'
# Example Harness steps. Adapt names/identifiers to your template.
# Option A: Run step in a CI (Build) stage. Image needs bash, python3, kubectl
# (and aws CLI v2 for the control-plane section). Use an image from your
# approved internal registry; nothing here pulls from the internet at runtime.
- step:
    type: Run
    name: EKS inventory report
    identifier: eks_inventory_report
    spec:
      connectorRef: <+input>            # registry connector for the image
      image: <+input>                   # e.g. <your-ecr>/platform/kubectl-python-aws:1.31
      shell: Bash
      envVariables:
        KUBE_CONTEXTS: <+pipeline.variables.kube_contexts>   # space-separated
        EKS_CLUSTER_MAP: <+pipeline.variables.eks_cluster_map>   # only if contexts are not EKS ARNs
        AWS_REGION: us-gov-west-1
        REPORT_TITLE: <+pipeline.variables.report_title>
        OUT_DIR: /harness/eks-report/out
      command: |
        set -euo pipefail
        cd /harness/eks-report            # repo cloned by the stage, or copy from File Store
        # kubeconfig: generate it here, e.g. one cluster per line:
        #   aws eks update-kubeconfig --region us-gov-west-1 --name prod-cluster
        ./bin/run.sh
        # Hand files to your existing Confluence publishing steps:
        echo "REPORT_DIR=$OUT_DIR/report" >> "$DRONE_OUTPUT"
      outputVariables:
        - name: REPORT_DIR

# Option B: Shell Script step on the delegate (CD/Custom stage).
# The delegate needs python3 + kubectl (+ aws CLI) installed, e.g. via INIT_SCRIPT,
# and network reach to the cluster API endpoints.
- step:
    type: ShellScript
    name: EKS inventory report
    identifier: eks_inventory_report_delegate
    spec:
      shell: Bash
      onDelegate: true
      source:
        type: Inline
        spec:
          script: |
            set -euo pipefail
            export KUBE_CONTEXTS="<+pipeline.variables.kube_contexts>"
            export OUT_DIR=/tmp/eks-report-<+pipeline.sequenceId>
            /opt/eks-report/bin/run.sh
            REPORT_DIR="$OUT_DIR/report"
      outputVariables:
        - name: REPORT_DIR
          type: String
          value: REPORT_DIR
    timeout: 20m
__EOF_005__

mkdir -p "deploy"
cat > "deploy/iam-readonly-policy.json" <<'__EOF_006__'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "EksReportReadOnly",
      "Effect": "Allow",
      "Action": [
        "eks:DescribeCluster",
        "eks:ListNodegroups",
        "eks:DescribeNodegroup",
        "eks:ListAddons",
        "eks:DescribeAddon",
        "eks:ListFargateProfiles",
        "eks:DescribeFargateProfile"
      ],
      "Resource": "*"
    }
  ]
}
__EOF_006__

mkdir -p "deploy"
cat > "deploy/readonly-rbac.yaml" <<'__EOF_007__'
# Read-only identity for the report. Apply once per cluster, then map the
# Harness delegate / pipeline IAM role to the group "eks-report-readers"
# (EKS access entry with kubernetesGroups, or aws-auth mapRoles).
# Deliberately excludes Secrets and ConfigMaps.
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: eks-report-reader
rules:
  - apiGroups: [""]
    resources: [nodes, namespaces, pods, services, persistentvolumes, persistentvolumeclaims,
                resourcequotas, limitranges, events]
    verbs: [get, list]
  - apiGroups: [apps]
    resources: [deployments, statefulsets, daemonsets]
    verbs: [get, list]
  - apiGroups: [batch]
    resources: [jobs, cronjobs]
    verbs: [get, list]
  - apiGroups: [autoscaling]
    resources: [horizontalpodautoscalers]
    verbs: [get, list]
  - apiGroups: [policy]
    resources: [poddisruptionbudgets]
    verbs: [get, list]
  - apiGroups: [networking.k8s.io]
    resources: [ingresses, networkpolicies]
    verbs: [get, list]
  - apiGroups: [storage.k8s.io]
    resources: [storageclasses]
    verbs: [get, list]
  - apiGroups: [rbac.authorization.k8s.io]
    resources: [clusterrolebindings]
    verbs: [get, list]
  - apiGroups: [scheduling.k8s.io]
    resources: [priorityclasses]
    verbs: [get, list]
  - apiGroups: [apiextensions.k8s.io]
    resources: [customresourcedefinitions]
    verbs: [get, list]
  - apiGroups: [admissionregistration.k8s.io]
    resources: [validatingwebhookconfigurations, mutatingwebhookconfigurations]
    verbs: [get, list]
  - apiGroups: [metrics.k8s.io]
    resources: [nodes, pods]
    verbs: [get, list]
  - nonResourceURLs: ["/readyz", "/readyz/*", "/version"]
    verbs: [get]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: eks-report-reader
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: eks-report-reader
subjects:
  - apiGroup: rbac.authorization.k8s.io
    kind: Group
    name: eks-report-readers
__EOF_007__

mkdir -p "test/fake-bin"
cat > "test/fake-bin/aws" <<'__EOF_008__'
#!/usr/bin/env python3
"""Fake aws CLI for demo/testing: answers the read-only eks calls collect.sh makes."""
import json, sys

a = sys.argv[1:]
def arg(flag):
    return a[a.index(flag) + 1] if flag in a else ""
name = arg("--name") or arg("--cluster-name")
region = arg("--region") or "us-gov-west-1"
dev = "dev" in name
cmd = a[a.index("eks") + 1] if "eks" in a else ""

if cmd == "describe-cluster":
    print(json.dumps({"cluster": {
        "name": name, "arn": f"arn:aws-us-gov:eks:{region}:111122223333:cluster/{name}", "status": "ACTIVE",
        "version": "1.31", "platformVersion": "eks.18", "createdAt": "2025-03-14T10:00:00Z",
        "upgradePolicy": {"supportType": "STANDARD"},
        "resourcesVpcConfig": {"vpcId": "vpc-0a1b2c", "subnetIds": ["subnet-1", "subnet-2", "subnet-3"],
                               "clusterSecurityGroupId": "sg-0abc", "endpointPublicAccess": dev,
                               "endpointPrivateAccess": True, "publicAccessCidrs": ["0.0.0.0/0"] if dev else []},
        "kubernetesNetworkConfig": {"serviceIpv4Cidr": "172.20.0.0/16", "ipFamily": "ipv4"},
        "logging": {"clusterLogging": [{"types": ["api", "audit"], "enabled": True},
                                       {"types": ["authenticator", "controllerManager", "scheduler"], "enabled": False}]},
        "encryptionConfig": [] if dev else [{"resources": ["secrets"], "provider": {"keyArn": "arn:aws-us-gov:kms:..."}}],
        "accessConfig": {"authenticationMode": "API_AND_CONFIG_MAP"},
        "identity": {"oidc": {"issuer": f"https://oidc.eks.{region}.amazonaws.com/id/ABC123"}},
        "health": {"issues": []}}}))
elif cmd == "list-nodegroups":
    print(json.dumps({"nodegroups": ["system-ng", "apps-ng"] + ([] if dev else ["batch-spot"])}))
elif cmd == "describe-nodegroup":
    ng = arg("--nodegroup-name")
    spec = {"system-ng": ("m6i.large", "ON_DEMAND", 2, 2, 4), "apps-ng": ("m6i.2xlarge", "ON_DEMAND", 3, 5, 8),
            "batch-spot": ("c6i.xlarge", "SPOT", 0, 3, 3)}[ng]
    print(json.dumps({"nodegroup": {"nodegroupName": ng, "status": "ACTIVE", "version": "1.29" if ng == "batch-spot" else "1.31",
                                    "releaseVersion": "1.31.4-20241213", "amiType": "AL2023_x86_64_STANDARD",
                                    "capacityType": spec[1], "instanceTypes": [spec[0]],
                                    "scalingConfig": {"minSize": spec[2], "desiredSize": spec[3], "maxSize": spec[4]},
                                    "diskSize": 50, "subnets": ["subnet-1", "subnet-2"], "health": {"issues": []}}}))
elif cmd == "list-addons":
    print(json.dumps({"addons": ["vpc-cni", "coredns", "kube-proxy", "aws-ebs-csi-driver", "eks-pod-identity-agent"]}))
elif cmd == "describe-addon":
    n = arg("--addon-name")
    v = {"vpc-cni": "v1.19.0-eksbuild.1", "coredns": "v1.11.3-eksbuild.2", "kube-proxy": "v1.31.2-eksbuild.3",
         "aws-ebs-csi-driver": "v1.37.0-eksbuild.1", "eks-pod-identity-agent": "v1.3.4-eksbuild.1"}[n]
    print(json.dumps({"addon": {"addonName": n, "addonVersion": v, "status": "ACTIVE",
                                **({"serviceAccountRoleArn": "arn:aws-us-gov:iam::111122223333:role/x"} if n in ("vpc-cni", "aws-ebs-csi-driver") else {}),
                                "health": {"issues": []}}}))
elif cmd == "list-fargate-profiles":
    print(json.dumps({"fargateProfileNames": []}))
else:
    print("fake aws: unsupported " + " ".join(a), file=sys.stderr); sys.exit(1)
__EOF_008__
chmod +x "test/fake-bin/aws"

mkdir -p "test/fake-bin"
cat > "test/fake-bin/kubectl" <<'__EOF_009__'
#!/usr/bin/env python3
"""Fake kubectl for demo/testing: returns realistic, deterministic EKS-like data.
Only implements what collect.sh calls. Not used in real runs."""
import json, random, sys

args = sys.argv[1:]
ctx = "demo"
if "--context" in args:
    i = args.index("--context")
    ctx = args[i + 1]
    del args[i:i + 2]
args = [x for x in args if not x.startswith("--request-timeout")]
if args[:2] == ["config", "current-context"]:
    print("arn:aws:eks:us-gov-west-1:111122223333:cluster/demo-prod"); sys.exit(0)
if ctx.endswith("down"):
    print("Unable to connect to the server: dial tcp: i/o timeout", file=sys.stderr); sys.exit(1)

rnd = random.Random(ctx)
small = "dev" in ctx
TS = "2026-09-01T12:00:00Z"
REGION = "us-gov-west-1"
AZS = [REGION + s for s in "abc"]
L = lambda **kw: {"items": kw.get("items", [])}

def md(name, ns=None, **kw):
    m = {"name": name, "creationTimestamp": kw.pop("ts", TS)}
    if ns: m["namespace"] = ns
    m.update(kw); return m

def node_list():
    groups = [("system-ng", "m6i.large", "ON_DEMAND", 2, AZS[:2]), ("apps-ng", "m6i.2xlarge", "ON_DEMAND", 2 if small else 5, AZS),
              ("batch-spot", "c6i.xlarge", "SPOT", 0 if small else 3, AZS[:1])]
    out = []
    i = 0
    for ng, it, ct, n, zones in groups:
        for k in range(n):
            i += 1
            z = zones[k % len(zones)]
            cpu = {"m6i.large": 2, "m6i.2xlarge": 8, "c6i.xlarge": 4}[it]
            memk = {"m6i.large": 7934428, "m6i.2xlarge": 31899416, "c6i.xlarge": 7934428}[it]
            kv = "v1.29.10-eks-59bf375" if (ng == "batch-spot" and k == 0) else "v1.31.4-eks-aeac579"
            name = f"ip-10-20-{i}-{10+k}.{REGION}.compute.internal"
            conds = [{"type": "Ready", "status": "True"}, {"type": "MemoryPressure", "status": "False"},
                     {"type": "DiskPressure", "status": "False"}, {"type": "PIDPressure", "status": "False"}]
            if ng == "apps-ng" and k == 4: conds[0]["status"] = "False"
            if ng == "apps-ng" and k == 3: conds[2]["status"] = "True"
            out.append({"metadata": md(name, labels={"eks.amazonaws.com/nodegroup": ng, "node.kubernetes.io/instance-type": it,
                        "eks.amazonaws.com/capacityType": ct, "topology.kubernetes.io/zone": z,
                        "eks.amazonaws.com/nodegroup-image": "ami-0abc123"}, ts="2026-11-0%dT00:00:00Z" % (1 + k % 9)),
                        "spec": {"providerID": f"aws:///{z}/i-0{rnd.randrange(16**15):015x}",
                                 **({"unschedulable": True} if ng == "batch-spot" and k == 2 else {}),
                                 **({"taints": [{"key": "CriticalAddonsOnly", "value": "true", "effect": "NoSchedule"}]} if ng == "system-ng" else {})},
                        "status": {"capacity": {"cpu": str(cpu), "memory": f"{memk}Ki", "pods": "58"},
                                   "allocatable": {"cpu": f"{cpu*1000-80}m", "memory": f"{memk-500000}Ki", "pods": "58"},
                                   "conditions": conds,
                                   "nodeInfo": {"kubeletVersion": kv, "osImage": "Amazon Linux 2023.6.20241121" if "29" not in kv else "Amazon Linux 2",
                                                "kernelVersion": "6.1.115-126.197.amzn2023.x86_64", "containerRuntimeVersion": "containerd://1.7.23",
                                                "architecture": "amd64"}}})
    return out

NODES = node_list()

APPS = [  # ns, name, kind, replicas, image, cpu, mem, flags
    ("kube-system", "coredns", "Deployment", 2, "602401143452.dkr.ecr.us-gov-west-1.amazonaws.com/eks/coredns:v1.11.3-eksbuild.2", "100m", "70Mi", {}),
    ("kube-system", "aws-node", "DaemonSet", 0, "602401143452.dkr.ecr.us-gov-west-1.amazonaws.com/amazon-k8s-cni:v1.19.0-eksbuild.1", "25m", None, {}),
    ("kube-system", "kube-proxy", "DaemonSet", 0, "602401143452.dkr.ecr.us-gov-west-1.amazonaws.com/eks/kube-proxy:v1.31.2-eksbuild.3", "100m", None, {}),
    ("kube-system", "ebs-csi-controller", "Deployment", 2, "602401143452.dkr.ecr.us-gov-west-1.amazonaws.com/eks/aws-ebs-csi-driver:v1.37.0", "10m", "40Mi", {}),
    ("kube-system", "aws-load-balancer-controller", "Deployment", 2, "public.ecr.aws/eks/aws-load-balancer-controller:v2.10.1", "100m", "128Mi", {}),
    ("kube-system", "metrics-server", "Deployment", 1, "registry.k8s.io/metrics-server/metrics-server:v0.7.2", "100m", "200Mi", {}),
    ("payments", "payments-api", "Deployment", 3, "111122223333.dkr.ecr.us-gov-west-1.amazonaws.com/payments-api:2.14.1", "500m", "1Gi", {"pdb": True, "probes": True}),
    ("payments", "payments-worker", "Deployment", 2, "111122223333.dkr.ecr.us-gov-west-1.amazonaws.com/payments-worker:2.14.1", "1", "2Gi", {"probes": True}),
    ("payments", "redis", "StatefulSet", 1, "docker.io/bitnami/redis:7.2", "250m", "512Mi", {"pvc": True}),
    ("portal", "portal-web", "Deployment", 2, "111122223333.dkr.ecr.us-gov-west-1.amazonaws.com/portal-web:latest", None, None, {}),
    ("portal", "portal-api", "Deployment", 1, "111122223333.dkr.ecr.us-gov-west-1.amazonaws.com/portal-api:1.8.0", "250m", "512Mi", {"crash": True, "probes": True}),
    ("reporting", "report-gen", "Deployment", 1, "nginx", "100m", "128Mi", {"pending": True}),
    ("monitoring", "node-exporter", "DaemonSet", 0, "quay.io/prometheus/node-exporter:v1.8.2", "50m", "64Mi", {"host": True}),
    ("monitoring", "prometheus", "StatefulSet", 1, "quay.io/prometheus/prometheus:v2.55.0", "1", "4Gi", {"pvc": True, "probes": True}),
    ("default", "debug-tools", "Deployment", 1, "busybox:1.36", None, None, {"priv": True}),
    ("data", "etl-runner", "Deployment", 2, "111122223333.dkr.ecr.us-gov-west-1.amazonaws.com/etl:3.2.0", "2", "6Gi", {"probes": True}),
]
if small:
    APPS = [a for a in APPS if a[0] in ("kube-system", "payments", "portal")]

def container(name, img, c, m, f):
    ct = {"name": name, "image": img}
    if c or m:
        ct["resources"] = {"requests": {**({"cpu": c} if c else {}), **({"memory": m} if m else {})},
                           **({"limits": {"memory": m}} if m and f.get("probes") else {})}
    if f.get("probes"):
        ct["readinessProbe"] = {"httpGet": {"path": "/ready", "port": 8080}}
        ct["livenessProbe"] = {"httpGet": {"path": "/health", "port": 8080}}
    if f.get("priv"):
        ct["securityContext"] = {"privileged": True}
    return ct

def workloads():
    dep, sts, ds, pods = [], [], [], []
    eligible = [n for n in NODES if n["metadata"]["labels"]["eks.amazonaws.com/nodegroup"] != "system-ng"]
    sysn = [n for n in NODES if n["metadata"]["labels"]["eks.amazonaws.com/nodegroup"] == "system-ng"]
    for ns, name, kind, rep, img, c, m, f in APPS:
        labels = {"app": name}
        ct = container(name, img, c, m, f)
        tspec = {"containers": [ct], "serviceAccountName": name if f.get("probes") else "default"}
        if f.get("host"): tspec.update(hostNetwork=True, hostPID=True, volumes=[{"name": "root", "hostPath": {"path": "/"}}])
        desired = len(NODES) if kind == "DaemonSet" else rep
        ready = desired - (1 if f.get("crash") or f.get("pending") else 0)
        obj = {"metadata": md(name, ns), "spec": {"replicas": rep, "selector": {"matchLabels": labels},
               "template": {"metadata": {"labels": labels}, "spec": tspec}}}
        if kind == "DaemonSet":
            obj["status"] = {"desiredNumberScheduled": desired, "numberReady": desired}; ds.append(obj)
        elif kind == "StatefulSet":
            obj["status"] = {"readyReplicas": ready}; sts.append(obj)
        else:
            obj["status"] = {"readyReplicas": ready}; dep.append(obj)
        targets = NODES if kind == "DaemonSet" else [None] * rep
        for i, tn in enumerate(targets):
            node = tn or (sysn[i % len(sysn)] if ns == "kube-system" else eligible[(hash(name) + i) % len(eligible)])
            pname = f"{name}-{i}" if kind == "StatefulSet" else f"{name}-7f9c{rnd.randrange(16**4):04x}-{rnd.randrange(36**5):05x}"
            owner = {"kind": {"Deployment": "ReplicaSet", "StatefulSet": "StatefulSet", "DaemonSet": "DaemonSet"}[kind],
                     "name": name + ("-7f9c5d8b6" if kind == "Deployment" else "")}
            st = {"phase": "Running", "qosClass": "Burstable", "containerStatuses": [{"name": name, "restartCount": rnd.choice([0, 0, 0, 1, 2]), "state": {"running": {}}}]}
            spec = dict(tspec, nodeName=node["metadata"]["name"])
            if f.get("crash") and i == 0:
                st["containerStatuses"][0] = {"name": name, "restartCount": 47, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}
            if f.get("pending") and i == 0:
                st = {"phase": "Pending", "conditions": [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable"}]}
                spec.pop("nodeName")
            pods.append({"metadata": md(pname, ns, ownerReferences=[owner]), "spec": spec, "status": st})
    pods.append({"metadata": md("db-migrate-29001", "payments", ownerReferences=[{"kind": "Job", "name": "db-migrate-29001"}]),
                 "spec": {"containers": [{"name": "m", "image": "111122223333.dkr.ecr.us-gov-west-1.amazonaws.com/migrate:1.0"}]},
                 "status": {"phase": "Succeeded"}})
    return dep, sts, ds, pods

DEP, STS, DS, PODS = workloads()
NS = sorted({a[0] for a in APPS} | {"kube-public", "kube-node-lease"})

def get(kind):
    if kind == "nodes": return L(items=NODES)
    if kind == "namespaces":
        return L(items=[{"metadata": md(n, labels={"pod-security.kubernetes.io/enforce": "baseline"} if n == "payments" else {})} for n in NS])
    if kind == "pods": return L(items=PODS)
    if kind == "deployments": return L(items=DEP)
    if kind == "statefulsets": return L(items=STS)
    if kind == "daemonsets": return L(items=DS)
    if kind == "poddisruptionbudgets":
        return L(items=[{"metadata": md("payments-api", "payments"), "spec": {"selector": {"matchLabels": {"app": "payments-api"}}}}])
    if kind == "horizontalpodautoscalers":
        return L(items=[{"metadata": md("payments-api", "payments"), "spec": {"scaleTargetRef": {"kind": "Deployment", "name": "payments-api"}}}])
    if kind == "services":
        return L(items=[
            {"metadata": md("kubernetes", "default"), "spec": {"type": "ClusterIP", "clusterIP": "172.20.0.1", "ports": [{"port": 443}]}},
            {"metadata": md("payments-api", "payments", annotations={"service.beta.kubernetes.io/aws-load-balancer-scheme": "internal",
                            "service.beta.kubernetes.io/aws-load-balancer-type": "external"}),
             "spec": {"type": "LoadBalancer", "clusterIP": "172.20.14.9", "ports": [{"port": 443}]},
             "status": {"loadBalancer": {"ingress": [{"hostname": "internal-k8s-payments-abc.elb.us-gov-west-1.amazonaws.com"}]}}},
            {"metadata": md("portal-web", "portal"), "spec": {"type": "LoadBalancer", "clusterIP": "172.20.33.2", "ports": [{"port": 80}]},
             "status": {"loadBalancer": {"ingress": [{"hostname": "a1b2c3.elb.us-gov-west-1.amazonaws.com"}]}}},
            {"metadata": md("grafana", "monitoring"), "spec": {"type": "NodePort", "clusterIP": "172.20.40.7", "ports": [{"port": 3000}]}},
        ])
    if kind == "ingresses":
        return L(items=[{"metadata": md("portal", "portal", annotations={"alb.ingress.kubernetes.io/scheme": "internal",
                         "alb.ingress.kubernetes.io/certificate-arn": "arn:aws-us-gov:acm:..."}),
                         "spec": {"ingressClassName": "alb", "rules": [{"host": "portal.agency.internal"}]}},
                        {"metadata": md("reports", "reporting"), "spec": {"ingressClassName": "alb", "rules": [{"host": "reports.agency.internal"}]}}])
    if kind == "networkpolicies":
        return L(items=[{"metadata": md("default-deny", "payments")}])
    if kind == "persistentvolumes":
        return L(items=[{"metadata": md(f"pvc-{i:04x}-aa", labels={"topology.kubernetes.io/zone": AZS[0]}),
                         "spec": {"capacity": {"storage": s}, "storageClassName": "gp2", "persistentVolumeReclaimPolicy": "Delete",
                                  "claimRef": {"namespace": ns, "name": n}, "csi": {"driver": "ebs.csi.aws.com", "volumeHandle": f"vol-0{i}abc"}},
                         "status": {"phase": ph}} for i, (s, ns, n, ph) in enumerate(
                             [("8Gi", "payments", "data-redis-0", "Bound"), ("100Gi", "monitoring", "data-prometheus-0", "Bound"),
                              ("50Gi", "old", "legacy-data", "Released")])])
    if kind == "persistentvolumeclaims":
        return L(items=[{"metadata": md(n, ns), "spec": {"storageClassName": "gp2", "accessModes": ["ReadWriteOnce"],
                         "resources": {"requests": {"storage": s}}, "volumeName": v},
                         "status": {"phase": ph, "capacity": {"storage": s} if ph == "Bound" else {}}}
                        for n, ns, s, v, ph in [("data-redis-0", "payments", "8Gi", "pvc-0000-aa", "Bound"),
                                                ("data-prometheus-0", "monitoring", "100Gi", "pvc-0001-aa", "Bound"),
                                                ("scratch", "reporting", "20Gi", "", "Pending")]])
    if kind == "storageclasses":
        return L(items=[{"metadata": md("gp2", annotations={"storageclass.kubernetes.io/is-default-class": "true"}),
                         "provisioner": "kubernetes.io/aws-ebs", "parameters": {"type": "gp2", "fsType": "ext4"},
                         "reclaimPolicy": "Delete", "volumeBindingMode": "WaitForFirstConsumer"},
                        {"metadata": md("gp3-encrypted"), "provisioner": "ebs.csi.aws.com",
                         "parameters": {"type": "gp3", "encrypted": "true", "kmsKeyId": "arn:aws-us-gov:kms:..."},
                         "reclaimPolicy": "Delete", "volumeBindingMode": "WaitForFirstConsumer", "allowVolumeExpansion": True}])
    if kind == "resourcequotas":
        return L(items=[{"metadata": md("compute", "payments")}])
    if kind == "limitranges":
        return L(items=[{"metadata": md("defaults", "payments")}])
    if kind == "clusterrolebindings":
        return L(items=[{"metadata": md("cluster-admin"), "roleRef": {"name": "cluster-admin"}, "subjects": [{"kind": "Group", "name": "system:masters"}]},
                        {"metadata": md("ops-team-admin"), "roleRef": {"name": "cluster-admin"},
                         "subjects": [{"kind": "Group", "name": "ops-team"}, {"kind": "ServiceAccount", "name": "ci-deployer", "namespace": "default"}]}])
    if kind == "customresourcedefinitions":
        return L(items=[{"spec": {"group": g}} for g in ["elbv2.k8s.aws"] * 3 + ["monitoring.coreos.com"] * 8 + ["vpcresources.k8s.aws"] * 2])
    if kind == "validatingwebhookconfigurations":
        return L(items=[{"metadata": md("aws-load-balancer-webhook"), "webhooks": [{"name": "vingress.elbv2.k8s.aws", "failurePolicy": "Fail", "timeoutSeconds": 10,
                         "clientConfig": {"service": {"namespace": "kube-system", "name": "aws-load-balancer-webhook-service"}}}]}])
    if kind == "mutatingwebhookconfigurations":
        return L(items=[{"metadata": md("pod-identity-webhook"), "webhooks": [{"name": "iam-for-pods.amazonaws.com", "failurePolicy": "Ignore", "timeoutSeconds": 10, "clientConfig": {"url": "https://127.0.0.1:23443"}}]}])
    if kind == "events":
        ev = []
        for p in PODS:
            r = None
            cs = (p["status"].get("containerStatuses") or [{}])[0]
            if (cs.get("state") or {}).get("waiting"): r, msg = "BackOff", "Back-off restarting failed container"
            if p["status"].get("phase") == "Pending": r, msg = "FailedScheduling", "0/10 nodes are available: 10 Insufficient memory."
            if r:
                ev.append({"metadata": {"namespace": p["metadata"]["namespace"]}, "involvedObject": {"kind": "Pod", "name": p["metadata"]["name"]},
                           "reason": r, "message": msg, "count": 120, "lastTimestamp": "2026-12-10T08:59:00Z"})
        ev.append({"metadata": {"namespace": "default"}, "involvedObject": {"kind": "Node", "name": NODES[-1]["metadata"]["name"]},
                   "reason": "NodeNotReady", "message": "Node is not ready", "count": 3, "lastTimestamp": "2026-12-10T07:00:00Z"})
        return L(items=ev)
    return L()

if args and args[0] == "version":
    print(json.dumps({"clientVersion": {"gitVersion": "v1.31.0"}, "serverVersion": {"gitVersion": "v1.31.4-eks-2d5f260"}})); sys.exit(0)
if args and args[0] == "top":
    what = args[1]
    if what == "nodes":
        for n in NODES:
            a = n["status"]["allocatable"]; c = int(a["cpu"][:-1]); mk = int(a["memory"][:-2])
            u = rnd.uniform(.15, .7)
            print(f'{n["metadata"]["name"]} {int(c*u)}m {int(u*100)}% {int(mk*u/1024)}Mi {int(u*100)}%')
    else:
        for p in PODS:
            if p["status"].get("phase") == "Running":
                print(f'{p["metadata"]["namespace"]} {p["metadata"]["name"]} {rnd.randrange(1, 400)}m {rnd.randrange(20, 900)}Mi')
    sys.exit(0)
if args and args[0] == "get":
    if args[1] == "--raw":
        print("[+]ping ok\n[+]etcd ok\nreadyz check passed"); sys.exit(0)
    kind = [a for a in args[1:] if not a.startswith("-")][0]
    print(json.dumps(get(kind))); sys.exit(0)
print("fake kubectl: unsupported " + " ".join(args), file=sys.stderr); sys.exit(1)
__EOF_009__
chmod +x "test/fake-bin/kubectl"

echo
echo "Done: $(pwd)"
find . -type f | sort
echo
echo 'Try it:  ./bin/run.sh --demo    then open out-demo/report/index.html'
cd - >/dev/null

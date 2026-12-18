#!/usr/bin/env python3
"""aws_nr_cost.py - what is AWS -> New Relic costing, by path (API polling vs Metric Streams).

One file, no dependencies beyond boto3 (already in your AWS pipeline). Three questions it answers:
  1. What did each path cost on the AWS bill?   (Cost Explorer, real post-discount numbers)
  2. How much data did each path put into New Relic, and what is that at your NR rate?
  3. Which services are still being polled AND streamed (you are paying twice)?

Usage:
  python aws_nr_cost.py --check                          # which of the needed permissions do I have?
  python aws_nr_cost.py --account-id 1234567 --days 30   # full report -> report.json + report.md
  python aws_nr_cost.py --account-id 1234567 --push      # also send one summary event to New Relic

Env: NEW_RELIC_API_KEY (user key) for NRQL/NerdGraph; NEW_RELIC_LICENSE_KEY only for --push.
AWS credentials come from the normal boto3 chain (your pipeline's role).
Cost Explorer bills $0.01 per API call; a full run makes about 6.
"""
import argparse
import datetime as dt
import gzip
import json
import os
import urllib.request

NERDGRAPH = {"us": "https://api.newrelic.com/graphql", "eu": "https://api.eu.newrelic.com/graphql"}
EVENTS = {"us": "https://insights-collector.newrelic.com/v1/accounts/{}/events",
          "eu": "https://insights-collector.eu01.nr-data.net/v1/accounts/{}/events"}
STREAM_COLLECTOR = "cloudwatch-metric-streams"          # documented tag on all streamed metrics


# ---------------------------------------------------------------- AWS side
def bucket(usage_type):
    """Map a Cost Explorer usage type to a path. Confirm names with --check; they vary a little by region."""
    u = usage_type.lower()
    if "metricstream" in u:
        return "streams"
    if "gmd-metrics" in u:           # GetMetricData: what New Relic polling uses (but so does anything else)
        return "polling"
    if "billedbytes" in u:           # Firehose ingestion
        return "firehose"
    return None


def aws_actuals(days, ce=None):
    if ce is None:
        import boto3
        ce = boto3.client("ce", region_name="us-east-1")
    end = dt.date.today()
    period = {"Start": (end - dt.timedelta(days=days)).isoformat(), "End": end.isoformat()}
    services = set()
    for term in ("CloudWatch", "Firehose"):
        r = ce.get_dimension_values(TimePeriod=period, Dimension="SERVICE", SearchString=term,
                                    Context="COST_AND_USAGE")
        services.update(v["Value"] for v in r["DimensionValues"])
    out = {b: {"cost_usd": 0.0, "qty": 0.0, "usage_types": set()} for b in ("streams", "polling", "firehose")}
    other_cw, token = 0.0, None
    while True:
        kw = dict(TimePeriod=period, Granularity="DAILY", Metrics=["UnblendedCost", "UsageQuantity"],
                  Filter={"Dimensions": {"Key": "SERVICE", "Values": sorted(services)}},
                  GroupBy=[{"Type": "DIMENSION", "Key": "USAGE_TYPE"}])
        if token:
            kw["NextPageToken"] = token
        resp = ce.get_cost_and_usage(**kw)
        for day in resp["ResultsByTime"]:
            for g in day["Groups"]:
                ut, m = g["Keys"][0], g["Metrics"]
                b = bucket(ut)
                if b is None:
                    other_cw += float(m["UnblendedCost"]["Amount"])
                    continue
                out[b]["cost_usd"] += float(m["UnblendedCost"]["Amount"])
                out[b]["qty"] += float(m["UsageQuantity"]["Amount"])
                out[b]["usage_types"].add(ut)
        token = resp.get("NextPageToken")
        if not token:
            break
    for b in out.values():
        b["effective_price_per_unit"] = b["cost_usd"] / b["qty"] if b["qty"] else None   # your REAL price
        b["usage_types"] = sorted(b["usage_types"])
    out["other_cloudwatch_cost_usd"] = other_cw
    return out


# ---------------------------------------------------------------- New Relic side
def nerdgraph(query, variables=None, region="us"):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(NERDGRAPH[region], data=body, method="POST", headers={
        "Content-Type": "application/json", "API-Key": os.environ["NEW_RELIC_API_KEY"]})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read())
    if data.get("errors"):
        raise RuntimeError(data["errors"])
    return data["data"]


def nrql(account_id, q, region="us"):
    d = nerdgraph("query($id:Int!,$q:Nrql!){actor{account(id:$id){nrql(query:$q,timeout:120){results}}}}",
                  {"id": int(account_id), "q": q}, region)
    return d["actor"]["account"]["nrql"]["results"]


def nr_usage(account_id, days, region="us", provider_attr="provider"):
    since = f"SINCE {days} days ago"
    # Streams: dimensional metrics, tagged by collector.name. Facet by metric name to see namespaces.
    s = nrql(account_id, f"FROM Metric SELECT bytecountestimate()/1e9 AS gb WHERE collector.name = "
                         f"'{STREAM_COLLECTOR}' FACET metricName LIMIT MAX {since}", region)
    stream_ns = {}
    for r in s:
        parts = (r.get("facet") or "").split(".")
        ns = parts[1].lower() if len(parts) > 2 and parts[0] == "aws" else "unknown"
        stream_ns[ns] = stream_ns.get(ns, 0.0) + float(r.get("gb") or 0)
    # Polling: *Sample events carrying a `provider` attribute. VALIDATE the attribute name in your account.
    types = [r["eventType"] for r in nrql(account_id, "SHOW EVENT TYPES SINCE 7 days ago", region)
             if str(r.get("eventType", "")).endswith("Sample")]
    poll_by_provider = {}
    for i in range(0, len(types), 40):
        chunk = ", ".join(types[i:i + 40])
        rows = nrql(account_id, f"FROM {chunk} SELECT bytecountestimate()/1e9 AS gb WHERE {provider_attr} "
                                f"IS NOT NULL FACET {provider_attr} LIMIT MAX {since}", region)
        for r in rows:
            k = r.get("facet") or "unknown"
            poll_by_provider[k] = poll_by_provider.get(k, 0.0) + float(r.get("gb") or 0)
    # Which polling integrations are still switched on (NerdGraph)
    d = nerdgraph("query($id:Int!){actor{account(id:$id){cloud{linkedAccounts{name provider{slug} "
                  "integrations{service{slug}}}}}}}", {"id": int(account_id)}, region)
    polled = sorted({i["service"]["slug"].lower()
                     for a in d["actor"]["account"]["cloud"]["linkedAccounts"] if a["provider"]["slug"] == "aws"
                     for i in a["integrations"]})
    return {"stream_gb": sum(stream_ns.values()), "stream_gb_by_namespace": stream_ns,
            "polling_gb": sum(poll_by_provider.values()), "polling_gb_by_provider": poll_by_provider,
            "polling_integrations_enabled": polled}


# ---------------------------------------------------------------- report
def build_report(days, aws, nr, nr_rate):
    nr_stream, nr_poll = nr["stream_gb"] * nr_rate, nr["polling_gb"] * nr_rate
    streams_total = aws["streams"]["cost_usd"] + aws["firehose"]["cost_usd"] + nr_stream
    polling_total = aws["polling"]["cost_usd"] + nr_poll
    overlap = sorted(set(nr["polling_integrations_enabled"]) & set(nr["stream_gb_by_namespace"]))
    return {
        "window_days": days, "nr_rate_per_gb": nr_rate,
        "streams": {"aws_metric_streams": aws["streams"]["cost_usd"], "aws_firehose": aws["firehose"]["cost_usd"],
                    "newrelic_ingest_gb": nr["stream_gb"], "newrelic_ingest_usd": nr_stream, "total_usd": streams_total},
        "polling": {"aws_getmetricdata": aws["polling"]["cost_usd"],
                    "newrelic_ingest_gb": nr["polling_gb"], "newrelic_ingest_usd": nr_poll, "total_usd": polling_total},
        "combined_usd": streams_total + polling_total,
        "likely_double_paid_services": overlap,
        "effective_prices": {k: aws[k]["effective_price_per_unit"] for k in ("streams", "polling", "firehose")},
        "usage_types_seen": {k: aws[k]["usage_types"] for k in ("streams", "polling", "firehose")},
        "other_cloudwatch_cost_usd": aws["other_cloudwatch_cost_usd"],
    }


def markdown(r):
    s, p = r["streams"], r["polling"]
    return "\n".join([
        f"## AWS to New Relic cost, last {r['window_days']} days (NR rate ${r['nr_rate_per_gb']}/GB)",
        "", "| Line | Metric Streams | API polling |", "|---|---:|---:|",
        f"| AWS CloudWatch | ${s['aws_metric_streams']:,.2f} | ${p['aws_getmetricdata']:,.2f} |",
        f"| AWS Firehose | ${s['aws_firehose']:,.2f} | n/a |",
        f"| New Relic ingest (GB) | {s['newrelic_ingest_gb']:,.1f} | {p['newrelic_ingest_gb']:,.1f} |",
        f"| New Relic ingest ($) | ${s['newrelic_ingest_usd']:,.2f} | ${p['newrelic_ingest_usd']:,.2f} |",
        f"| **Total** | **${s['total_usd']:,.2f}** | **${p['total_usd']:,.2f}** |", "",
        f"Combined: ${r['combined_usd']:,.2f}. Services both streamed and polled (verify, then turn polling off): "
        f"{', '.join(r['likely_double_paid_services']) or 'none detected'}.",
        "", "Notes: polling AWS cost is all GetMetricData, which includes any other tool calling it. "
        "Firehose cost is the whole Firehose service unless the delivery stream is tagged and filtered.",
    ])


def project(series, stream_period_s=60, poll_period_s=300, stream_per_1k=0.003, gmd_per_1k=0.01):
    """What-if for AWS-side cost only (use your effective prices from the report, not list)."""
    month = 30 * 86400
    return {"stream_usd": series * month / stream_period_s / 1000 * stream_per_1k,
            "polling_usd": series * month / poll_period_s / 1000 * gmd_per_1k}


def push(account_id, report, region="us"):
    ev = {"eventType": "AwsToNrCostReport", "windowDays": report["window_days"],
          "streamsTotalUsd": report["streams"]["total_usd"], "pollingTotalUsd": report["polling"]["total_usd"],
          "combinedUsd": report["combined_usd"], "doublePaidServices": ",".join(report["likely_double_paid_services"])}
    req = urllib.request.Request(EVENTS[region].format(account_id), data=gzip.compress(json.dumps([ev]).encode()),
                                 method="POST", headers={"Content-Type": "application/json",
                                                         "Content-Encoding": "gzip",
                                                         "Api-Key": os.environ["NEW_RELIC_LICENSE_KEY"]})
    urllib.request.urlopen(req, timeout=60).read()


# ---------------------------------------------------------------- permission check
def check(account_id=None, region="us"):
    results = {}
    def attempt(name, fn):
        try:
            fn()
            results[name] = "OK"
        except Exception as exc:  # report, never crash: this is the "what can I access" tool
            results[name] = f"DENIED/FAILED: {str(exc)[:160]}"
    import boto3
    attempt("aws identity", lambda: results.update({"aws identity detail": boto3.client("sts").get_caller_identity()["Arn"]}))
    today = dt.date.today()
    attempt("ce:GetCostAndUsage (Cost Explorer)", lambda: boto3.client("ce", region_name="us-east-1").get_cost_and_usage(
        TimePeriod={"Start": (today - dt.timedelta(days=2)).isoformat(), "End": (today - dt.timedelta(days=1)).isoformat()},
        Granularity="DAILY", Metrics=["UnblendedCost"]))
    attempt("pricing:DescribeServices (Price List, optional)", lambda: boto3.client(
        "pricing", region_name="us-east-1").describe_services(ServiceCode="AmazonCloudWatch", MaxResults=1))
    if os.environ.get("NEW_RELIC_API_KEY") and account_id:
        attempt("New Relic NRQL", lambda: nrql(account_id, "SELECT count(*) FROM Metric SINCE 1 hour ago", region))
    else:
        results["New Relic NRQL"] = "SKIPPED (set NEW_RELIC_API_KEY and --account-id)"
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account-id")
    ap.add_argument("--region", default="us", choices=["us", "eu"])
    ap.add_argument("--days", type=int, default=30, help="keep <=30: New Relic metric retention is short")
    ap.add_argument("--nr-rate", type=float, default=0.40, help="your NR $/GB (0.40 original, 0.60 Data Plus, or contract)")
    ap.add_argument("--provider-attr", default="provider")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--out", default="report")
    a = ap.parse_args()
    if a.check:
        print(json.dumps(check(a.account_id, a.region), indent=2))
        raise SystemExit
    if not a.account_id:
        ap.error("--account-id is required")
    rep = build_report(a.days, aws_actuals(a.days), nr_usage(a.account_id, a.days, a.region, a.provider_attr), a.nr_rate)
    json.dump(rep, open(a.out + ".json", "w"), indent=2)
    open(a.out + ".md", "w").write(markdown(rep))
    print(markdown(rep))
    if a.push:
        push(a.account_id, rep, a.region)

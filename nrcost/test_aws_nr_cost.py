"""Offline tests with a fake Cost Explorer client. Run: python3 -m unittest test_aws_nr_cost -v"""
import unittest
import aws_nr_cost as m


class FakeCE:
    def get_dimension_values(self, **kw):
        return {"DimensionValues": [{"Value": "AmazonCloudWatch"}]}

    def get_cost_and_usage(self, **kw):
        def g(ut, cost, qty):
            return {"Keys": [ut], "Metrics": {"UnblendedCost": {"Amount": str(cost)}, "UsageQuantity": {"Amount": str(qty)}}}
        return {"ResultsByTime": [
            {"Groups": [g("USE1-MetricStreamUsage", 30.0, 10_000_000), g("USE1-CW:GMD-Metrics", 20.0, 2_000_000),
                        g("USE1-BilledBytes", 3.0, 100), g("USE1-CW:MetricMonitorUsage", 5.0, 50)]},
            {"Groups": [g("USE1-MetricStreamUsage", 30.0, 10_000_000), g("USE1-CW:GMD-Metrics", 20.0, 2_000_000)]},
        ]}


class Tests(unittest.TestCase):
    def test_buckets(self):
        self.assertEqual(m.bucket("USE1-MetricStreamUsage"), "streams")
        self.assertEqual(m.bucket("EUW1-CW:GMD-Metrics"), "polling")
        self.assertEqual(m.bucket("USE1-BilledBytes"), "firehose")
        self.assertIsNone(m.bucket("USE1-CW:MetricMonitorUsage"))

    def test_actuals_sum_and_effective_price(self):
        a = m.aws_actuals(30, ce=FakeCE())
        self.assertAlmostEqual(a["streams"]["cost_usd"], 60.0)
        self.assertAlmostEqual(a["polling"]["cost_usd"], 40.0)
        self.assertAlmostEqual(a["streams"]["effective_price_per_unit"], 60.0 / 20_000_000)
        self.assertAlmostEqual(a["other_cloudwatch_cost_usd"], 5.0)

    def test_report_totals_and_overlap(self):
        aws = m.aws_actuals(30, ce=FakeCE())
        nr = {"stream_gb": 100.0, "stream_gb_by_namespace": {"ec2": 60.0, "rds": 40.0}, "polling_gb": 50.0,
              "polling_gb_by_provider": {}, "polling_integrations_enabled": ["ec2", "sqs"]}
        r = m.build_report(30, aws, nr, 0.40)
        self.assertAlmostEqual(r["streams"]["total_usd"], 60 + 3 + 40)
        self.assertAlmostEqual(r["polling"]["total_usd"], 40 + 20)
        self.assertEqual(r["likely_double_paid_services"], ["ec2"])
        self.assertIn("Total", m.markdown(r))

    def test_project(self):
        p = m.project(10_000)  # 10k series
        self.assertAlmostEqual(p["stream_usd"], 10_000 * 43_200 / 1000 * 0.003)
        self.assertAlmostEqual(p["polling_usd"], 10_000 * 8_640 / 1000 * 0.01)


if __name__ == "__main__":
    unittest.main()

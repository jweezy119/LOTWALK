import tempfile
import unittest
from pathlib import Path

from lotwalk.store import Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _job(self):
        return {
            "id": "job-1",
            "status": "done",
            "dry_run": False,
            "timeout": 30,
            "webhook": "",
            "urls": ["https://dealer.example"],
            "log": ["started", "done"],
            "error": "",
            "created_at": 1000.0,
            "started_at": 1001.0,
            "finished_at": 1005.0,
        }

    def test_job_roundtrip(self):
        self.store.upsert_job(self._job())
        stored = self.store.get_job("job-1")
        self.assertIsNotNone(stored)
        self.assertEqual(stored["urls"], ["https://dealer.example"])
        self.assertEqual(stored["log"], ["started", "done"])
        self.assertEqual(stored["results"], [])

    def test_results_and_stats(self):
        self.store.upsert_job(self._job())
        self.store.add_results(
            "job-1",
            [
                {"homepage": "https://a.example", "status": "SUCCESS"},
                {"homepage": "https://b.example", "status": "NO_VEHICLE"},
            ],
        )
        stored = self.store.get_job("job-1")
        self.assertEqual(len(stored["results"]), 2)
        self.assertEqual(stored["results"][0]["status"], "SUCCESS")

        stats = self.store.stats()
        self.assertEqual(stats["results"], 2)
        self.assertEqual(stats["confirmed"], 1)
        self.assertAlmostEqual(stats["confirmed_rate"], 0.5)

        summary = self.store.list_jobs()[0]
        self.assertEqual(summary["result_count"], 2)
        self.assertEqual(summary["success_count"], 1)

    def test_upsert_updates_status(self):
        self.store.upsert_job(self._job())
        job = self._job()
        job["status"] = "error"
        job["error"] = "boom"
        self.store.upsert_job(job)
        stored = self.store.get_job("job-1")
        self.assertEqual(stored["status"], "error")
        self.assertEqual(stored["error"], "boom")

    def test_metrics_aggregates(self):
        self.store.upsert_job(self._job())
        self.store.add_results(
            "job-1",
            [
                {
                    "homepage": "https://a.example/",
                    "status": "SUCCESS",
                    "duration_s": 10.0,
                    "stages": [
                        {"name": "homepage", "ok": True},
                        {"name": "inventory", "ok": True},
                        {"name": "vehicle", "ok": True},
                        {"name": "inquiry", "ok": True},
                    ],
                },
                {
                    "homepage": "https://a.example/",
                    "status": "NO_VEHICLE",
                    "duration_s": 20.0,
                    "stages": [
                        {"name": "homepage", "ok": True},
                        {"name": "inventory", "ok": True},
                        {"name": "vehicle", "ok": False},
                    ],
                },
                {
                    "homepage": "https://b.example/",
                    "status": "CAPTCHA_BLOCKED",
                    "duration_s": 30.0,
                    "stages": [{"name": "homepage", "ok": True}],
                },
            ],
        )

        metrics = self.store.metrics()
        self.assertEqual(metrics["totals"]["runs"], 3)
        self.assertEqual(metrics["totals"]["confirmed"], 1)
        self.assertEqual(metrics["totals"]["sites"], 2)
        self.assertEqual(metrics["funnel"][0]["count"], 3)
        self.assertEqual(metrics["funnel"][2]["count"], 1)
        self.assertEqual(
            {failure["status"] for failure in metrics["failures"]},
            {"NO_VEHICLE", "CAPTCHA_BLOCKED"},
        )
        sites = {site["host"]: site for site in metrics["sites"]}
        self.assertEqual(sites["a.example"]["runs"], 2)
        self.assertEqual(sites["a.example"]["confirmed"], 1)
        self.assertEqual(sites["a.example"]["rate"], 50.0)
        self.assertTrue(metrics["insights"])


if __name__ == "__main__":
    unittest.main()

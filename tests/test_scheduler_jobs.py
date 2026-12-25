import unittest
from unittest.mock import patch

from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask

from app.services import embedder, scheduler_jobs


class Register(unittest.TestCase):
    def test_all_jobs_register_and_get_a_time(self):
        # Same order as create_app: register first, start afterwards.
        scheduler = BackgroundScheduler()
        with patch.object(embedder, "preload_model"):
            scheduler_jobs.register_jobs(scheduler, Flask(__name__))
        scheduler.start(paused=True)
        self.addCleanup(scheduler.shutdown, wait=False)
        jobs = {job.id: job for job in scheduler.get_jobs()}
        self.assertIn("privacy_cleanup", jobs)
        self.assertIn("removal_requests", jobs)
        self.assertEqual((jobs["privacy_cleanup"].next_run_time.hour, jobs["privacy_cleanup"].next_run_time.minute), (1, 10))
        purge = jobs["purge_old_records"].next_run_time
        self.assertEqual((purge.hour, purge.minute), (6, 30))
        self.assertEqual([i for i, job in jobs.items() if not job.next_run_time], [])  # none paused by accident


if __name__ == "__main__":
    unittest.main()

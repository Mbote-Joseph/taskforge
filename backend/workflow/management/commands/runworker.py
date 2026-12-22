import logging
from concurrent.futures import ThreadPoolExecutor
from time import sleep

from django.core.management.base import BaseCommand
from django.db import OperationalError, close_old_connections

from workflow.models import Revision
from workflow.pipeline import claim, run_stage

logger = logging.getLogger(__name__)


def run(revision):
    close_old_connections()
    try:
        run_stage(revision)
    except Exception:
        logger.exception("Worker could not finish revision %s", revision.pk)
        Revision.objects.filter(pk=revision.pk, token=revision.token).update(
            status="failed", error="Unexpected worker error. Check the server log and retry.",
            token=None, lease_until=None, retryable=True,
        )
    finally:
        close_old_connections()


class Command(BaseCommand):
    help = "Process queued Taskforge stages with bounded task concurrency."

    def add_arguments(self, parser):
        parser.add_argument("--concurrency", type=int, default=3)

    def handle(self, *args, **options):
        workers = min(16, max(1, options["concurrency"]))
        self.stdout.write(f"Taskforge worker listening ({workers} concurrent stages)")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = set()
            try:
                while True:
                    jobs = {job for job in jobs if not job.done()}
                    if len(jobs) < workers:
                        try:
                            revision = claim()
                        except OperationalError:
                            close_old_connections()
                            sleep(0.5)
                            continue
                        if revision is not None:
                            jobs.add(pool.submit(run, revision))
                            continue
                    sleep(0.25)
            except KeyboardInterrupt:
                self.stdout.write("Waiting for active stages to finish…")

"""Progress delivery must not change verification or accounting outcomes."""
import asyncio
import threading
import unittest

from utils.verification_progress import report, run_with_progress


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_arrives_while_worker_is_still_running(self):
        visible = threading.Event()
        seen = []

        def work():
            report("waiting")
            if not visible.wait(2):
                raise AssertionError("progress not delivered until after completion")
            report("received")
            return "pending"

        async def edit(stage):
            seen.append(stage)
            visible.set()

        self.assertEqual(await run_with_progress(work, edit), "pending")
        self.assertEqual(seen, ["waiting", "received"])

    async def test_edit_failure_does_not_replace_worker_outcome(self):
        async def edit(stage):
            raise RuntimeError("message deleted")

        def work():
            report("submitting")
            raise ValueError("submission failed")

        with self.assertRaisesRegex(ValueError, "submission failed"):
            await run_with_progress(work, edit)

    async def test_parallel_workers_do_not_share_sinks(self):
        barrier = threading.Barrier(2, timeout=2)

        async def run(name):
            seen = []

            def work():
                barrier.wait()
                report(name)

            async def edit(stage):
                seen.append(stage)

            await run_with_progress(work, edit)
            return seen

        self.assertEqual(await asyncio.gather(run("a"), run("b")), [["a"], ["b"]])

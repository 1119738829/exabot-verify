import asyncio
import threading
import unittest

from utils.playwright_sync import run_blocking


class RunBlockingTests(unittest.TestCase):
    def test_runs_in_place_without_a_loop(self):
        result = run_blocking(threading.current_thread)
        self.assertIs(result, threading.current_thread())

    def test_moves_to_a_worker_thread_inside_a_loop(self):
        async def main():
            return run_blocking(threading.current_thread)

        result = asyncio.run(main())
        self.assertIsNot(result, threading.current_thread())
        self.assertNotIn("_run", result.name)


if __name__ == "__main__":
    unittest.main()

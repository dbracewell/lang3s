import asyncio
import atexit
import threading
from collections.abc import Coroutine
from concurrent.futures import Future
from typing import Any


class BackgroundAsyncRunner:
    """Run coroutines on a dedicated background event loop."""
    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._start_background_loop, daemon=True)
        self._thread.start()
        # Ensure the loop shuts down gracefully when the program exits
        atexit.register(self.shutdown)

    def _start_background_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

        # Clean up pending tasks when run_forever() stops
        pending = asyncio.all_tasks(self._loop)
        for task in pending:
            task.cancel()

        # Run the loop briefly to allow cancellations to process
        self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self._loop.close()

    def submit[_ReturnType](self, coro: Coroutine[Any, Any, _ReturnType]) -> Future:
        """Thread-safe way to schedule a coroutine."""
        if not self._loop.is_running():
            raise RuntimeError("Background event loop is not running.")
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def run(self, coro, force_sync=False):
        """Return the coroutine in async contexts, or wait for its result on the background loop."""
        try:
            asyncio.get_running_loop()
            is_async = True
        except RuntimeError:
            is_async = False

        if is_async and not force_sync:
            return coro

        future = self.submit(coro)
        return future.result()

    def shutdown(self):
        """Stops the loop and joins the thread cleanly."""
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5.0)


runner = BackgroundAsyncRunner()


def run_sync[_ReturnType](
    coro: Coroutine[Any, Any, _ReturnType],
) -> _ReturnType:
    """Run a coroutine on the background loop and block for its result."""
    return runner.run(coro, force_sync=True)  # type: ignore

import asyncio
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from utils import handler


MESSAGE = json.dumps({
    "command": "/semantics",
    "data": {
        "image": "Images/sample.png",
        "semantics": [{"name": "sky", "color": "#0000FF", "enabled": True}],
        "view": "source",
    },
})


class SemanticsHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_computation_and_image_io_leave_event_loop_responsive(self):
        loop = asyncio.get_running_loop()
        loop_thread = threading.get_ident()
        started = asyncio.Event()
        release = threading.Event()
        work_threads = []
        output = Mock()

        def image_load(**kwargs):
            work_threads.append(threading.get_ident())
            return Mock()

        def compute(*args):
            work_threads.append(threading.get_ident())
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("Event loop did not release the segmentation worker")
            return output

        def image_write(*args):
            work_threads.append(threading.get_ident())

        async def send_files(*args):
            self.assertEqual(threading.get_ident(), loop_thread)
            output.write.assert_called_once_with("files/semantics/Images/sample")

        output.write.side_effect = image_write
        client = SimpleNamespace(window=Mock(), sendFiles=AsyncMock(side_effect=send_files))
        with (
            patch.object(handler, "Image", side_effect=image_load),
            patch.object(handler, "segment", side_effect=compute),
            patch.object(handler.os, "makedirs"),
        ):
            task = asyncio.create_task(handler.handlerSemantics(client, MESSAGE, "client"))
            try:
                await asyncio.wait_for(started.wait(), 2)
                # This callback must execute while the worker is still waiting.
                heartbeat = loop.create_future()
                loop.call_soon(heartbeat.set_result, True)
                self.assertTrue(await asyncio.wait_for(heartbeat, 1))
                self.assertFalse(task.done())
                client.sendFiles.assert_not_awaited()
            finally:
                release.set()
                await asyncio.wait_for(task, 5)

        self.assertEqual(len(work_threads), 3)
        self.assertTrue(all(thread_id != loop_thread for thread_id in work_threads))
        client.sendFiles.assert_awaited_once()
        data, kind, client_id = client.sendFiles.call_args.args
        self.assertEqual((kind, client_id), ("Image", "client"))
        self.assertEqual(data["abstractPath"], "Images/sample.png")
        self.assertEqual(data["rid"], "source")
        self.assertEqual(data["mode"], "semantics")

    async def test_requests_are_serialized(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        calls = []

        def compute(client, data):
            calls.append(client)
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("Worker was not released")

        clients = [SimpleNamespace(window=Mock(), sendFiles=AsyncMock()) for _ in range(2)]
        with patch.object(handler, "_segment_and_save", side_effect=compute):
            tasks = [asyncio.create_task(handler.handlerSemantics(client, MESSAGE, str(i)))
                     for i, client in enumerate(clients)]
            try:
                await asyncio.wait_for(started.wait(), 2)
                await asyncio.sleep(0.05)
                self.assertEqual(len(calls), 1)
            finally:
                release.set()
                await asyncio.wait_for(asyncio.gather(*tasks), 5)
        self.assertEqual(calls, clients)

    async def test_worker_error_does_not_send_an_output(self):
        client = SimpleNamespace(window=Mock(), sendFiles=AsyncMock())
        with patch.object(handler, "_segment_and_save", side_effect=RuntimeError("SAM3 failed")):
            with self.assertRaisesRegex(RuntimeError, "SAM3 failed"):
                await handler.handlerSemantics(client, MESSAGE, "client")
        client.sendFiles.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

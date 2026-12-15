import os
import threading
import unittest

from PyQt6.QtWidgets import QApplication
from utils.interface import MainWindow


class QtLoggingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_worker_logs_are_rendered_on_gui_thread(self):
        window = MainWindow(signal_server="http://localhost", password="test")
        self.addCleanup(window.close)
        gui_thread = threading.get_ident()
        render_threads = []
        append = window.append_text_to_terminal

        def record_append(*args):
            render_threads.append(threading.get_ident())
            append(*args)

        window.append_text_to_terminal = record_append
        thread = threading.Thread(target=window.print_to_terminal, args=("SAM3 worker log", "info"))
        thread.start()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("SAM3 worker log", window.terminal.toPlainText())
        self.app.processEvents()
        self.assertIn("SAM3 worker log", window.terminal.toPlainText())
        self.assertEqual(render_threads, [gui_thread])

        window.print_to_terminal("GUI log", "send")
        self.assertIn("GUI log", window.terminal.toPlainText())
        self.assertEqual(render_threads, [gui_thread, gui_thread])


if __name__ == "__main__":
    unittest.main()

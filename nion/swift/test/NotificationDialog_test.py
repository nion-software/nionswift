# standard libraries
import logging
import threading
import typing
import unittest

# local libraries
from nion.swift import NotificationDialog
from nion.swift.model import Notification
from nion.swift.test import TestContext


class TestNotificationDialogClass(unittest.TestCase):

    def setUp(self) -> None:
        TestContext.begin_leaks()
        self._test_setup = TestContext.TestSetup()

    def tearDown(self) -> None:
        self._test_setup = typing.cast(typing.Any, None)
        TestContext.end_leaks(self)

    def test_dismissal_on_thread_handled_on_main_thread(self) -> None:
        with TestContext.create_memory_context() as test_context:
            app = test_context.create_application()
            app.initialize(load_plug_ins=False)
            notification = Notification.Notification("test.notification", "Task", "Title", "Text")
            try:
                Notification.notify(notification)
                app.periodic()
                notification_dialog = NotificationDialog.notification_dialog
                assert notification_dialog
                removal_threads: list[threading.Thread] = list()
                removal_listener = notification_dialog.notifications.item_removed_event.listen(lambda key, value, index: removal_threads.append(threading.current_thread()))
                thread = threading.Thread(target=notification.dismiss)
                thread.start()
                thread.join()
                app.periodic()
                self.assertEqual([threading.main_thread()], removal_threads, "the notifications list changes on a worker thread")
            finally:
                notification.dismiss()


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.DEBUG)
    unittest.main()

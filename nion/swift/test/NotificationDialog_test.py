# standard libraries
import logging
import threading
import typing
import unittest

# local libraries
from nion.swift import NotificationDialog
from nion.swift.model import Notification
from nion.swift.test import TestContext
from nion.ui import Dialog
from nion.ui import TestUI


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

    def test_closing_dialog_keeps_notifications(self) -> None:
        with TestContext.create_memory_context() as test_context:
            app = test_context.create_application()
            app.initialize(load_plug_ins=False)
            notification = Notification.Notification("test.notification", "Task", "Title", "Text")
            try:
                Notification.notify(notification)
                app.periodic()
                notification_dialog = NotificationDialog.notification_dialog
                assert notification_dialog
                notification_dialog.close_window()
                NotificationDialog.open_notification_dialog()
                reopened_dialog = NotificationDialog.notification_dialog
                assert reopened_dialog
                self.assertIn(notification, reopened_dialog.notifications.items, "closing the notifications dialog loses its notifications")
                self.assertEqual(1, reopened_dialog.stack_index.value, "the reopened notifications dialog says there are no notifications")
            finally:
                notification.dismiss()

    def test_notification_dismissed_before_shown_does_not_appear(self) -> None:
        with TestContext.create_memory_context() as test_context:
            app = test_context.create_application()
            app.initialize(load_plug_ins=False)
            notification = Notification.Notification("test.notification", "Task", "Title", "Text")
            try:
                Notification.notify(notification)
                notification.dismiss()
                app.periodic()
                self.assertNotIn(notification, NotificationDialog._notifications.items, "a dismissed notification stays in the notifications dialog")
            finally:
                # remove the notification from the list if the dismissal was missed, so that later tests don't see it.
                NotificationDialog.notification_dismissed(notification)

    def test_notification_raises_open_dialog_without_taking_focus(self) -> None:
        with TestContext.create_memory_context() as test_context:
            app = test_context.create_application()
            app.initialize(load_plug_ins=False)
            first_notification = Notification.Notification("test.notification", "Task", "First", "Text")
            second_notification = Notification.Notification("test.notification", "Task", "Second", "Text")
            other_dialog = Dialog.ToolDialog(app.ui, "Other", app=app)
            try:
                Notification.notify(first_notification)
                app.periodic()
                notification_dialog = NotificationDialog.notification_dialog
                assert notification_dialog
                # the user works in another floating window, such as the console, which opens in front of the notifications.
                other_dialog.show()
                Notification.notify(second_notification)
                app.periodic()
                window_order = typing.cast(TestUI.UserInterface, app.ui).window_order
                self.assertIs(notification_dialog.window._document_window, window_order.front_window, "a new notification leaves the open notifications dialog behind another window")
                self.assertTrue(other_dialog.is_active_window, "a new notification takes keyboard focus from the window where the user is working")
            finally:
                other_dialog.request_close()
                first_notification.dismiss()
                second_notification.dismiss()


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.DEBUG)
    unittest.main()

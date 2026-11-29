# standard libraries
import logging
import unittest

# local libraries
from nion.swift.model import Notification


class TestNotificationClass(unittest.TestCase):

    def test_dismissed_notification_is_removed_from_its_source(self) -> None:
        # a notification source which keeps dismissed notifications grows for as long as the session runs.
        notification_source = Notification.NotificationSource()
        notification = Notification.Notification("test.notification", "Task", "Title", "Text")
        notification_source.notify(notification)
        notification.dismiss()
        self.assertEqual([], notification_source.notifications)


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.DEBUG)
    unittest.main()

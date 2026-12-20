"""Notification dialog.

Watches notification sources for new notifications.

The notification dialog is a global resource, shared between windows. A notification stays in it until it is dismissed;
closing the dialog only hides the notifications, and opening it again shows them.

Notifications are constructed and posted via the Notification module.

Example:

from nion.swift.model import Notification
notification = Notification.Notification("notification", "\N{Earth Globe Americas} World Monitor", "Global Warming Happening Now", "Global warming is the unusually rapid increase in Earth's average surface temperature over the past century primarily due to the greenhouse gases released as people burn fossil fuels.")
Notification.notify(notification)

Notifications can be dismissed by the user or programmatically by calling `notification.dismiss()`.
"""

from __future__ import annotations

# standard libraries
import functools
import gettext
import threading
import typing

# third party libraries
# None

# local libraries
from nion.swift.model import Notification
from nion.ui import CanvasItem
from nion.ui import Declarative
from nion.utils import Geometry
from nion.utils import Model
from nion.utils import ListModel
from nion.utils import Process
from nion.utils import Registry

if typing.TYPE_CHECKING:
    from nion.ui import Application
    from nion.ui import UserInterface
    from nion.ui import Window
    from nion.utils import Event

_ = gettext.gettext


class CharButtonConstructor:
    def construct(self, d_type: str, ui: UserInterface.UserInterface, window: typing.Optional[Window.Window],
                  d: Declarative.UIDescription, handler: Declarative.HandlerLike,
                  finishes: typing.List[typing.Callable[[], None]]) -> typing.Optional[UserInterface.Widget]:
        if d_type == "notification_char_button":
            text = d["text"]
            canvas_item = CanvasItem.TextButtonCanvasItem(text)
            canvas_item.text_font = d.get("font", "normal 13px serif")
            if text_color := d.get("color"):
                canvas_item.text_color = text_color
            canvas_item.padding = Geometry.IntSize(canvas_item.padding.height, 0)
            canvas_item.size_to_content(ui.get_font_metrics)
            size = canvas_item.intrinsic_size or Geometry.IntSize()
            widget = ui.create_canvas_widget(properties={"height": size.height, "width": size.width})
            widget.canvas_item.add_canvas_item(canvas_item)
            if handler:
                Declarative.connect_name(widget, d, handler)
                Declarative.connect_attributes(widget, d, handler, finishes)
                Declarative.connect_event(widget, canvas_item, d, handler, "on_clicked", [])
            return widget
        return None


Registry.register_component(CharButtonConstructor(), {"declarative_constructor"})


class NotificationHandler(Declarative.Handler):
    """Declarative component handler for a section in a multiple acquire method component."""

    def __init__(self, notification: Notification.Notification) -> None:
        super().__init__()
        self.notification = notification
        u = Declarative.DeclarativeUI()
        self.ui_view = u.create_row(
            u.create_column(
                u.create_row(
                    u.create_label(text="@binding(notification.task_name)", color="#3366CC"),
                    u.create_stretch(),
                    {"type": "notification_char_button", "text": " \N{MULTIPLICATION X} ", "on_clicked": "handle_dismiss"},
                    spacing=8
                ),
                u.create_row(
                    u.create_label(text="@binding(notification.title)", font="bold"),
                    u.create_stretch(),
                    spacing=8
                ),
                u.create_row(
                    u.create_label(text="@binding(notification.text)", word_wrap=True, width=440),
                    u.create_stretch(),
                    spacing=8
                ),
                u.create_divider(orientation="horizontal"),
                spacing=4,
                margin_top=1,
            ),
        )

    def handle_dismiss(self, widget: Declarative.UIWidget) -> None:
        self.notification.dismiss()



class NotificationComponentFactory(typing.Protocol):
    def make_component(self, app: Application.BaseApplication, notification: Notification.Notification) -> typing.Optional[Declarative.HandlerLike]: ...


class NotificationDialog(Declarative.WindowHandler):

    def __init__(self, app: Application.BaseApplication) -> None:
        super().__init__()

        self.app = app

        notifications = _notifications
        stack_index = Model.PropertyModel[int](1 if len(notifications.items) > 0 else 0)

        self.notifications = notifications
        self.stack_index = stack_index

        def notification_changed(key: str, value: Notification.Notification, index: int) -> None:
            stack_index.value = 1 if len(notifications.items) > 0 else 0
            if len(notifications.items) == 0:
                self.window.request_close()

        # the list outlives the dialog, so the dialog releases these listeners when it closes.
        self.__notification_inserted_listener: Event.EventListener | None = self.notifications.item_inserted_event.listen(notification_changed)
        self.__notification_removed_listener: Event.EventListener | None = self.notifications.item_removed_event.listen(notification_changed)

        u = Declarative.DeclarativeUI()
        # the Dismiss All row sits above the scroll area so that a long list doesn't scroll it out of sight.
        main_column = u.create_column(
            u.create_stack(
                u.create_column(
                    u.create_label(text=_("No notifications.")),
                    u.create_stretch(),
                    margin=8,
                ),
                u.create_column(
                    u.create_row(u.create_stretch(), {"type": "notification_char_button", "text": _("Dismiss All"), "font": "normal 12px", "color": "#3366CC", "on_clicked": "handle_dismiss_all"}, margin_horizontal=8, margin_top=4, margin_bottom=2),
                    u.create_divider(orientation="horizontal", border_color="#E8E8E8"),
                    u.create_scroll_area(
                        u.create_column(
                            u.create_column(items="notifications.items", item_component_id="notification"),
                            u.create_stretch(),
                            margin_horizontal=8,
                            margin_bottom=8,
                        ),
                        horizontal_scroll_bar_policy="off",
                        vertical_scroll_bar_policy="on",
                    ),
                ),
                current_index="@binding(stack_index.value)"
            ),
            width=480,
            min_height=260,
        )

        window = u.create_window(main_column, title=_("Notifications"), window_style="tool")
        self.run(window, app=app, persistent_id="notification_dialog")

        # record the open dialog for the module functions which use it.
        global notification_dialog
        notification_dialog = self

    def close(self) -> None:
        global notification_dialog
        notification_dialog = None
        self.__notification_inserted_listener = None
        self.__notification_removed_listener = None
        super().close()

    def handle_dismiss_all(self, widget: Declarative.UIWidget) -> None:
        for notification in list(self.notifications.items):
            notification.dismiss()

    def create_handler(self, component_id: str, container: typing.Any = None, item: typing.Any = None, **kwargs: typing.Any) -> typing.Optional[Declarative.HandlerLike]:
        # this is called to construct contained declarative component handlers within this handler.
        if component_id == "notification":
            assert container is not None
            assert item is not None
            notification = typing.cast(Notification.Notification, item)
            for component in Registry.get_components_by_type("notification-component-factory"):
                notification_handler = typing.cast(NotificationComponentFactory, component)
                notification_component = notification_handler.make_component(self.app, notification)
                if notification_component:
                    return notification_component
            return NotificationHandler(notification)
        return None


# the dialog, the list of notifications and their dismiss listeners are confined to the main thread; a notification may be posted or dismissed on any thread.
notification_dialog: typing.Optional[NotificationDialog] = None

_notification_sources: typing.List[Notification.NotificationSourceLike] = list()
_notification_source_listeners: typing.List[Event.EventListener] = list()

# the notifications which are not yet dismissed, whether or not the dialog is open, and the listener for each dismissal.
_notifications = ListModel.ListModel[Notification.Notification]()
_notification_dismiss_listeners: dict[Notification.Notification, Event.EventListener] = dict()


def queue_notification_dismissed(notification: Notification.Notification) -> None:
    # handle a dismissal from another thread on the main thread.
    if threading.current_thread() != threading.main_thread() and _app and _app.event_loop:
        _app.event_loop.call_soon_threadsafe(notification_dismissed, notification)
    else:
        notification_dismissed(notification)


def notification_dismissed(notification: Notification.Notification) -> None:
    _notification_dismiss_listeners.pop(notification, None)
    if notification in _notifications.items:
        _notifications.remove_item(list(_notifications.items).index(notification))


def append_notification(notification: Notification.Notification) -> None:
    def append_notification_on_main_thread(notification: Notification.Notification) -> None:
        with Process.audit("append_notification"):
            # skip a notification which was dismissed before this call ran, since nothing would remove it from the list later.
            if not any(notification in notification_source.notifications for notification_source in _notification_sources):
                return
            if notification_dialog:
                # raise the open dialog, but leave keyboard focus in the window where the user is working.
                notification_dialog.window.raise_window()
            else:
                open_notification_dialog()
            _notification_dismiss_listeners[notification] = notification.dismiss_event.listen(functools.partial(queue_notification_dismissed, notification))
            _notifications.append_item(notification)

    if _app and _app.event_loop:
        _app.event_loop.call_soon_threadsafe(append_notification_on_main_thread, notification)


def component_registered(component: Registry._ComponentType, component_types: typing.Set[str]) -> None:
    if "notification-source" in component_types:
        notification_source = typing.cast(Notification.NotificationSourceLike, component)
        _notification_source_listeners.append(notification_source.notify_event.listen(append_notification))
        _notification_sources.append(notification_source)
        for notification in notification_source.notifications:
            append_notification(notification)


def component_unregistered(component: Registry._ComponentType, component_types: typing.Set[str]) -> None:
    if "notification-source" in component_types:
        notification_source = typing.cast(Notification.NotificationSourceLike, component)
        index = _notification_sources.index(notification_source)
        _notification_sources.pop(index)
        _notification_source_listeners.pop(index).close()


_component_registered_listener = Registry.listen_component_registered_event(component_registered)
_component_unregistered_listener = Registry.listen_component_unregistered_event(component_unregistered)

Registry.fire_existing_component_registered_events("notification-source")

_app: Application.BaseApplication | None = None


def open_notification_dialog() -> None:
    if app := _app:
        app.show_dialog(NotificationDialog, lambda: NotificationDialog(app).window)


def close_notification_dialog() -> None:
    global notification_dialog
    if notification_dialog:
        notification_dialog.window.request_close()

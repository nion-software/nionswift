from __future__ import annotations

# standard libraries
import asyncio
import contextlib
import dataclasses
import datetime
import functools
import gettext
import json
import logging
import operator
import os
import pathlib
import pkgutil
import re
import sys
import time
import typing
import urllib.parse
import uuid
import webbrowser

# third party libraries
# None

# local libraries
from nion.swift import ActivityPanel
from nion.swift import DataPanel
from nion.swift import DocumentController
from nion.swift import FilterPanel
from nion.swift import HistoryPanel
from nion.swift import HistogramPanel
from nion.swift import InfoPanel
from nion.swift import Inspector
from nion.swift import MetadataPanel
from nion.swift import NotificationDialog
from nion.swift import Panel
from nion.swift import ProjectPanel
from nion.swift import SessionPanel
from nion.swift import Task
from nion.swift import ToolbarPanel
from nion.swift import Undo
from nion.swift import Workspace
from nion.swift.model import ApplicationData
from nion.swift.model import ColorMaps
from nion.swift.model import CommandHistory
from nion.swift.model import DocumentModel
from nion.swift.model import Feature
from nion.swift.model import FileStorageSystem
from nion.swift.model import PlugInManager
from nion.swift.model import Profile
from nion.swift.model import Symbolic
from nion.swift.model import Utility
from nion.ui import Application as UIApplication
from nion.ui import CanvasItem
from nion.ui import Declarative
from nion.ui import Dialog
from nion.ui import PreferencesDialog
from nion.ui import UserInterface
from nion.ui import Window as UIWindow
from nion.utils import Event
from nion.utils import Geometry
from nion.utils import ListModel
from nion.utils import Model
from nion.utils import Registry
from nion.utils import Stream

if typing.TYPE_CHECKING:
    from nion.swift.model import DisplayItem

_ = gettext.gettext

app: Application = typing.cast("Application", None)


class PersistenceHandler(UserInterface.PersistenceHandler):
    # handle persistent values using a file instead of ui-tool.

    def get_string(self, key: str) -> typing.Tuple[bool, str]:
        application_data = ApplicationData.get_data()
        values = application_data.get("preference-values", dict())
        if key in values:
            return True, values.get(key)
        return False, str()

    def set_string(self, key: str, value: str) -> bool:
        application_data = ApplicationData.get_data()
        values = application_data.setdefault("preference-values", dict())
        values[key] = value
        ApplicationData.set_data(application_data)
        return True

    def remove_key(self, key: str) -> bool:
        application_data = ApplicationData.get_data()
        values = application_data.get("preference-values", dict())
        if key in values:
            values.pop(key)
            ApplicationData.set_data(application_data)
            return True
        return False


@dataclasses.dataclass
class AboutDialogTab:
    label: str
    markdown: str
    uuid: uuid.UUID = dataclasses.field(default_factory=uuid.uuid4, init=False, repr=False)

    def __hash__(self) -> int:
        return hash(self.uuid)


def build_recent_changes_tab() -> AboutDialogTab:
    markdown = str()

    changes_json_data = pkgutil.get_data(__name__, "resources/changes.json")
    assert changes_json_data is not None
    changes_data: typing.Sequence[typing.Mapping[str, typing.Any]] = json.loads(changes_json_data)

    for version_d in changes_data:
        changes_version_str = version_d["version"]
        release_date_str = version_d.get("release_date")
        markdown += "\n" + "### " + changes_version_str + (
            f" ({release_date_str})" if release_date_str else "") + "\n"
        for notes_d in version_d.get("notes", list()):
            summary_line = notes_d["summary"]
            issue_thunks = list()
            for issue_url in notes_d.get("issues", list()):
                numbers = re.findall(r"\d+", issue_url)
                if numbers:
                    issue_number = numbers[-1]
                    issue_thunks.append(f"[#{issue_number}]({issue_url})")
            if issue_thunks:
                summary_line += " (" + ", ".join(issue_thunks) + ")"
            author_thunks = list()
            for author_d in notes_d.get("authors", list()):
                author = author_d.get("github")
                if author:
                    author_thunks.append(f"[{author}](https://github.com/{author})")
            if author_thunks:
                summary_line += " by " + ", ".join(author_thunks)
            markdown += "* " + summary_line + "\n"

    return AboutDialogTab(_("Recent Changes"), markdown)


Registry.register_component(build_recent_changes_tab(), {"about-box-markdown-tabs"})


class AboutDialog(Dialog.OkCancelDialog):
    def __init__(self, ui: UserInterface.UserInterface, parent_window: UIWindow.Window, version_str: str):
        super().__init__(ui, include_cancel=False, parent_window=parent_window)

        class Handler(Declarative.Handler):
            def __init__(self) -> None:
                super().__init__()

                logo_png = pkgutil.get_data(__name__, "resources/Logo3.png")
                assert logo_png is not None

                self.icon = CanvasItem.load_rgba_data_from_bytes(logo_png)

                u = Declarative.DeclarativeUI()

                base_prefix_label = [u.create_spacing(13), u.create_label(text=sys.base_prefix)] if sys.base_prefix else [u.create_spacing(0)]

                about_dialog_tabs = typing.cast(list[AboutDialogTab], list(Registry.get_components_by_type("about-box-markdown-tabs")))

                markdown_tabs = list[Declarative.UIDescriptionResult]()

                for i, markdown_tab in enumerate(about_dialog_tabs):
                    markdown_tabs.append(u.create_tab(label=markdown_tab.label,
                                                      content=u.create_column(u.create_scroll_area(u.create_column(
                                                          u.create_text_browser(markdown=f"@binding(_markdown_tab_{i})",
                                                                                on_anchor_clicked="handle_anchor_clicked",
                                                                                size_policy_vertical="expanding"))))))
                    setattr(self, f"_markdown_tab_{i}", markdown_tab.markdown)

                package_names = []
                package_versions = []

                for __, package_name, package_version in Application.get_nion_swift_version_info():
                    package_names.append(u.create_label(text=package_name))
                    package_versions.append(u.create_label(text=package_version))

                packages_scroll_area = u.create_scroll_area(u.create_row(u.create_column(*package_names), u.create_spacing(8),
                                                         u.create_column(*package_versions), u.create_stretch(),
                                                         spacing=8))
                icon_column = u.create_column(u.create_image(image="icon", width=72, height=72), u.create_stretch(), margin=4, spacing=8)
                main_content_column = u.create_column(u.create_label(text=f"Nion Swift {version_str}"),
                                                      u.create_label(text="Copyright Bruker 2025. All Rights Reserved."),
                                                      u.create_spacing(13),
                                                      u.create_label(text=f"Python {sys.version}", word_wrap=True),
                                                      *base_prefix_label, packages_scroll_area, u.create_stretch(),
                                                      margin_top=4,
                                                      margin_bottom=4,
                                                      spacing=8)

                recent_changes_content_column = u.create_column(u.create_scroll_area(u.create_column(
                    u.create_text_browser(markdown="@binding(markdown)", on_anchor_clicked="handle_anchor_clicked", size_policy_vertical="expanding"))))

                main_tabs = u.create_tabs(
                    u.create_tab(label=_("About"), content=main_content_column),
                    *markdown_tabs,
                    style="minimal"
                )
                self.ui_view = u.create_column(
                    u.create_row(
                        icon_column,
                        main_tabs,
                        spacing=8,
                        margin=6
                    ),
                    min_width=640,
                    min_height=300
                )

            def handle_anchor_clicked(self, widget: Declarative.UIWidget, anchor: str) -> bool:
                o = urllib.parse.urlparse(anchor)
                if o.scheme in ("http", "https"):
                    webbrowser.open(anchor)
                    return True
                return False

        self.content.add(Declarative.DeclarativeWidget(ui, self.event_loop or asyncio.get_event_loop(), Handler()))


# facilitate bootstrapping the application
_original_dgettext = gettext.dgettext


def install_gettext_fast_path(domain: str = "messages", localedir: str | None = None) -> None:
    """Resolve the gettext catalog once instead of on every translated string.

    gettext.gettext calls gettext.dgettext for each message, which calls gettext.translation, which probes the
    filesystem for a catalog and raises FileNotFoundError when there is none. That costs about eight microseconds
    per call, on the main thread, for every translated string in the user interface. Resolving the catalog once
    per process reduces it to a dictionary lookup.

    Replacing dgettext takes effect even in modules which already bound gettext.gettext at import time, because
    gettext.gettext looks dgettext up in the gettext module namespace on each call.
    """
    # fallback=True returns a NullTranslations, whose gettext returns the message unchanged, rather than raising.
    translation = gettext.translation(domain, localedir, fallback=True)

    def dgettext(message_domain: str, message: str) -> str:
        # a message for another domain is left to the original implementation, so binding a text domain elsewhere
        # still works.
        if message_domain != domain:
            return _original_dgettext(message_domain, message)
        return translation.gettext(message)

    gettext.dgettext = dgettext  # type: ignore  # parameter name differs from the stub; call is positional-only in practice


@contextlib.contextmanager
def _recording_action(action_id: str, title: str, details: str, *, invoked_from: UIWindow.ActionOrigin | None, invoked_from_id: str | None,
                      parameters: typing.Mapping[str, typing.Any] | None = None) -> typing.Iterator[None]:
    """Record an action in the command history while the context is entered.

    The action is recorded on entering, so it comes before the changes it makes, and those changes are written as made in
    the action. Its end is recorded on leaving, with the duration, even if the action raises.
    """
    # the time written at the end is how long the action ran on the main thread before returning, or raising. it leaves
    # out work the action leaves for later, such as a computation, and includes time a person spends in a dialog the
    # action waits for, such as a file dialog.
    CommandHistory.record(CommandHistory.CommandHistoryEntryKind.ACTION, title, identifier=action_id, invoked_from=invoked_from,
                          invoked_from_id=invoked_from_id, parameters=parameters, details=details)
    start_time = time.perf_counter()
    try:
        with Undo.running_action(action_id):
            yield
    finally:
        CommandHistory.record(CommandHistory.CommandHistoryEntryKind.ACTION_END, title, identifier=action_id, duration=time.perf_counter() - start_time)


class LogMessageListener:
    """Hold an Output panel's listener to the log handler until it is closed or dropped.

    Close it before dropping it, so that a message logged meanwhile is not lost.
    """

    def __init__(self, handler: logging.Handler, listener: Event.EventListener) -> None:
        self.__handler = handler
        self.__listener: Event.EventListener | None = listener

    def close(self) -> None:
        """Stop passing log messages."""
        # emit runs under the handler's lock, so dropping the listener under it too means that a message logged on
        # another thread meanwhile is not lost.
        self.__handler.acquire()
        try:
            self.__listener = None
        finally:
            self.__handler.release()


class OutputLogHandler(logging.Handler):
    """Pass each log message at INFO or above to its listeners, the Output panels, and keep the messages logged while it has none."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)

        # the messages logged while the handler has no listener, which the handler's lock guards.
        self.__messages: list[str] = list()

        self.__log_message_event = Event.Event()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            # the default format is the message, followed by the traceback or stack which the record carries.
            message = self.format(record)
        except Exception:
            self.handleError(record)
            return
        if self.__log_message_event.listener_count:
            self.__log_message_event.fire(message)
        else:
            self.__messages.append(message)

    def listen(self, handle_kept_log_messages: typing.Callable[[typing.Sequence[str]], None],
               handle_log_message: typing.Callable[[str], None]) -> LogMessageListener:
        """Pass the kept messages to handle_kept_log_messages, and return a listener which passes each later message to handle_log_message."""
        # emit runs under the handler's lock, so taking the kept messages and listening under it too means that a message
        # logged on another thread meanwhile is not lost or passed twice.
        self.acquire()
        try:
            messages, self.__messages = self.__messages, list()
            handle_kept_log_messages(messages)
            return LogMessageListener(self, self.__log_message_event.listen(handle_log_message))
        finally:
            self.release()


class Application(UIApplication.BaseApplication):
    count = 0  # useful for detecting leaks in tests

    def __init__(self, ui: UserInterface.UserInterface, set_global: bool = True, use_existing_event_loop: bool = False) -> None:
        super().__init__(ui)
        self.__class__.count += 1

        install_gettext_fast_path()

        self.__use_existing_event_loop = use_existing_event_loop
        self.__existing_event_loop: asyncio.AbstractEventLoop | None = None

        # reset these values for tests. otherwise tests run slower after app.start is called in any previous test.
        Symbolic.computation_min_period = 0.0
        Symbolic.computation_min_factor = 0.0

        logging.getLogger("migration").setLevel(logging.ERROR)
        logging.getLogger("loader").setLevel(logging.ERROR)

        logging.getLogger("_commands").disabled = True

        ui.set_application_info("Nion Swift", "Nion", "nion.com")

        ui.set_persistence_handler(PersistenceHandler())
        setattr(self.ui, "persistence_root", "3")  # sets of preferences
        self.version_str = "16.18.1"

        self.document_model_available_event = Event.Event()

        global app
        app = self  # hack to get the single instance set. hmm. better way?

        self.__profile: typing.Optional[Profile.Profile] = None
        self.__document_model: typing.Optional[DocumentModel.DocumentModel] = None

        # whether the command history recorded the launch, so that it records the shutdown only after a launch.
        self.__is_launch_recorded = False

        self.__menu_handlers: typing.List[typing.Callable[[DocumentController.DocumentController], None]] = []

        # whether initialize registered this application, so that deinitialize unregisters it only then.
        self.__is_registered = False

        # the handler which passes log messages to the Output panels.
        self.__output_log_handler = OutputLogHandler()

        # the declarative constructors of the inspector, which deinitialize unregisters.
        self.__declarative_constructors = [Inspector.DeclarativeDataSourceChooserConstructor(), Inspector.DeclarativeTextPushButtonWidgetConstructor(), Inspector.DeclarativeColorChooserConstructor()]
        for declarative_constructor in self.__declarative_constructors:
            Registry.register_component(declarative_constructor, {"declarative_constructor"})

        workspace_manager = Workspace.WorkspaceManager()
        workspace_manager.register_panel(SessionPanel.SessionPanel, "session-panel", _("Session"), ["left", "right"], "right", {"min-width": 320, "height": 80})
        workspace_manager.register_panel(ProjectPanel.CollectionsPanel, "collections-panel", _("Collections"), ["left", "right"], "left", {"min-width": 320, "min-height": 200})
        workspace_manager.register_panel(DataPanel.DataPanel, "data-panel", _("Data Panel"), ["left", "right"], "left", {"min-width": 320, "min-height": 320})
        workspace_manager.register_panel(HistogramPanel.HistogramPanel, "histogram-panel", _("Histogram"), ["left", "right"], "right", {"min-width": 320, "height": 140})
        workspace_manager.register_panel(InfoPanel.InfoPanel, "info-panel", _("Info"), ["left", "right"], "right", {"min-width": 320, "height": 60})
        workspace_manager.register_panel(Inspector.InspectorPanel, Inspector.INSPECTOR_PANEL_ID, _("Inspector"), ["left", "right"], "right", {"min-width": 320})
        workspace_manager.register_panel(Task.TaskPanel, "task-panel", _("Task Panel"), ["left", "right"], "right", {"min-width": 320})
        workspace_manager.register_panel(Panel.OutputPanel, "output-panel", _("Output"), ["bottom"], "bottom", {"min-width": 480, "min-height": 200})
        workspace_manager.register_panel(ToolbarPanel.ToolbarPanel, "toolbar-panel", _("Toolbar"), ["top"], "top", {"height": 30})
        workspace_manager.register_panel(MetadataPanel.MetadataPanel, "metadata-panel", _("Metadata"), ["left", "right"], "right", {"width": 320, "height": 8})
        workspace_manager.register_panel(ActivityPanel.ActivityPanel, "activity-panel", _("Activity"), ["left", "right"], "right", {"min-width": 320, "height": 80})
        workspace_manager.register_panel(HistoryPanel.HistoryPanel, "history-panel", _("History"), ["left", "right"], "right", {"preferred-width": 650, "preferred-height": 400},
                                         feature_id=HistoryPanel.history_panel_feature_id, is_floating=True)
        workspace_manager.register_filter_panel(FilterPanel.FilterPanel)

    def __purge_log_files(self, log_dir_path: pathlib.Path) -> None:
        try:
            @dataclasses.dataclass
            class LogFile:
                absolute_file_path: pathlib.Path
                time_delta: datetime.timedelta

            if log_dir_path.exists():
                log_files = list[LogFile]()
                now = datetime.datetime.now()
                for file_path in log_dir_path.rglob("commands*.log*"):
                    log_files.append(LogFile(file_path, now - datetime.datetime.fromtimestamp(file_path.stat().st_mtime)))
                log_files.sort(key=operator.attrgetter("time_delta"))
                for index, log_file in enumerate(log_files):
                    if index >= 100 or log_file.time_delta.days > 30:  # note: index is number from 0
                        logging.info(f"Purging log file {log_file.absolute_file_path}")
                        log_file.absolute_file_path.unlink()
        except Exception as e:
            logging.error(f"Error purging log files: {e}")
            # do not raise here; otherwise an error here will prevent launch.

    def _get_event_loop(self) -> asyncio.AbstractEventLoop | None:
        return self.__existing_event_loop if self.__use_existing_event_loop else super()._get_event_loop()

    def _initialize_event_loop(self) -> None:
        if self.__use_existing_event_loop:
            self.__existing_event_loop = asyncio.get_event_loop()
        else:
            super()._initialize_event_loop()

    def _deinitialize_event_loop(self) -> None:
        if self.__use_existing_event_loop:
            self.__existing_event_loop = None
        else:
            super()._deinitialize_event_loop()

    def initialize(self, *, load_plug_ins: bool = True, use_root_dir: bool = True) -> None:
        # attach the handler first, so that the first Output panel shows the messages of startup.
        logging.getLogger().addHandler(self.__output_log_handler)
        super().initialize()
        NotificationDialog._app = self
        # configure app data
        if load_plug_ins:
            now_slug = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            log_dir_path = pathlib.Path(self.ui.get_data_location()) / "Logs"
            log_dir_path.mkdir(parents=True, exist_ok=True)
            log_file_path = log_dir_path / f"commands_{now_slug}.log"
            log_formatter = logging.Formatter('%(asctime)s - %(message)s')
            log_file_handler = logging.FileHandler(log_file_path)
            log_file_handler.setFormatter(log_formatter)
            commands_logger = logging.getLogger("_commands")
            commands_logger.propagate = False
            commands_logger.disabled = False
            commands_logger.setLevel(logging.DEBUG)
            for handler in list(commands_logger.handlers):
                commands_logger.removeHandler(handler)
            commands_logger.addHandler(log_file_handler)
            commands_logger.addHandler(CommandHistory.command_history)

            python_version = str(sys.version.replace('\n', ''))

            COMMANDS_LOGGER_VERSION: typing.Final[str] = "1"
            ui_text = f"{type(self.ui).__name__} / {type(getattr(self.ui, 'proxy')).__name__} / {self.ui.get_build_version()}"
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.APPLICATION, f"application launched (version {COMMANDS_LOGGER_VERSION})")
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.APPLICATION, f"python version {python_version}")
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.APPLICATION, f"ui {ui_text}")
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.APPLICATION, f"qt {self.ui.get_qt_version()}")
            self.__is_launch_recorded = True

            logging.info(f"Launch time {datetime.datetime.now()}")
            logging.info(f"Python version {python_version}")
            logging.info(f"User interface class {type(self.ui).__name__} / {type(getattr(self.ui, 'proxy')).__name__}")
            logging.info(f"Build version (UI) {self.ui.get_build_version()}")
            logging.info(f"Qt version {self.ui.get_qt_version()}")
            self.__purge_log_files(log_dir_path)
            logging.info(f"Log file {log_file_path} (level {logging.getLevelName(commands_logger.level)})")
            app_data_file_path = self.ui.get_configuration_location() / pathlib.Path("nionswift_appdata.json")
            ApplicationData.set_file_path(app_data_file_path)
            logging.info("Application data: " + str(app_data_file_path))
            self.__initialize_features()
            PlugInManager.load_plug_ins(self.ui.get_document_location(), self.ui.get_data_location(), get_root_dir() if use_root_dir else None)
            color_maps_dir = self.ui.get_configuration_location() / pathlib.Path("Color Maps")
            if color_maps_dir.exists():
                logging.info("Loading color maps from " + str(color_maps_dir))
                ColorMaps.load_color_maps(color_maps_dir)
            else:
                logging.info("NOT Loading color maps from " + str(color_maps_dir) + " (missing)")
        Registry.register_component(self, {"application"})
        self.__is_registered = True

    def deinitialize(self) -> None:
        # shut down hardware source manager, unload plug-ins, and really exit ui
        logging.getLogger().removeHandler(self.__output_log_handler)
        NotificationDialog.close_notification_dialog()
        NotificationDialog._app = None
        if self.__is_registered:
            Registry.unregister_component(self, {"application"})
            self.__is_registered = False
        for declarative_constructor in self.__declarative_constructors:
            Registry.unregister_component(declarative_constructor, {"declarative_constructor"})
        self.__declarative_constructors = list()
        if self.__profile:
            self.__profile.close()
            self.__profile = None
        self.__document_model = None
        PlugInManager.unload_plug_ins()
        if self.__is_launch_recorded:
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.APPLICATION, "application shutdown")
        global app
        app = typing.cast(Application, None)  # hack to get the single instance set. hmm. better way?
        self.__class__.count -= 1
        super().deinitialize()

    def __initialize_features(self) -> None:
        enabled_feature_str = UserInterface.StringPersistentModel(self.ui, "enabled_feature_str", "")

        feature_manager = Feature.FeatureManager()
        feature_manager.enabled_feature_str = enabled_feature_str.value or str()

        def handle_feature_manager_property_changed(property_name: str) -> None:
            if property_name == "enabled_feature_str":
                enabled_feature_str.value = feature_manager.enabled_feature_str

        self.__enabled_feature_str_listener = feature_manager.property_changed_event.listen(handle_feature_manager_property_changed)

    def listen_log_messages(self, handle_kept_log_messages: typing.Callable[[typing.Sequence[str]], None],
                            handle_log_message: typing.Callable[[str], None]) -> LogMessageListener:
        """Listen to the log messages for an Output panel, and return the listener.

        handle_kept_log_messages receives the messages logged while no Output panel was listening, and
        handle_log_message receives each later message, on the thread which logs it. Both run while the log handler's
        lock is held, so they must not wait for a thread which logs. The caller closes the listener to stop receiving
        messages.
        """
        return self.__output_log_handler.listen(handle_kept_log_messages, handle_log_message)

    @property
    def profile(self) -> Profile.Profile:
        assert self.__profile
        return self.__profile

    @property
    def document_model(self) -> DocumentModel.DocumentModel:
        assert self.__document_model
        return self.__document_model

    # for testing
    def _set_document_model(self, document_model: DocumentModel.DocumentModel) -> None:
        self.__document_model = document_model

    def start(self, *, profile_dir: typing.Optional[pathlib.Path] = None, profile: typing.Optional[Profile.Profile] = None) -> bool:
        """Start the application.

        Creates the profile object using profile_path parameter (for testing), the profile path constructed from the
        name stored in preferences, or a default profile path.

        Attaches recent projects if profile is freshly created. The recent projects will initially be disabled and
        will require the user to explicitly upgrade them.

        Creates the document model with the profile.

        Creates the document window (aka document controller) with the document model.
        """
        logging.getLogger("migration").setLevel(logging.INFO)
        logging.getLogger("loader").setLevel(logging.INFO)

        # create or load the profile object. allow test to override profile.
        is_created = False
        if not profile:
            # determine the profile_path
            if profile_dir:
                profile_path = profile_dir / pathlib.Path("Profile").with_suffix(".nsproj")
            else:
                data_dir = pathlib.Path(self.ui.get_data_location())
                profile_name = pathlib.Path(self.ui.get_persistent_string("profile_name", "Profile"))
                profile_path = data_dir / profile_name.with_suffix(".nsproj")
            # create the profile
            profile, is_created = Profile.establish_profile(profile_path, self.event_loop)
        self.__profile = profile
        assert self.__profile

        # test code to reset script items
        # self.__profile.script_items_updated = False
        # while self.__profile.script_items:
        #     self.__profile.remove_script_item(self.__profile.script_items[-1])

        # migrate the interactive scripts persistent object
        if not self.__profile.script_items_updated:
            items_str = self.ui.get_persistent_string("interactive_scripts_1")
            if items_str:
                for item_dict in json.loads(items_str):
                    item_type = item_dict.get("__type__", None)
                    if item_type == "FolderListItem":
                        folder_path_str = item_dict.get("full_path", None)
                        folder_path = pathlib.Path(folder_path_str) if folder_path_str else None
                        if folder_path:
                            self.__profile.append_script_item(Profile.FolderScriptItem(pathlib.Path(folder_path)))
                    elif item_type == "ScriptListItem" and item_dict.get("indent_level", None) == 0:
                        script_path_str = item_dict.get("full_path", None)
                        script_path = pathlib.Path(script_path_str) if script_path_str else None
                        if script_path:
                            self.__profile.append_script_item(Profile.FileScriptItem(pathlib.Path(script_path)))
            else:
                items_old = self.ui.get_persistent_object("interactive_scripts_0", list())
                for script_path_str in items_old:
                    script_path = pathlib.Path(script_path_str) if script_path_str else None
                    if script_path:
                        self.__profile.append_script_item(Profile.FileScriptItem(pathlib.Path(script_path)))
            self.__profile.script_items_updated = True

        # configure the document model object.
        Symbolic.computation_min_period = 0.1
        Symbolic.computation_min_factor = 1.0

        # if it was created, it probably means it is migrating from an old version. so add all recent projects.
        # they will initially be disabled and the user will have to explicitly upgrade them.
        if is_created:
            # present a dialog for showing progress while finding existing projects
            u = Declarative.DeclarativeUI()
            task_message = u.create_label(text=_("Looking for existing projects..."))
            progress = u.create_progress_bar(value="@binding(progress_value_model.value)", width=300 - 24)
            progress_message = u.create_label(text="@binding(message_str_model.value)")
            main_column = u.create_column(task_message, progress, progress_message, spacing=8, width=300)
            window = u.create_window(main_column, title=_("Locating Existing Projects"), margin=12, window_style="tool")

            # handler for the progress window. defines two value models: progress, an int 0-100; and message, a string.
            class FindExistingProjectsWindowHandler(Declarative.WindowHandler):
                def __init__(self, *, completion_fn: typing.Optional[typing.Callable[[], None]] = None):
                    super().__init__(completion_fn=completion_fn)
                    self.progress_value_model = Model.PropertyModel(0)
                    self.message_str_model = Model.PropertyModel(str())

            # construct the window handler and run it. when the dialog closes, it will continue by
            # calling open default project.
            def complete_find_existing_projects() -> None:
                self.__open_default_project(profile_dir, is_created)
                self._exit_prevent_close_state()

            self._enter_prevent_close_state()

            window_handler = FindExistingProjectsWindowHandler(completion_fn=complete_find_existing_projects)
            window_handler.run(window, app=self)

            # define an async routine that will perform the finding of the existing projects.
            # this is just a loop that yields via asyncio.sleep periodically. the loop loads
            # the projects and updates the progress and message value models in the dialog.
            # when finished, it asks the window to close on its next periodic call. it is
            # necessary to close this way because the close request may close the event loop
            # in which we're executing. so queueing the close request avoids that.
            async def find_existing_projects() -> None:
                recent_library_paths = self.get_recent_library_paths()
                for index, library_path in enumerate(recent_library_paths):
                    window_handler.progress_value_model.value = 100 * index // len(recent_library_paths)
                    window_handler.message_str_model.value = str(library_path.name)
                    logging.getLogger("loader").info(f"Adding existing project {index + 1}/{len(recent_library_paths)} {library_path}")
                    await asyncio.sleep(0)
                    assert self.__profile
                    self.__profile.add_project_folder(pathlib.Path(library_path), load=False)
                window_handler.progress_value_model.value = 100
                window_handler.message_str_model.value = _("Finished")
                await asyncio.sleep(1)
                window_handler.window.queue_request_close()

            # launch the find existing projects task asynchronously.
            window_handler.window.event_loop.create_task(find_existing_projects())
            return True
        else:
            # continue with opening the default project
            return self.__open_default_project(profile_dir, is_created)

    def __show_project_error_dialog(self, title: str, message: str, *, completion_fn: typing.Optional[typing.Callable[[], None]] = None) -> None:
        # during project management dialogs, we want to prevent the application from closing.
        # so we enter a 'prevent close state', and then show the dialog. when the dialog completes,
        # we exit the 'prevent close state'. if an exception occurs, we also exit the prevent close state
        # and re-raise the exception.
        def handle_complete() -> None:
            self._exit_prevent_close_state()
            if callable(completion_fn):
                completion_fn()
        self._enter_prevent_close_state()
        try:
            # show_ok_dialog will present the dialog and return immediately. the completion function
            # will not be called until after this function returns. so handle exceptions here by exiting
            # the close prevent state and re-raising. once the dialog is shown, the user must interact with it
            # to dismiss it, at which point the completion function will be called, and the close prevent state
            # can be exited. there is no risk of the close state being exited twice in this design.
            self.show_ok_dialog(title, message, completion_fn=handle_complete)
        except Exception:
            self._exit_prevent_close_state()
            raise

    def __show_project_data_missing_dialog(self, error: FileStorageSystem.ProjectDataMissingError) -> None:
        # show the missing data folder, so that the user can restore it, and then let the user choose a project.
        message = _("Unable to open the project, since this data folder is missing:")
        self.__show_project_error_dialog(_("Error Opening Project"), f"{message}\n{error.project_data_path}", completion_fn=self.show_choose_project_dialog)

    def __show_project_version_newer_dialog(self, project_path: pathlib.Path) -> None:
        # tell the user to update, since the project isn't damaged, and then let the user choose a project.
        message = _("Unable to open the project, since a newer version of Nion Swift saved it. Update Nion Swift to open it.")
        self.__show_project_error_dialog(_("Error Opening Project"), f"{message}\n{project_path}", completion_fn=self.show_choose_project_dialog)

    def __open_default_project(self, profile_dir: typing.Optional[pathlib.Path], is_created: bool) -> bool:
        # if the default project is known, open it.
        # if it fails, ask the user to select another project.
        # if no default project is known, ask the user to choose one.

        profile = self.profile

        project_reference: typing.Optional[Profile.ProjectReference] = None

        if not project_reference:
            project_reference = profile.get_project_reference(profile.last_project_reference) if profile.last_project_reference else None

        update_last_project_reference = True

        keyboard_modifiers = self.ui.get_keyboard_modifiers(True)
        if keyboard_modifiers and keyboard_modifiers.shift:  # pass True since there has been no event yet
            project_reference = None
            update_last_project_reference = False

        if project_reference and project_reference.is_valid:
            try:
                document_controller = self.open_project_window(project_reference, update_last_project_reference)
            except FileStorageSystem.ProjectDataMissingError as e:
                self.__show_project_data_missing_dialog(e)
                return True
            except FileStorageSystem.ProjectVersionNewerError as e:
                self.__show_project_version_newer_dialog(e.project_path)
                return True
            except Exception:
                import traceback
                traceback.print_exc()
                self.__show_project_error_dialog(_("Error Opening Project"), _("Unable to open default project."), completion_fn=self.show_choose_project_dialog)
                return True

            if profile_dir is None:
                # output log message unless we passed a profile_dir for testing.
                logging.getLogger("loader").info("Welcome to Nion Swift.")

            selected_display_panel = document_controller.selected_display_panel
            if selected_display_panel and is_created and len(document_controller.document_model.display_items) > 0:
                selected_display_panel.set_display_panel_display_item(document_controller.document_model.display_items[0])
                selected_display_panel.perform_action("set_fill_mode")
        else:
            self.show_choose_project_dialog()

        return True

    def open_project_manager(self) -> None:
        self.show_dialog(ProjectPanel.ProjectDialog, lambda: ProjectPanel.ProjectDialog(self.ui, self))

    def open_project_window(self, project_reference: Profile.ProjectReference, update_last_project_reference: bool = True) -> DocumentController.DocumentController:
        assert self.__profile

        self.__profile.read_project(project_reference)

        document_model = project_reference.document_model
        assert document_model

        document_model.create_default_data_groups()

        # create the document controller
        document_controller = self.create_document_controller(document_model, "library", project_reference=project_reference)

        if update_last_project_reference:
            self.__profile.last_project_reference = project_reference.uuid

        project_reference.last_used = datetime.datetime.now()

        return document_controller

    def show_open_project_dialog(self) -> None:
        profile = self.profile
        with self.prevent_close():
            ui = self.ui
            filter_str = "Projects (*.nsproj);;Legacy Libraries (*.nslib);;All Files (*.*)"
            import_dir = ui.get_persistent_string("open_directory", ui.get_document_location())
            paths, selected_filter, selected_directory = ui.get_file_paths_dialog(_("Add Existing Library"), import_dir, filter_str)
            if len(paths) == 1:
                ui.set_persistent_string("open_directory", selected_directory)
                project_reference = profile.open_project(pathlib.Path(paths[0]))
                if project_reference:
                    self.open_project_reference(project_reference)
                else:
                    self.__show_project_error_dialog(_("Error Opening Project"), _("Unable to open project."), completion_fn=self.show_choose_project_dialog)

    def show_choose_project_dialog(self) -> None:
        with self.prevent_close():
            u = Declarative.DeclarativeUI()
            button_row = u.create_row(u.create_push_button(text=_("New..."), on_clicked="new_project"),
                                      u.create_push_button(text=_("Open..."), on_clicked="open_project"),
                                      u.create_stretch(),
                                      u.create_push_button(text=_("Cancel"), on_clicked="close_window"),
                                      u.create_push_button(text=_("Open Selected"), on_clicked="open_recent"),
                                      spacing=8)

            project_references_model = ListModel.FilteredListModel(container=self.__profile, items_key="project_references")
            project_references_model.filter = ListModel.PredicateFilter(lambda pr: bool(pr.project_state != "loaded"))
            project_references_model.sort_key = lambda pr: pr.recents_key
            project_references_model.sort_reverse = True

            class ProjectReferenceItem:
                # provides a str converter and a tool tip.
                def __init__(self, project_reference: Profile.ProjectReference):
                    self.project_reference = project_reference

                def __str__(self) -> str:
                    project_reference = self.project_reference
                    project_title = project_reference.title or str()
                    project_title += " [" + (project_reference.last_used or project_reference.modified).strftime('%Y-%m-%d') + "]"
                    if project_reference.project_state == "needs_upgrade":
                        project_title += " " + _("(NEEDS UPGRADE)")
                    elif project_reference.project_state == "missing":
                        project_title += " " + _("(MISSING)")
                    elif FileStorageSystem.is_newer_project_version(project_reference.project_version):
                        project_title += " " + _("(NEWER VERSION)")
                    elif project_reference.project_state != "unloaded" or project_reference.project_version != FileStorageSystem.PROJECT_VERSION:
                        project_title += " " + _("(UNREADABLE)")
                    return project_title

                @property
                def tool_tip(self) -> str:
                    return str(self.project_reference.path)

            project_reference_items_model = ListModel.MappedListModel(container=project_references_model,
                                                                      master_items_key="project_references",
                                                                      items_key="project_reference_items",
                                                                      map_fn=ProjectReferenceItem)

            item_list = u.create_list_box(items_ref="@binding(list_property_model.value)",
                                          current_index="@binding(current_index)",
                                          min_height=180, min_width=240,
                                          size_policy_horizontal="expanding",
                                          size_policy_vertical="expanding",
                                          on_item_selected="recent_item_selected",
                                          on_item_handle_context_menu="item_handle_context_menu")

            main_column = u.create_column(u.create_label(text=_("Recent Projects")),
                                          item_list,
                                          u.create_spacing(13),
                                          button_row, spacing=8, min_width=360)
            window = u.create_window(main_column, title=_("Choose Project"), margin=12, window_style="tool")

            class ChooseProjectHandler(Declarative.WindowHandler):
                def __init__(self, application: Application):
                    super().__init__()
                    self.__application = application
                    self.current_index = 0
                    self.list_property_model = ListModel.ListPropertyModel(project_reference_items_model)
                    self.__application._enter_prevent_close_state()

                def close(self) -> None:
                    self.__application._exit_prevent_close_state()
                    super().close()

                def recent_item_selected(self, widget: Declarative.UIWidget, current_index: int) -> None:
                    if 0 <= current_index < len(project_reference_items_model.project_reference_items):
                        # to ensure the application does not close upon closing the last window, force it
                        # to stay open while the window is closed and another reopened.
                        with self.__application.prevent_close():
                            self.close_window()
                            project_reference_item = project_reference_items_model.project_reference_items[current_index]
                            # the closed window can no longer run actions, so the application runs this one.
                            context = UIWindow.ActionContext(self.__application, None, None)
                            context.parameters["project_reference_uuid"] = str(project_reference_item.project_reference.uuid)
                            self.__application.perform_action_in_context("project.open_recent", context, invoked_from=UIWindow.ActionOrigin.DIALOG, invoked_from_id="choose_project")

                def new_project(self, widget: Declarative.UIWidget) -> None:
                    # to ensure the application does not close upon closing the last window, force it
                    # to stay open while the window is closed and another reopened.
                    with self.__application.prevent_close():
                        context = UIWindow.ActionContext(self.__application, self.window, None)
                        self.window.perform_action_in_context("project.new_project", context, invoked_from=UIWindow.ActionOrigin.DIALOG, invoked_from_id="choose_project")

                def open_project(self, widget: Declarative.UIWidget) -> None:
                    # to ensure the application does not close upon closing the last window, force it
                    # to stay open while the window is closed and another reopened.
                    with self.__application.prevent_close():
                        context = UIWindow.ActionContext(self.__application, self.window, None)
                        self.window.perform_action_in_context("project.open_project_dialog", context, invoked_from=UIWindow.ActionOrigin.DIALOG, invoked_from_id="choose_project")
                        self.close_window()

                def open_recent(self, widget: Declarative.UIWidget) -> None:
                    self.recent_item_selected(widget, self.current_index)

                def item_handle_context_menu(self, widget: Declarative.UIWidget, *,
                                             gx: int, gy: int,
                                             index: typing.Optional[int], **kwargs: typing.Any) -> bool:
                    if index is not None:
                        project_reference_item = project_reference_items_model.project_reference_items[index]
                        menu = self.window.create_context_menu()

                        def perform_project_action(action_id: str, project_reference: Profile.ProjectReference) -> None:
                            context = UIWindow.ActionContext(self.__application, self.window, None)
                            context.parameters["project_reference_uuid"] = str(project_reference.uuid)
                            self.window.perform_action_in_context(action_id, context, invoked_from=UIWindow.ActionOrigin.CONTEXT_MENU, invoked_from_id="choose_project")

                        menu.add_menu_item(_("Open Project Location"), functools.partial(perform_project_action, "project.reveal_location", project_reference_item.project_reference))
                        menu.add_separator()
                        menu.add_menu_item(_("Remove Project from List"), functools.partial(perform_project_action, "project.remove_from_list", project_reference_item.project_reference))
                        menu.add_menu_item(_("Rename Project..."), functools.partial(perform_project_action, "project.rename_project", project_reference_item.project_reference))

                        menu.popup(gx, gy)
                    return True

            ChooseProjectHandler(self).run(window, app=self, persistent_id="choose_project")

    def get_recent_library_paths(self) -> typing.List[pathlib.Path]:
        workspace_history = self.ui.get_persistent_object("workspace_history", list())
        return [pathlib.Path(file_path) for file_path in workspace_history if os.path.exists(file_path)]

    def create_document_controller(self, document_model: DocumentModel.DocumentModel, workspace_id: str,
                                   display_item: typing.Optional[DisplayItem.DisplayItem] = None,
                                   project_reference: typing.Optional[Profile.ProjectReference] = None) -> DocumentController.DocumentController:
        self._set_document_model(document_model)  # required to allow API to find document model
        document_controller = DocumentController.DocumentController(self.ui, document_model, workspace_id=workspace_id,
                                                                    app=self, project_reference=project_reference)
        self.document_model_available_event.fire(document_model)
        # attempt to set data item / group
        if display_item:
            display_panel = document_controller.selected_display_panel
            if display_panel:
                display_panel.set_display_panel_display_item(display_item)
        setattr(document_controller, "_dynamic_recent_project_actions", list())
        # restore the ui state and geometry before show so that it pops up in the right location
        document_controller.restore_ui_state_and_geometry()
        document_controller.show()
        return document_controller

    def _set_profile_for_test(self, profile: typing.Optional[Profile.Profile]) -> None:
        self.__profile = profile

    @property
    def document_controllers(self) -> typing.List[DocumentController.DocumentController]:
        return typing.cast(typing.List[DocumentController.DocumentController], self.windows)

    def register_menu_handler(self, new_menu_handler: typing.Callable[[DocumentController.DocumentController], None]) -> typing.Callable[[DocumentController.DocumentController], None]:
        assert new_menu_handler not in self.__menu_handlers
        self.__menu_handlers.append(new_menu_handler)
        # when a menu handler is registered, let it immediately know about existing menu handlers
        for document_controller in self.windows:
            new_menu_handler(typing.cast(DocumentController.DocumentController, document_controller))
        # return the menu handler so that it can be used to unregister (think: lambda)
        return new_menu_handler

    def unregister_menu_handler(self, menu_handler: typing.Callable[[DocumentController.DocumentController], None]) -> None:
        self.__menu_handlers.remove(menu_handler)

    @property
    def menu_handlers(self) -> typing.Sequence[typing.Callable[[DocumentController.DocumentController], None]]:
        return list(self.__menu_handlers)

    def _menu_about_to_show(self, window: UIWindow.Window, menu: UserInterface.Menu) -> bool:
        if menu.menu_id == "recent_projects":
            self.__about_to_show_recent_projects_menu(window, menu)
            return True
        return super()._menu_about_to_show(window, menu)

    def _run_action(self, action: UIWindow.Action, action_context: UIWindow.ActionContext, *, user_interaction: bool) -> UIWindow.ActionResult:
        # the summary and the name are read before the action is recorded, so that one which raises leaves no unfinished action.
        action_summary = action.get_action_summary(action_context)
        action_name = action.get_action_name(action_context)
        with _recording_action(action.action_id, action_name, action_summary, invoked_from=action_context.invoked_from,
                               invoked_from_id=action_context.invoked_from_id, parameters=action_context.parameters):
            return super()._run_action(action, action_context, user_interaction=user_interaction)

    def _run_edit_command(self, window: UIWindow.Window, edit_command: UIWindow.EditCommand, dispatch: typing.Callable[[], None], *,
                          invoked_from: UIWindow.ActionOrigin | None, invoked_from_id: str | None) -> None:
        # window.<id> is the edit command's id in the command log, where the ranking script and old logs expect it.
        log_id = f"window.{edit_command.edit_command_id}"
        with _recording_action(log_id, edit_command.title, f"{log_id}: {edit_command.title}", invoked_from=invoked_from, invoked_from_id=invoked_from_id):
            super()._run_edit_command(window, edit_command, dispatch, invoked_from=invoked_from, invoked_from_id=invoked_from_id)

    def __about_to_show_recent_projects_menu(self, window: UIWindow.Window, menu: UserInterface.Menu) -> None:
        # recent project actions are stored with the window so they can be deleted.
        if hasattr(window, "_dynamic_recent_project_actions"):
            for recent_project_action in getattr(window, "_dynamic_recent_project_actions"):
                menu.remove_action(recent_project_action)
        setattr(window, "_dynamic_recent_project_actions", list())
        profile = self.profile
        project_references: typing.List[Profile.ProjectReference] = list(filter(lambda pr: pr.project_state != "loaded", profile.project_references))
        project_references = sorted(project_references, key=operator.attrgetter("recents_key"), reverse=True)
        for project_reference in project_references[:20]:
            if project_reference.project_state != "loaded":
                project_title = project_reference.title
                project_title += " [" + (project_reference.last_used or project_reference.modified).strftime('%Y-%m-%d') + "]"
                if project_reference.project_state == "needs_upgrade":
                    project_title += " " + _("(NEEDS UPGRADE)")
                elif project_reference.project_state == "missing":
                    project_title += " " + _("(MISSING)")
                elif FileStorageSystem.is_newer_project_version(project_reference.project_version):
                    project_title += " " + _("(NEWER VERSION)")
                elif project_reference.project_state != "unloaded" or project_reference.project_version != FileStorageSystem.PROJECT_VERSION:
                    project_title += " " + _("(UNREADABLE)")
                if menu_action := window.add_action_to_main_menu(menu, "project.open_recent", title=project_title, parameters={"project_reference_uuid": str(project_reference.uuid)}):
                    getattr(window, "_dynamic_recent_project_actions").append(menu_action)

    def _get_recent_project_references(self) -> typing.Sequence[Profile.ProjectReference]:
        profile = self.profile
        project_references: typing.List[Profile.ProjectReference] = list(filter(lambda pr: pr.project_state != "loaded", profile.project_references))
        return sorted(project_references, key=operator.attrgetter("recents_key"), reverse=True)

    def create_project_reference(self, directory: pathlib.Path, project_name: str) -> None:
        profile = self.profile
        project_reference = profile.create_project(directory, project_name)
        if project_reference:
            self.switch_project_reference(project_reference)

    def open_project_reference(self, project_reference: Profile.ProjectReference) -> None:
        with self.prevent_close():
            if project_reference.project_version == FileStorageSystem.PROJECT_VERSION and project_reference.project_state == "unloaded":
                self.switch_project_reference(project_reference)
            elif project_reference.project_state == "needs_upgrade":
                def handle_upgrade(result: bool) -> None:
                    profile = self.profile
                    if result and profile:
                        try:
                            new_project_reference = profile.upgrade(project_reference)
                        except FileExistsError:
                            message = _("Upgraded project already exists.")
                            self.__show_project_error_dialog(_("Error Upgrading Project"), f"{message}\n{project_reference.path}")
                            logging.getLogger("loader").info(f"Project already exists: {project_reference.path}")
                            new_project_reference = None
                        except Exception as e:
                            self.__show_project_error_dialog(_("Error Upgrading Project"), _("Unable to upgrade project."))
                            import traceback
                            traceback.print_exc()
                            new_project_reference = None
                        if new_project_reference:
                            self.switch_project_reference(new_project_reference)

                self.show_ok_cancel_dialog(_("Project Needs Upgrade"),
                                           _("This project needs to be upgraded to work with this version."),
                                           ok_text=_("Upgrade"),
                                           completion_fn=handle_upgrade)
            elif FileStorageSystem.is_newer_project_version(project_reference.project_version):
                self.__show_project_version_newer_dialog(project_reference.path)
            else:
                self.__show_project_error_dialog(_("Error Opening Project"), _("Unable to open project."), completion_fn=self.show_choose_project_dialog)

    def switch_project_reference(self, project_reference: Profile.ProjectReference) -> None:
        for window in self.windows:
            if isinstance(window, DocumentController.DocumentController):
                window.request_close()
        try:
            self.open_project_window(project_reference)
        except FileStorageSystem.ProjectDataMissingError as e:
            self.__show_project_data_missing_dialog(e)
        except FileStorageSystem.ProjectVersionNewerError as e:
            self.__show_project_version_newer_dialog(e.project_path)
        except Exception:
            self.__show_project_error_dialog(_("Error Opening Project"), _("Unable to open project."), completion_fn=self.show_choose_project_dialog)

    @classmethod
    def get_nion_swift_version_info(cls) -> typing.List[typing.Tuple[str, str, str]]:
        info = list()
        for path_str in sys.path:
            if path_str.endswith("site-packages"):
                site_packages_path = pathlib.Path(path_str)
                for package in sorted(path.stem for path in site_packages_path.glob("*dist-info")):
                    m = re.match(r"(.*)-(\d+\.\d+.*\d*)", package)
                    g = m.groups() if m else list()
                    if len(g) >= 2:
                        package_name = g[0]
                        package_version = g[1]
                        if package_name.startswith("nion") or package_name in ("python", "scipy", "numpy", "h5py"):
                            info.append((package, package_name, package_version))
        return info

    def show_about_box(self, parent_window: UIWindow.Window) -> None:
        self.show_dialog(AboutDialog, lambda: AboutDialog(self.ui, parent_window, self.version_str))

    def execute_command_list(
            self,
            commands: typing.Sequence[typing.Tuple[str, typing.Optional[typing.Dict[str, typing.Any]]]],
            *,
            command_delay: typing.Optional[float] = None,
            repeat: typing.Optional[int] = None
    ) -> None:
        """Execute a list of application level commands with optional delay between commands and optional repeat count.

        FOR TESTING ONLY.
        """

        def execute_next_command(
                commands: typing.Sequence[typing.Tuple[str, typing.Optional[typing.Dict[str, typing.Any]]]],
                remaining_commands: typing.MutableSequence[
                    typing.Tuple[str, typing.Optional[typing.Dict[str, typing.Any]]]],
                command_delay: float,
                repeat: int
        ) -> None:
            if remaining_commands:
                next_command = remaining_commands.pop(0)
                self.execute_action(next_command[0], parameters=next_command[1])
                self.event_loop.call_later(command_delay, execute_next_command, commands, remaining_commands, command_delay, repeat)
            elif repeat > 0:
                self.event_loop.call_later(command_delay, execute_next_command, commands, list(commands), command_delay, repeat - 1)

        self.event_loop.call_later(command_delay or 0.0, execute_next_command, commands, list(commands), command_delay or 0.0, repeat or 1)

    def rename_project(self, project_reference: Profile.ProjectReference, name: str) -> None:
        """Rename the project reference to the given name.

        If the project reference is the current project, it will be closed and reopened after renaming to update the title.
        """
        with self.prevent_close():
            renaming_current_project = project_reference.project is not None  # Project is open
            if renaming_current_project:
                for window in self.windows:
                    if isinstance(window, DocumentController.DocumentController):
                        window.request_close()
            error_message: str | None = None
            new_project_reference: Profile.ProjectReference | None = None
            try:
                new_project_reference, rename_result = self.profile.rename_project(project_reference, name)
                error_message = "\n".join(rename_result.error_messages)
            except Exception as e:
                # Catch and log any exceptions during the rename process
                error_message = _("Exception during renaming project")
                logging.exception(e)
                new_project_reference = project_reference if self.profile.get_project_reference(project_reference.uuid) else None
            finally:
                # Reopen the project only when renaming the current project and when the project reference is returned
                if renaming_current_project and new_project_reference is not None:
                    self.switch_project_reference(new_project_reference)

                if error_message:
                    self.__show_project_error_dialog(_("Error Renaming Project"), error_message)


def get_root_dir() -> str:
    root_dir = os.path.dirname((os.path.dirname(os.path.abspath(__file__))))
    path_ascend_count = 2
    for i in range(path_ascend_count):
        root_dir = os.path.dirname(root_dir)
    return root_dir


class FeaturesPreferencePanel:
    def __init__(self) -> None:
        self.identifier = "nion.swift.features-panel"
        self.label = _("Features")

    def build(self, ui: UserInterface.UserInterface, event_loop: typing.Optional[asyncio.AbstractEventLoop] = None, **kwargs: typing.Any) -> Declarative.DeclarativeWidget:
        u = Declarative.DeclarativeUI()

        class FeatureHandler(Declarative.Handler):
            def __init__(self, item: Feature.Feature) -> None:
                super().__init__()
                self.feature = item
                self.ui_view = u.create_column(
                    u.create_row(
                        u.create_check_box(text="@binding(feature.description)", checked="@binding(feature.enabled)"),
                        u.create_stretch(),
                        spacing=8
                    ),
                    spacing=8
                )

        class Handler(Declarative.Handler):
            def __init__(self) -> None:
                super().__init__()
                self.features = Feature.FeatureManager().features
                self.ui_view = u.create_column(
                    u.create_row(
                        u.create_label(text="Optional Features", width=120),
                        u.create_stretch(),
                        spacing=8
                    ),
                    u.create_divider(orientation="horizontal"),
                    u.create_scroll_area(content=u.create_column(u.create_column(items="features", item_component_id="feature-component", spacing=4), u.create_stretch())),
                    u.create_stretch(),
                    spacing=8
                )

            def create_handler(self, component_id: str, container: typing.Any = None, item: typing.Any = None, **kwargs: typing.Any) -> typing.Optional[Declarative.HandlerLike]:
                # this is called to construct contained declarative component handlers within this handler.
                if component_id == "feature-component":
                    assert container is not None
                    assert item is not None
                    return FeatureHandler(item)
                return None

        return Declarative.DeclarativeWidget(ui, event_loop or asyncio.get_event_loop(), Handler())


PreferencesDialog.PreferencesManager().register_preference_pane(FeaturesPreferencePanel())


def _find_project_reference(profile: Profile.Profile, project_reference_uuid_str: str) -> Profile.ProjectReference | None:
    # the project reference in the profile whose uuid, as a string, is the given one, or None if there is none.
    return next((project_reference for project_reference in profile.project_references if str(project_reference.uuid) == project_reference_uuid_str), None)


class OpenRecentProjectAction(UIWindow.Action):
    """Action for opening a project from the profile's list of projects.

    The project_reference_uuid parameter is the project reference's uuid as a string; if no project reference has it, the
    action does nothing. Opening a project may show a dialog, even from execute: a confirmation for a project which needs
    upgrading, or an error for one which can't be opened.
    """
    action_id = "project.open_recent"
    action_name = _("Open Recent Project")
    action_parameters = [
        UIWindow.ActionStringProperty("project_reference_uuid")
    ]

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        application = typing.cast(Application, context.application)
        project_reference_uuid_str = self.get_string_property(context, "project_reference_uuid")
        # open the project reference in the profile with the given uuid, and do nothing if there is none.
        project_reference = _find_project_reference(application.profile, project_reference_uuid_str)
        if project_reference:
            application.open_project_reference(project_reference)
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class NewProjectAction(UIWindow.Action):
    """Action for creating a new project.

    Calling invoke will cause a UI window to appear prompting the name of the new project which calls execute with the name provided.
    Calling execute uses the stored name to get the application to create a new project.
    If the window is provided in the action context, it will be closed before the new project is created.
    """
    action_id = "project.new_project"
    action_name = _("New Project...")
    check_project_name_is_available = FileStorageSystem.check_file_project_name_is_available  # The FileProjectStorageSystem is used as the default project storage system

    @staticmethod
    def get_project_base_name(directory: str) -> str:
        """Get a default project base name using the current datetime.

        If a project already exists with that name in the directory then try appending an index to the name until a unique name is found.
        The max index checked is 999, so in that case the project name will not be unique.
        """
        project_base_name = _("Nion Swift Project") + " " + datetime.datetime.now().strftime("%Y%m%d")
        project_base_index_str = ""
        for i in range(1, 1000):
            name_available_result = NewProjectAction.check_project_name_is_available(project_base_name + project_base_index_str, directory)
            if name_available_result.success:
                break
            project_base_index_str = f" ({str(i)})"

        return project_base_name + project_base_index_str

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        application = typing.cast(Application, context.application)
        window = context.window
        with application.prevent_close():
            if window is not None:
                window.request_close()
            project_name = self.get_string_property(context, "name")
            directory = self.get_string_property(context, "directory")
            assert project_name is not None
            assert directory is not None
            application.create_project_reference(pathlib.Path(directory), project_name)
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)

    def invoke(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        context = typing.cast(DocumentController.DocumentController.ActionContext, context)
        application = typing.cast(Application, context.application)
        directory = application.ui.get_persistent_string("project_directory", application.ui.get_document_location())
        project_title = self.get_project_base_name(directory)

        def handle_create_clicked(new_name: str, new_directory: str) -> None:
            self.set_string_property(context, "name", new_name)
            self.set_string_property(context, "directory", new_directory)
            context.application.execute_action(self.action_id, context, invoked_from=UIWindow.ActionOrigin.DIALOG, invoked_from_id="new_project")

        def create_dialog() -> UIWindow.Window:
            return NameProjectDialog(application.ui, application, directory, project_name=project_title,
                                     accept_fn=handle_create_clicked, dialog_name="New Project", choose_directory_visible=True,
                                     check_name_available_fn=NewProjectAction.check_project_name_is_available, parent_window=context.window).window

        (context.window or application).show_dialog(NameProjectDialog, create_dialog)

        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class OpenProjectAction(UIWindow.Action):
    action_id = "project.open_project_dialog"
    action_name = _("Open Project...")

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        raise NotImplementedError()

    def invoke(self, context_: UIWindow.ActionContext) -> UIWindow.ActionResult:
        context = typing.cast(DocumentController.DocumentController.ActionContext, context_)
        application = typing.cast(Application, context.application)
        application.show_open_project_dialog()
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class ChooseProjectAction(UIWindow.Action):
    action_id = "project.choose_project"
    action_name = _("Choose Project...")

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        raise NotImplementedError()

    def invoke(self, context_: UIWindow.ActionContext) -> UIWindow.ActionResult:
        context = typing.cast(DocumentController.DocumentController.ActionContext, context_)
        application = typing.cast(Application, context.application)
        application.show_choose_project_dialog()
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class RenameProjectAction(UIWindow.Action):
    """Rename a project.

    If the action parameter project_reference_uuid is set then it will be used instead of using the current project.
    Calling invoke will cause a UI window to appear prompting to rename the project which calls execute with the name provided.
    Calling execute uses the stored name to get the application to rename the project.
    """
    action_id = "project.rename_project"
    action_name = _("Rename Project...")
    action_parameters = [
        UIWindow.ActionStringProperty("name"),
        UIWindow.ActionStringProperty("project_reference_uuid")
    ]
    # The FileProjectStorageSystem is used as the default project storage system
    check_project_name_is_available = FileStorageSystem.check_file_project_name_is_available

    def __get_project_reference(self, context: UIWindow.ActionContext, application: Application) -> tuple[Profile.ProjectReference | None, str]:
        project_uuid_str = self.get_string_property(context, "project_reference_uuid")

        try:
            if not project_uuid_str:
                # If the project reference is not set then use the current project reference
                project_uuid: uuid.UUID | None = application.profile.last_project_reference
            else:
                project_uuid = uuid.UUID(project_uuid_str)

            project_reference = application.profile.get_project_reference(project_uuid) if project_uuid is not None else None
        except ValueError:
            return None, _("Unable to rename project.\nInvalid project reference UUID.")

        error_message = ""
        if project_reference is None:
            error_message = _("Unable to rename project.\nNo project reference could be found.")
        elif not isinstance(project_reference, Profile.IndexProjectReference):
            error_message = _("Unable to rename project.\nProject does not support renaming.")
        elif not project_reference.path.is_file():
            error_message = _("Unable to rename project.\nProject reference has no project file.")
        elif not project_reference.path.parent.is_dir():
            error_message = _("Unable to rename project.\nInvalid directory.")
        return project_reference, error_message

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        application = typing.cast(Application, context.application)
        project_name = self.get_string_property(context, "name")
        project_reference, error_message = self.__get_project_reference(context, application)

        if error_message:
            application.show_ok_dialog(_("Rename Project Error"), message=error_message)
            return UIWindow.ActionResult(UIWindow.ActionStatus.CANCELLED)
        assert isinstance(project_reference, Profile.IndexProjectReference)

        # renaming a project to its current name does nothing.
        if project_name == project_reference.path.stem:
            return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)

        # Verify the project name here in case execute is called directly
        is_valid, errors = NameProjectViewModel.verify_project_name(
            project_name, project_reference.path.parent.as_posix(),
            application.profile, RenameProjectAction.check_project_name_is_available
        )
        if not is_valid:
            application.show_ok_dialog(
                _("Rename Project Error"),
                message=_("Unable to rename project.\nInvalid project name.\n") + '\n'.join(typing.cast(typing.Sequence[str], errors)),
            )
            return UIWindow.ActionResult(UIWindow.ActionStatus.CANCELLED)

        application.rename_project(project_reference, project_name)
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)

    def invoke(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        application = typing.cast(Application, context.application)

        project_reference, error_message = self.__get_project_reference(context, application)

        if error_message:
            application.show_ok_dialog(_("Rename Project Error"), message=error_message)
            return UIWindow.ActionResult(UIWindow.ActionStatus.CANCELLED)
        assert isinstance(project_reference, Profile.IndexProjectReference)

        def handle_rename_clicked(new_name: str, _: str) -> None:
            self.set_string_property(context, "name", new_name)
            context.application.execute_action(self.action_id, context, invoked_from=UIWindow.ActionOrigin.DIALOG, invoked_from_id="rename_project")

        directory = project_reference.path.parent.as_posix()

        def create_dialog() -> UIWindow.Window:
            return NameProjectDialog(application.ui, application, directory, project_name=project_reference.path.stem,
                                     accept_fn=handle_rename_clicked, dialog_name="Rename Project", choose_directory_visible=False,
                                     check_name_available_fn=RenameProjectAction.check_project_name_is_available, parent_window=context.window,
                                     current_name=project_reference.path.stem).window

        # the key gives each project its own rename dialog.
        (context.window or application).show_dialog(NameProjectDialog, create_dialog, key=project_reference)
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class RevealProjectLocationAction(UIWindow.Action):
    """Action for showing a project's file in the system's file browser.

    The project_reference_uuid parameter is the project reference's uuid as a string; if no project reference in the
    profile has it, the action does nothing.
    """
    action_id = "project.reveal_location"
    action_name = _("Open Project Location")
    action_parameters = [
        UIWindow.ActionStringProperty("project_reference_uuid")
    ]

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        application = typing.cast(Application, context.application)
        project_reference_uuid_str = self.get_string_property(context, "project_reference_uuid")
        project_reference = _find_project_reference(application.profile, project_reference_uuid_str)
        if project_reference:
            ProjectPanel.reveal_project(project_reference)
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class RemoveProjectFromListAction(UIWindow.Action):
    """Action for removing a project from the profile's list of projects, without changing the project's files.

    The project_reference_uuid parameter is the project reference's uuid as a string; if no project reference in the
    profile has it, the action does nothing. The action is cancelled with a warning if the project is loaded.
    """
    action_id = "project.remove_from_list"
    action_name = _("Remove Project from List")
    action_parameters = [
        UIWindow.ActionStringProperty("project_reference_uuid")
    ]

    def execute(self, context: UIWindow.ActionContext) -> UIWindow.ActionResult:
        application = typing.cast(Application, context.application)
        profile = application.profile
        project_reference_uuid_str = self.get_string_property(context, "project_reference_uuid")
        project_reference = _find_project_reference(profile, project_reference_uuid_str)
        # the profile can't remove a loaded project, which the Choose Project window doesn't list.
        if project_reference and project_reference.project_state == "loaded":
            self.report(UIWindow.ReportType.WARNING, _("Unable to remove project from list.\nThe project is open."))
            return UIWindow.ActionResult(UIWindow.ActionStatus.CANCELLED)
        if project_reference:
            profile.remove_project_reference(project_reference)
        return UIWindow.ActionResult(UIWindow.ActionStatus.FINISHED)


class NameProjectViewModel:
    """Represents the NameProjectDialog model."""
    def __init__(self, filename: str, directory: str, profile: Profile.Profile, check_name_available_fn: typing.Callable[[str, str], FileStorageSystem.ProjectNameResult] | None,
                 current_name: str | None = None):
        self.filename = Model.PropertyModel(filename)
        self.project_name_status_label = Model.PropertyModel(str())
        self.accept_button_enabled = Model.PropertyModel(False)
        self.directory = Model.PropertyModel(directory)
        self.profile = profile
        self.check_name_available_fn = check_name_available_fn
        self.current_name = current_name

    @staticmethod
    def verify_project_name(project_name: str, base_directory: str, profile: Profile.Profile,
                            check_name_available_fn: typing.Callable[[str, str], FileStorageSystem.ProjectNameResult] | None = None
                            ) -> tuple[bool, typing.Sequence[str] | None]:
        """Verify that a project name is a valid filename and doesn't already exist."""
        if project_name == "":
            return False, ["Project name cannot be empty"]
        is_valid, error_messages = Utility.verify_filename_is_legal(project_name)
        if not is_valid and error_messages:
            return is_valid, error_messages

        errors: list[str] = []
        if check_name_available_fn:
            name_available_result = check_name_available_fn(project_name, base_directory)
            errors.extend(name_available_result.error_messages or [])
            if name_available_result.success:
                # Check if an orphaned project reference exists, it would need to be removed manually by the user as there is no way to do that automatically
                project_reference = profile.get_project_reference_by_path(name_available_result.project_path)
                if project_reference is not None:
                    errors.append(_("Project Reference") + f" \"{project_reference.title}\" " + _("already exists, remove it via Choose Project before proceeding"))

        return not errors, errors

    def update_project_status_label(self, project_name: str | None = None, directory: str | None = None) -> None:
        project_name = project_name or self.filename.value or str()
        directory = directory or self.directory.value or str()

        if project_name == self.current_name:
            # renaming a project to its current name does nothing, so the name is not an error.
            is_valid, errors = True, None
        else:
            is_valid, errors = self.verify_project_name(project_name, directory, self.profile, self.check_name_available_fn)

        self.accept_button_enabled.value = is_valid
        if is_valid:  # The name is valid and doesn't already exist.
            self.project_name_status_label.value = str()
        elif errors:  # Display the error messages.
            error_str = "\n".join(errors)
            self.project_name_status_label.value = error_str


class NameProjectDialog(Declarative.WindowHandler):
    def __init__(self, ui: UserInterface.UserInterface, application: Application, directory: str, project_name: str,
                 accept_fn: typing.Callable[[str, str], None], dialog_name: str, choose_directory_visible: bool,
                 check_name_available_fn: typing.Callable[[str, str], FileStorageSystem.ProjectNameResult],
                 parent_window: UIWindow.Window | None, current_name: str | None = None):
        """Declarative Dialog handler for creating/renaming a project.

        accept_fn will receive the name and directory when the confirm button is pressed
        choose_directory_visible will show the choose directory button when set to True.
        dialog_name is the text to show on the confirm button and in the dialog title.
        check_name_available_fn is the ProjectStorageSystem function to check if the project exists.
        It takes the project name and base directory and returns a ProjectNameResult.
        current_name is the name of the project being renamed, which the dialog accepts without a warning.
        """
        super().__init__()
        self.ui = ui
        self.__application = application
        self.viewmodel = NameProjectViewModel(project_name, directory, self.__application.profile, check_name_available_fn, current_name)
        self._project_name_line_edit: UserInterface.LineEditWidget | None = None
        self._accept_button: UserInterface.PushButtonWidget | None = None
        self.accept_fn = accept_fn
        # build the UI
        u = Declarative.DeclarativeUI()
        self.__build_ui(u, choose_directory_visible, dialog_name)

        self.run(self.ui_view, app=self.__application, parent_window=parent_window)

        def update_accept_button(_: str | bool | None) -> None:
            assert self._accept_button is not None
            self._accept_button.enabled = self.viewmodel.accept_button_enabled.value or False
            self._accept_button.tool_tip = self.viewmodel.project_name_status_label.value or str()

        self.__accept_button_enabled_action: Stream.ValueStreamAction[str | bool | None] = Stream.ValueStreamAction(Stream.PropertyChangedEventStream(self.viewmodel.accept_button_enabled, "value"), update_accept_button)
        self.__accept_button_tool_tip_action: Stream.ValueStreamAction[str | bool | None] = Stream.ValueStreamAction(Stream.PropertyChangedEventStream(self.viewmodel.project_name_status_label, "value"), update_accept_button)

        self.viewmodel.update_project_status_label()

        assert self._project_name_line_edit is not None
        self._project_name_line_edit.focused = True
        self._project_name_line_edit.select_all()

    def __build_ui(self, u: Declarative.DeclarativeUI, choose_directory_visible: bool, dialog_name: str) -> None:
        """Build the UI and store it in self.ui_view. This is called from __init__."""
        directory_header = u.create_row(
            u.create_spacing(13),
            u.create_label(text=_("Projects Folder: ")),
            u.create_stretch(),
            u.create_spacing(13)
        )

        show_directory_row = u.create_row(
            u.create_spacing(26),
            u.create_label(text="@binding(viewmodel.directory.value)", min_width=280, size_policy_horizontal='min-expanding', text_alignment_vertical='top'),
            u.create_stretch(),
            u.create_spacing(13)
        )

        choose_directory_row = u.create_row(
            u.create_spacing(26),
            u.create_push_button(text=_("Choose..."), on_clicked="handle_choose_directory"),
            u.create_stretch(),
            u.create_spacing(13), visible=choose_directory_visible
        )

        project_name_header_row = u.create_row(
            u.create_spacing(13),
            u.create_label(text=_("Project Name: ")),
            u.create_stretch(),
            u.create_spacing(13)
        )

        project_name_row = u.create_row(
            u.create_spacing(26),
            u.create_line_edit(name="_project_name_line_edit", text="@binding(viewmodel.filename.value)", width=400,
                               on_text_edited="handle_project_name_changed", on_escape_pressed="handle_cancel", on_return_pressed="handle_accept"),
            u.create_stretch(),
            u.create_spacing(13)
        )

        project_name_status_row = u.create_row(
            u.create_spacing(26),
            u.create_label(text="@binding(viewmodel.project_name_status_label.value)", color="red"),
            u.create_stretch(),
            u.create_spacing(13)
        )
        button_row = u.create_row(u.create_stretch(),
                                  u.create_push_button(text=_("Cancel"), on_clicked="handle_cancel"),
                                  u.create_push_button(name="_accept_button", text=dialog_name, on_clicked="handle_accept"),
                                  spacing=12)

        column = u.create_column(
            u.create_spacing(12),
            directory_header,
            u.create_spacing(8),
            show_directory_row,
            u.create_spacing(8),
            choose_directory_row,
            u.create_spacing(8),
            project_name_header_row,
            u.create_spacing(8),
            project_name_row,
            u.create_spacing(4),
            project_name_status_row,
            u.create_stretch(),
            u.create_spacing(16),
            button_row
        )
        self.ui_view = u.create_window(column, title=dialog_name, margin=12, window_style="tool")

    def handle_project_name_changed(self, _widget: UserInterface.LineEditWidget, text: str) -> None:
        self.viewmodel.update_project_status_label(text)

    def handle_choose_directory(self, _widget: UserInterface.PushButtonWidget) -> None:
        existing_directory, directory = self.ui.get_existing_directory_dialog(_("Choose Project Directory"), self.viewmodel.directory.value or str())
        if existing_directory:
            self.viewmodel.directory.value = existing_directory
            self.ui.set_persistent_string("project_directory", existing_directory)
        self.viewmodel.update_project_status_label()

    def handle_accept(self, widget: UserInterface.Widget) -> bool:
        self.viewmodel.update_project_status_label()
        if self._accept_button and self._accept_button.enabled:
            self.window.request_close()
            self.accept_fn(self.viewmodel.filename.value or "Untitled", self.viewmodel.directory.value or str())
        return True

    def handle_cancel(self, widget: UserInterface.Widget) -> bool:
        self.window.request_close()
        return True

    def close(self) -> None:
        self.__accept_button_enabled_action.close()
        self.__accept_button_enabled_action = typing.cast(typing.Any, None)
        self.__accept_button_tool_tip_action.close()
        self.__accept_button_tool_tip_action = typing.cast(typing.Any, None)
        super().close()


UIWindow.register_action(OpenRecentProjectAction())
UIWindow.register_action(NewProjectAction())
UIWindow.register_action(OpenProjectAction())
UIWindow.register_action(ChooseProjectAction())
UIWindow.register_action(RenameProjectAction())
UIWindow.register_action(RevealProjectLocationAction())
UIWindow.register_action(RemoveProjectFromListAction())

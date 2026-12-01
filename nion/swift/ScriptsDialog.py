from __future__ import annotations

# system imports
import ast
import collections
import contextlib
import copy
import functools
import gettext
import importlib
import locale
import math
import os
import pathlib
import re
import subprocess
import threading
import traceback
import typing
import sys
import urllib.parse
import webbrowser

# third part imports
import numpy.typing

# local libraries
from nion.swift.model import PlugInManager
from nion.swift.model import Profile
from nion.swift.model import Utility
from nion.swift import FacadeQueued
from nion.swift import Panel
from nion.ui import CanvasItem
from nion.ui import Declarative
from nion.ui import Dialog
from nion.ui import UserInterface
from nion.ui import Widgets
from nion.utils import Converter
from nion.utils import Model
from nion.utils import Selection
from nion.utils import Geometry
from nion.utils import Registry

if typing.TYPE_CHECKING:
    from nion.swift import DocumentController
    from nion.swift import Facade
    from nion.ui import DrawingContext
    from nion.ui import UserInterface

_NDArray = numpy.typing.NDArray[typing.Any]

_ = gettext.gettext

NO_DESCRIPTION_AVAILABLE_TEXT = _("*No description available*.")


def pose_get_string_message_box(ui: UserInterface.UserInterface, message_column: UserInterface.BoxWidget, caption: str,
                                text: str, accepted_fn: typing.Callable[[str], None],
                                rejected_fn: typing.Optional[typing.Callable[[], None]] = None,
                                accepted_text: typing.Optional[str] = None,
                                rejected_text: typing.Optional[str] = None) -> UserInterface.BoxWidget:
    if accepted_text is None:
        accepted_text = _("OK")
    if rejected_text is None:
        rejected_text = _("Cancel")
    message_box_widget = ui.create_column_widget()  # properties={"stylesheet": "background: #FFD"}
    caption_row = ui.create_row_widget()
    caption_row.add_spacing(12)
    caption_row.add(ui.create_label_widget(caption))
    caption_row.add_stretch()
    inside_row = ui.create_row_widget()

    def reject_button_clicked() -> typing.Any:
        if callable(rejected_fn):
            rejected_fn()
        return False

    def accept_button_clicked() -> typing.Any:
        accepted_fn(string_edit_widget.text or str())
        return False

    string_edit_widget = ui.create_line_edit_widget()
    string_edit_widget.text = text
    string_edit_widget.on_return_pressed = accept_button_clicked
    string_edit_widget.on_escape_pressed = reject_button_clicked
    reject_button = ui.create_push_button_widget(rejected_text)
    reject_button.on_clicked = reject_button_clicked
    accepted_button = ui.create_push_button_widget(accepted_text)
    accepted_button.on_clicked = accept_button_clicked
    inside_row.add_spacing(12)
    inside_row.add(string_edit_widget)
    inside_row.add_spacing(12)
    inside_row.add(reject_button)
    inside_row.add_spacing(12)
    inside_row.add(accepted_button)
    inside_row.add_stretch()
    message_box_widget.add_spacing(6)
    message_box_widget.add(caption_row)
    message_box_widget.add_spacing(4)
    message_box_widget.add(inside_row)
    message_box_widget.add_spacing(4)
    message_column.add(message_box_widget)
    string_edit_widget.select_all()
    string_edit_widget.focused = True
    return message_box_widget


def pose_confirmation_message_box(ui: UserInterface.UserInterface, message_column: UserInterface.BoxWidget,
                                  caption: str, accepted_fn: typing.Callable[[], None],
                                  rejected_fn: typing.Optional[typing.Callable[[], None]] = None,
                                  accepted_text: typing.Optional[str] = None,
                                  rejected_text: typing.Optional[str] = None,
                                  display_rejected: bool = True) -> UserInterface.BoxWidget:
    if accepted_text is None:
        accepted_text = _("OK")
    if rejected_text is None:
        rejected_text = _("Cancel")
    message_box_widget = ui.create_column_widget()  # properties={"stylesheet": "background: #FFD"}

    def reject_button_clicked() -> typing.Any:
        if rejected_fn:
            rejected_fn()
        return False

    def accept_button_clicked() -> typing.Any:
        accepted_fn()
        return False

    reject_button = ui.create_push_button_widget(rejected_text)
    reject_button.on_clicked = reject_button_clicked
    accepted_button = ui.create_push_button_widget(accepted_text)
    accepted_button.on_clicked = accept_button_clicked
    caption_row = ui.create_row_widget()
    caption_row.add_spacing(12)
    caption_row.add(ui.create_label_widget(caption))
    if display_rejected:
        caption_row.add_spacing(12)
        caption_row.add(reject_button)
    caption_row.add_spacing(12)
    caption_row.add(accepted_button)
    caption_row.add_stretch()
    message_box_widget.add_spacing(6)
    message_box_widget.add(caption_row)
    message_box_widget.add_spacing(4)
    message_column.add(message_box_widget)
    return message_box_widget


class ScriptListItem:
    def __init__(self, full_path: str, indent: int = 0, indent_level: int = 0, show_dirname: bool = True) -> None:
        self.__full_path = os.path.abspath(full_path)
        self._exists = False
        self.indent = indent
        self.indent_level = indent_level
        self.show_dirname = show_dirname
        self.script_item: typing.Optional[Profile.ScriptItem] = None

    @property
    def full_path(self) -> str:
        return self.__full_path

    @property
    def basename(self) -> str:
        return os.path.basename(self.full_path)

    @property
    def dirname(self) -> str:
        return os.path.dirname(self.full_path)

    @property
    def exists(self) -> bool:
        return self._exists

    def check_existence(self) -> bool:
        self._exists = os.path.exists(self.full_path)
        return self._exists

    # Used by "sort"
    def __lt__(self, other: typing.Any) -> bool:
        if isinstance(other, FolderListItem):
            return False
        if isinstance(other, ScriptListItem):
            return locale.strxfrm(self.basename.casefold()) < locale.strxfrm(other.basename.casefold())
        return NotImplemented


class FolderListItem(ScriptListItem):

    def __init__(self, full_path: str, content: typing.Optional[typing.List[ScriptListItem]] = None, indent: int = 0,
                 indent_level: int = 0, show_dirname: bool = True):
        super().__init__(full_path, indent=indent, indent_level=indent_level, show_dirname=show_dirname)
        self.__content = content if content is not None else list()
        self.folder_closed = True
        # a folder in a filtered list shows its matching scripts whether closed or not.
        self.is_filtered = False

    @property
    def content(self) -> typing.List[ScriptListItem]:
        return self.__content

    def update_content_from_file_system(self, filter_pattern: typing.Optional[str] = None) -> None:
        if os.path.isdir(self.full_path):
            dirlist = os.listdir(self.full_path)
            filtered_items = list()
            for item in dirlist:
                if filter_pattern is None or re.search(filter_pattern, item):
                    indent_level = self.indent_level + 1
                    filtered_items.append(ScriptListItem(os.path.join(self.full_path, item), indent=indent_level * 20,
                                                         indent_level=indent_level, show_dirname=False))
            self.__content = filtered_items

    # Used by "sort"
    def __lt__(self, other: typing.Any) -> bool:
        if isinstance(other, FolderListItem):
            return locale.strxfrm(self.basename.casefold()) < locale.strxfrm(other.basename.casefold())
        if isinstance(other, ScriptListItem):
            return True
        return NotImplemented


class ScriptTextCache:
    """The case-folded text of script files, read again only when a file's modification time changes."""

    def __init__(self) -> None:
        self.__texts: dict[str, tuple[float, str]] = dict()

    def get_text(self, full_path: str) -> str:
        """Return the case-folded text of the script file at the full path, or an empty string if it cannot be read."""
        try:
            modified_time = os.path.getmtime(full_path)
            cached = self.__texts.get(full_path)
            if cached and cached[0] == modified_time:
                return cached[1]
            with open(full_path, encoding="utf-8", errors="replace") as f:
                text = f.read().casefold()
        except OSError:
            # a missing or unreadable script can still match by its name, and the list already marks a missing one.
            self.__texts.pop(full_path, None)
            return str()
        self.__texts[full_path] = (modified_time, text)
        return text

    def retain(self, full_paths: typing.AbstractSet[str]) -> None:
        """Forget the text of each script not in the full paths, so the cache holds only the scripts in the list."""
        for full_path in set(self.__texts) - full_paths:
            del self.__texts[full_path]


def _script_matches_filter(item: ScriptListItem, filter_text: str, script_text_cache: ScriptTextCache) -> bool:
    """Return whether the name or the contents of the script contain the filter text, ignoring case."""
    filter_text = filter_text.casefold()
    return filter_text in item.basename.casefold() or filter_text in script_text_cache.get_text(item.full_path)


def _build_sorted_scripts_list(scripts_list: typing.Sequence[typing.Any],
                               matches_fn: typing.Callable[[ScriptListItem], bool] | None = None) -> typing.Sequence[ScriptListItem]:
    """Return the items to display for the top-level items in the scripts list, each folder followed by its shown scripts.

    Given a matches_fn, only the matching scripts are shown, along with each folder that contains a matching script.
    Each folder's is_filtered is set to whether a matches_fn is given, so that the folder draws as open and its open
    state cannot be toggled while filtered.
    """
    set_items: list[ScriptListItem] = []
    for item in sorted(scripts_list):
        if isinstance(item, FolderListItem):
            item.is_filtered = matches_fn is not None
            if matches_fn:
                content_items = [content_item for content_item in sorted(item.content) if matches_fn(content_item)]
                if content_items:
                    set_items.append(item)
                    set_items.extend(content_items)
            else:
                set_items.append(item)
                if not item.folder_closed:
                    set_items.extend(sorted(item.content))
        elif not matches_fn or matches_fn(item):
            set_items.append(item)
    return set_items


def open_location(location: str) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(location)])
    elif sys.platform == 'win32':
        subprocess.run(['explorer', str(location)])
    elif sys.platform == 'linux':
        subprocess.check_call(['xdg-open', '--', str(location)])


class ScriptListCanvasItemDelegate(Widgets.ListCanvasItemDelegate):

    def __init__(self, ui: UserInterface.UserInterface, document_controller: DocumentController.DocumentController,
                 update_list_fn: typing.Callable[[], typing.Any]) -> None:
        super().__init__()
        self.__ui = ui
        self.__document_controller = document_controller
        self.__update_list_fn = update_list_fn

    @staticmethod
    def _closed_folder_icon_strings() -> typing.Tuple[str, str]:
        if sys.platform == "win32":
            triangle = "\N{BLACK MEDIUM RIGHT-POINTING TRIANGLE CENTRED} "
        else:
            triangle = "\N{BLACK RIGHT-POINTING TRIANGLE} "
        return triangle, "\N{FILE FOLDER} "

    @staticmethod
    def _open_folder_icon_strings() -> typing.Tuple[str, str]:
        if sys.platform == "win32":
            triangle = "\N{BLACK MEDIUM DOWN-POINTING TRIANGLE CENTRED} "
        else:
            triangle = "\N{BLACK DOWN-POINTING TRIANGLE} "
        return triangle, "\N{OPEN FILE FOLDER} "

    @staticmethod
    def _file_icon_string() -> str:
        return "\N{PAGE FACING UP} "

    @staticmethod
    def _major_font_size() -> str:
        return "12px"

    @staticmethod
    def _minor_font_size() -> str:
        return "10px"

    @staticmethod
    def _major_font_color() -> str:
        return "#000"

    @staticmethod
    def _minor_font_color() -> str:
        return "#888"

    def mouse_pressed_in_item(self, mouse_index: int, pos: Geometry.IntPoint, modifiers: UserInterface.KeyboardModifiers) -> bool:
        display_item = self.items[mouse_index]
        width = self.__ui.get_font_metrics(self._major_font_size(), self._closed_folder_icon_strings()[0]).width
        if isinstance(display_item, FolderListItem) and not display_item.is_filtered and display_item.indent - 4 < pos.x < display_item.indent + width + 2:
            display_item.folder_closed = not display_item.folder_closed
            if display_item.script_item:
                display_item.script_item.is_closed = not display_item.script_item.is_closed
            self.__update_list_fn()
            return True
        return False

    def context_menu_event(self, index: typing.Optional[int], x: int, y: int, gx: int, gy: int) -> bool:
        if index is not None:
            display_item = self.items[index]
            menu = self.__document_controller.create_context_menu()
            if isinstance(display_item, FolderListItem):
                menu.add_menu_item(_("Open Folder"), functools.partial(open_location, display_item.full_path))
            elif isinstance(display_item, ScriptListItem):
                menu = self.__document_controller.create_context_menu()
                menu.add_menu_item(_("Open Containing Folder"), functools.partial(open_location, display_item.dirname))
            menu.popup(gx, gy)
            return True
        return False

    def __calculate_indent(self, display_item: typing.Any) -> int:
        # An item that can cause an indent_level > 0 is always an open folder
        triangle_string, icon_string = self._open_folder_icon_strings()
        return round(4 + float(self.__ui.get_font_metrics(self._major_font_size(), triangle_string + icon_string).width * display_item.indent_level))

    def paint_item(self, drawing_context: DrawingContext.DrawingContext, display_item: typing.Any, rect: Geometry.IntRect, is_selected: bool) -> None:
        if isinstance(display_item, FolderListItem):
            if display_item.folder_closed and not display_item.is_filtered:
                triangle_string, icon_string = self._closed_folder_icon_strings()
            else:
                triangle_string, icon_string = self._open_folder_icon_strings()
        else:
            triangle_string = str()
            icon_string = self._file_icon_string()

        icon_offset = self.__ui.get_font_metrics(self._major_font_size(), self._closed_folder_icon_strings()[0]).width
        icon_width = self.__ui.get_font_metrics(self._major_font_size(), icon_string).width

        if isinstance(display_item, ScriptListItem):
            with drawing_context.saver():

                drawing_context.fill_style = self._major_font_color()
                drawing_context.font = self._major_font_size()
                drawing_context.text_align = "left"
                drawing_context.text_baseline = "bottom"
                name_string = display_item.basename
                display_item.indent = self.__calculate_indent(display_item)
                drawing_context.fill_text(triangle_string, rect[0][1] + display_item.indent, rect[0][0] + 20 - 4)
                drawing_context.fill_text(icon_string + name_string, rect[0][1] + display_item.indent + icon_offset, rect[0][0] + 20 - 4)
                drawing_context.fill_style = self._minor_font_color()
                drawing_context.font = self._minor_font_color()
                name_width = self.__ui.get_font_metrics(self._major_font_size(), name_string).width
                if display_item.exists is not None and not display_item.exists:
                    type_str = "Folder" if type(display_item) is FolderListItem else "File"
                    drawing_context.fill_text(f"({type_str} not found: {display_item.full_path})",
                                              rect[0][1] + 4 + display_item.indent + 4 + icon_offset + icon_width + name_width,
                                              rect[0][0] + 20 - 4)
                elif display_item.show_dirname:
                    drawing_context.fill_text(f"({display_item.dirname})",
                                              rect[0][1] + 4 + display_item.indent + 4 + icon_offset + icon_width + name_width,
                                              rect[0][0] + 20 - 4)


class ScriptCancelException(Exception):
    pass


class InteractiveScriptAPIBroker:
    """The api_broker passed to the script_main function of an interactive script.

    The API it returns runs each call on the main thread, since the script runs on its own thread. Given a queued call
    interruption, a call made or waiting while it is interrupted stops waiting and raises its exception; the call itself
    still runs later on the main thread.
    """

    # the queued call interruption is a FacadeQueued.QueuedCallInterruption, which is typed Any since FacadeQueued is not type checked.
    def __init__(self, interactive_session: Facade.InteractiveSession, queued_call_interruption: typing.Any = None) -> None:
        self.__interactive_session = interactive_session
        self.__queued_call_interruption = queued_call_interruption

    def get_interactive(self, version: str | None = None) -> Facade.InteractiveSession:
        actual_version = "1.0.0"
        if Utility.compare_versions(version or str(), actual_version) > 0:
            raise NotImplementedError("API requested version %s is greater than %s." % (version, actual_version))
        return self.__interactive_session

    def get_api(self, version: str, ui_version: str | None = None) -> Facade.API_1:
        ui_version = ui_version if ui_version else "~1.0"
        api = PlugInManager.api_broker_fn(version, ui_version)
        queued_api = FacadeQueued.API(api, None)  # type: ignore
        if self.__queued_call_interruption is not None:
            queued_api._queue_task = FacadeQueued.InterruptibleQueueTask(api.queue_task, self.__queued_call_interruption)  # type: ignore
        else:
            queued_api._queue_task = api.queue_task
        # the queued API proxies the public members of the API onto the main thread, so it presents the API interface.
        # members which are not public yet, such as computations and their registration, are not proxied. neither are
        # the type declarations nested in the API, such as MenuItemReference. the proxies are not instances of the
        # Facade classes, so an isinstance check against a Facade class is False for them.
        return typing.cast("Facade.API_1", queued_api)

    def get_ui(self, version: str) -> Declarative.DeclarativeUI:
        actual_version = "1.0.0"
        if Utility.compare_versions(version, actual_version) > 0:
            raise NotImplementedError("API requested version %s is greater than %s." % (version, actual_version))
        return Declarative.DeclarativeUI()


def _format_print_text(values: typing.Sequence[object], sep: str | None, end: str | None) -> str:
    """Return the text the built-in print writes for the values, with its sep and end arguments."""
    return (" " if sep is None else sep).join(str(value) for value in values) + ("\n" if end is None else end)


class RunScriptDialog(Dialog.ActionDialog):
    """A modeless dialog to run a single script, displaying its output and any prompts it makes."""

    def __init__(self, document_controller: "DocumentController.DocumentController"):
        ui = document_controller.ui
        super().__init__(ui, _("Scripts"), parent_window=document_controller)

        self.ui = ui
        self.document_controller = document_controller

        app = typing.cast(typing.Any, self.document_controller.app)  # trick typing
        self.__profile: typing.Optional[Profile.Profile] = app.profile if app else None

        self.script_filter_pattern = "(?<!__init__)\\.py$"

        # the text the scripts in the list must contain, in their names or contents.
        self.__script_filter_text = str()
        self.__script_text_cache = ScriptTextCache()

        self.__cancelled = False

        self.__thread: typing.Optional[threading.Thread] = None

        # where the output of the most recent run goes. confined to the main thread.
        self.__output_redirection: Utility.OutputRedirection | None = None

        # closing the dialog interrupts the API calls of its scripts until the script thread ends, so that a call
        # waiting for the main thread, which waits for the script thread, stops waiting.
        self.__queued_call_interruption = FacadeQueued.QueuedCallInterruption(lambda: ScriptCancelException(_("The Run Script dialog was closed.")))  # type: ignore

        properties = dict()
        properties["min-height"] = 180
        properties["min-width"] = 540

        self.__output_widget = self.ui.create_text_edit_widget(properties)
        self.__output_widget.widget_id = "output"
        self.__output_widget.set_text_font(Panel.Panel.get_monospace_text_font())
        self.__output_widget.set_line_height_proportional(Panel.Panel.get_monospace_proportional_line_height())

        self.__message_column = ui.create_column_widget()

        self.__message_column.add(self.__make_cancel_row())

        # load the list of script items
        items = []
        if self.__profile:
            for script_item in self.__profile.script_items:
                if isinstance(script_item, Profile.FileScriptItem):
                    script_list_item = ScriptListItem(str(script_item.path))
                    script_list_item.script_item = script_item
                    items.append(script_list_item)
                elif isinstance(script_item, Profile.FolderScriptItem):
                    folder_list_item = FolderListItem(str(script_item.folder_path))
                    folder_list_item.script_item = script_item
                    folder_list_item.folder_closed = script_item.is_closed
                    items.append(folder_list_item)

        # the folders and scripts in the profile, including those the filter hides.
        self.__script_list_items: list[ScriptListItem] = list(items)

        self.__new_path_entries = []

        for item in items:
            if isinstance(item, FolderListItem):
                full_path = item.full_path
                self.__new_path_entries.append(full_path)
                if full_path not in sys.path:
                    sys.path.append(full_path)

        def update_script_description() -> None:
            indexes = self.scripts_list_widget.selected_items
            if len(indexes) == 1:
                script_item = self.scripts_list_widget.items[list(indexes)[0]]
                # Use "type" instead of "isinstance" to exclude subclasses from matching
                if type(script_item) is ScriptListItem:
                    script_path = pathlib.Path(script_item.full_path)
                    script_ast = None
                    if script_path.exists():
                        try:
                            with open(script_path) as f:
                                script = f.read()

                            script_ast = ast.parse(script, script_path.stem, 'exec')
                        except Exception as e:
                            pass
                        docstring = ast.get_docstring(script_ast) if script_ast else None
                        if docstring:
                            text_browser_widget.markdown = docstring
                        else:
                            text_browser_widget.markdown = NO_DESCRIPTION_AVAILABLE_TEXT
            elif not indexes:
                text_browser_widget.markdown = NO_DESCRIPTION_AVAILABLE_TEXT

        def selected_changed(indexes: typing.AbstractSet[int]) -> None:
            run_button_widget.enabled = len(indexes) == 1
            update_script_description()

        def add_clicked() -> None:
            assert self.__profile
            add_dir = self.ui.get_persistent_string("import_directory", "")
            file_paths, filter_str, directory = self.get_file_paths_dialog(_("Add Scripts"), add_dir, "Python Files (*.py)", "Python Files (*.py)")
            if len(file_paths) > 0:
                self.ui.set_persistent_string("import_directory", directory)
                items = list(self.__script_list_items)
                for file_path_str in file_paths:
                    script_item = Profile.FileScriptItem(pathlib.Path(file_path_str))
                    self.__profile.append_script_item(script_item)
                    script_list_item = ScriptListItem(file_path_str)
                    script_list_item.script_item = script_item
                    items.append(script_list_item)
                self.update_scripts_list(items)

        def add_folder_clicked() -> None:
            assert self.__profile
            add_dir = self.ui.get_persistent_string("import_directory", "")
            existing_directory, directory = self.ui.get_existing_directory_dialog(_("Add Scripts Folder"), add_dir)
            if existing_directory:
                folder_list_item = FolderListItem(existing_directory)
                folder_list_item.update_content_from_file_system(filter_pattern=self.script_filter_pattern)
                full_path = folder_list_item.full_path
                if full_path not in sys.path:
                    sys.path.append(full_path)
                    self.__new_path_entries.append(full_path)
                items = list(self.__script_list_items)
                script_item = Profile.FolderScriptItem(pathlib.Path(existing_directory))
                self.__profile.append_script_item(script_item)
                folder_list_item.script_item = script_item
                items.append(folder_list_item)
                self.update_scripts_list(items)
            else:
                self.rebuild_scripts_list()

        def remove_clicked() -> None:
            assert self.__profile
            displayed_items = self.scripts_list_widget.items
            removed_items = [displayed_items[i] for i in self.scripts_list_widget.selected_items]
            new_items = []
            for item in self.__script_list_items:
                if item not in removed_items:
                    new_items.append(item)
                elif item.script_item:
                    # removing a script from the list cannot be undone, so the undelete log is not kept.
                    self.__profile.remove_script_item(item.script_item).close()
            self.update_scripts_list(new_items)

        def run_clicked() -> None:
            indexes = self.scripts_list_widget.selected_items
            if len(indexes) == 1:
                script_item = self.scripts_list_widget.items[list(indexes)[0]]
                script_item.check_existence()
                # Use "type" instead of "isinstance" to exclude subclasses from matching
                if type(script_item) is ScriptListItem and script_item.exists:
                    script_path = script_item.full_path
                    self.run_script(script_path)

        def item_selected(index: int) -> bool:
            run_clicked()
            return True

        def handle_anchor_clicked(anchor: str) -> bool:
            o = urllib.parse.urlparse(anchor)
            if o.scheme in ("http", "https"):
                webbrowser.open(anchor)
                return True
            return False

        self.scripts_list_widget = Widgets.ListWidget(ui, ScriptListCanvasItemDelegate(ui, document_controller,
                                                                                       self.rebuild_scripts_list),
                                                      items=items, selection_style=Selection.Style.single_or_none,
                                                      border_color="#888",
                                                      properties={"min-height": 200, "min-width": 560,
                                                                  "size-policy-vertical": "expanding"})
        self.scripts_list_widget.on_selection_changed = selected_changed
        self.scripts_list_widget.on_item_selected = item_selected
        self.rebuild_scripts_list()

        def handle_filter_text_edited(text: str) -> None:
            self.__set_script_filter_text(text)

        # the list is filtered as the user types. a line edit widget offers only a direct callback for text edits, and
        # the dialog is its only client.
        filter_widget = ui.create_line_edit_widget()
        filter_widget.widget_id = "filter"
        filter_widget.placeholder_text = _("Search script names and contents")
        filter_widget.clear_button_enabled = True
        filter_widget.on_text_edited = handle_filter_text_edited

        filter_row = ui.create_row_widget()
        filter_row.add_spacing(8)
        filter_row.add(filter_widget)
        filter_row.add_spacing(8)

        add_button_widget = ui.create_push_button_widget(_("Add..."))
        add_button_widget.on_clicked = add_clicked

        add_folder_button_widget = ui.create_push_button_widget(_("Add Folder..."))
        add_folder_button_widget.on_clicked = add_folder_clicked

        remove_button_widget = ui.create_push_button_widget(_("Remove"))
        remove_button_widget.widget_id = "remove"
        remove_button_widget.on_clicked = remove_clicked

        run_button_widget = ui.create_push_button_widget(_("Run"))
        run_button_widget.on_clicked = run_clicked
        run_button_widget.enabled = False

        list_widget_row = ui.create_row_widget()
        list_widget_row.add_spacing(8)
        list_widget_row.add(self.scripts_list_widget)
        list_widget_row.add_spacing(8)

        text_browser_widget = ui.create_text_browser_widget()
        text_browser_widget.markdown = NO_DESCRIPTION_AVAILABLE_TEXT
        text_browser_widget.on_anchor_clicked = handle_anchor_clicked

        description_row = ui.create_row_widget(properties={"height": 110})
        description_row.add_spacing(8)
        description_row.add(text_browser_widget)
        description_row.add_spacing(8)

        close_button_widget = ui.create_push_button_widget(_("Close"))
        close_button_widget.on_clicked = self.request_close

        button_row = ui.create_row_widget()
        button_row.add_spacing(12)
        button_row.add(add_button_widget)
        button_row.add_spacing(4)
        button_row.add(add_folder_button_widget)
        button_row.add_spacing(4)
        button_row.add(remove_button_widget)
        button_row.add_stretch()
        button_row.add(run_button_widget)
        button_row.add_spacing(12)

        select_column = ui.create_column_widget()
        select_column.add_spacing(8)
        select_column.add(filter_row)
        select_column.add_spacing(8)
        select_column.add(list_widget_row)
        select_column.add_spacing(8)
        select_column.add(description_row)
        select_column.add_spacing(8)
        select_column.add(button_row)
        select_column.add_spacing(8)

        run_column = ui.create_column_widget()
        run_column.add(self.__output_widget)
        run_column.add_spacing(6)
        run_column.add(self.__message_column)

        self.__stack = ui.create_stack_widget()

        self.__stack.add(select_column)
        self.__stack.add(run_column)

        self.content.add(self.__stack)

        self.__lock = threading.RLock()

        # the events awaited by the script's threads, such as for a prompt or a shown array, and whether the dialog has
        # closed. both change under the lock.
        self.__sync_events: typing.Set[threading.Event] = set()
        self.__is_closed = False

        self.__q: typing.Deque[typing.Callable[[], None]] = collections.deque()
        self.__output_queue: typing.Deque[str] = collections.deque()

        # a line ended by print is broken only when more output follows, so the output does not end in an empty line.
        # confined to the main thread.
        self.__output_line_ended = False

    def close(self) -> None:
        # the redirection ends before the dialog closes, since output written in the redirection after the close would
        # go through the closed dialog's print to sys.stdout, and from there back into the redirection.
        if self.__output_redirection:
            self.__output_redirection.end()
        with self.__lock:
            self.__is_closed = True
            sync_events = list(self.__sync_events)
        for sync_event in sync_events:
            sync_event.set()
        self.__queued_call_interruption.interrupt()
        if self.__thread:
            self.__thread.join()
        self.__queued_call_interruption.reset()
        self.document_controller.clear_task("ui_" + str(id(self)))
        self.document_controller.clear_task("run_" + str(id(self)))
        self.document_controller.clear_task("show_" + str(id(self)))
        self.document_controller.clear_task("print_" + str(id(self)))
        self.document_controller.clear_task("scroll_" + str(id(self)))
        super().close()

    @property
    def cancelled(self) -> bool:
        return self.__cancelled

    def update_scripts_list(self, new_scripts_list: typing.Sequence[typing.Any]) -> None:
        self.__script_list_items = [item for item in new_scripts_list if item.indent_level == 0]
        for item in self.__script_list_items:
            if isinstance(item, FolderListItem):
                item.update_content_from_file_system(filter_pattern=self.script_filter_pattern)
        # with filter text, only the scripts whose names or contents contain it are shown. the cache keeps the text of
        # only the scripts in the list, so it does not grow as scripts are removed or deleted.
        matches_fn: typing.Callable[[ScriptListItem], bool] | None = None
        if self.__script_filter_text:
            matches_fn = functools.partial(_script_matches_filter, filter_text=self.__script_filter_text,
                                           script_text_cache=self.__script_text_cache)
            listed_paths = {item.full_path for item in self.__script_list_items}
            for item in self.__script_list_items:
                if isinstance(item, FolderListItem):
                    listed_paths.update(content_item.full_path for content_item in item.content)
            self.__script_text_cache.retain(listed_paths)
        items = _build_sorted_scripts_list(self.__script_list_items, matches_fn)
        for item in items:
            item.check_existence()
        self.scripts_list_widget.items = items

    def rebuild_scripts_list(self) -> None:
        self.update_scripts_list(self.__script_list_items)

    def __set_script_filter_text(self, text: str) -> None:
        # show only the scripts whose names or contents contain the text, ignoring case, or all for empty text.
        # the selection follows the selected item to its new index, scrolled into view, or clears if the filter hides it.
        selected_key = None
        selected_indexes = self.scripts_list_widget.selected_items
        if len(selected_indexes) == 1:
            selected_item = self.scripts_list_widget.items[list(selected_indexes)[0]]
            selected_key = (type(selected_item), selected_item.full_path)
        self.__script_filter_text = text
        self.rebuild_scripts_list()
        items = self.scripts_list_widget.items
        if (new_index := next((i for i, item in enumerate(items) if (type(item), item.full_path) == selected_key), None)) is not None:
            self.scripts_list_widget.set_selected_index(new_index)
        else:
            self.scripts_list_widget.current_index = None
            # the list widget drops a selected index past the end of its new items without a selection changed event,
            # so the description and the Run button are updated for the empty selection here.
            if callable(on_selection_changed := self.scripts_list_widget.on_selection_changed):
                on_selection_changed(self.scripts_list_widget.selected_items)

    def __make_cancel_row(self) -> UserInterface.BoxWidget:
        def cancel_script() -> None:
            self.__cancelled = True

        cancel_button = self.ui.create_push_button_widget(_("Cancel"))
        cancel_button.on_clicked = cancel_script
        cancel_row = self.ui.create_row_widget()
        cancel_row.add_stretch()
        cancel_row.add(cancel_button)
        cancel_row.add_spacing(12)
        return cancel_row

    def run_script(self, script_path: str) -> None:
        # output from threads of an earlier run goes to the Output panel rather than mixing with this run's output.
        if self.__output_redirection:
            self.__output_redirection.end()
            self.__output_redirection = None

        # Reload modules that are in on of the script folders.
        current_modules = list(sys.modules.values())
        for module in current_modules:
            for path in self.__new_path_entries:
                try:
                    do_reload = os.path.abspath(module.__file__ or str())[:len(path)] == path
                except (AttributeError, ValueError, TypeError):
                    pass
                else:
                    try:
                        if do_reload:
                            importlib.reload(module)
                    except Exception:
                        self.print(traceback.format_stack())
                        self.print(traceback.format_exc())
                        self.__stack.current_index = 1
                        self.continue_after_parse_error(script_path)
                        return

        # output an earlier run's threads queued before its redirection ended is dropped with that run's text.
        with self.__lock:
            self.__output_queue.clear()
        self.__output_widget.text = str()
        self.__output_line_ended = False

        script_name = os.path.basename(script_path)

        self.title = os.path.splitext(script_name)[0]

        try:
            with open(script_path) as f:
                script = f.read()

            script_ast = ast.parse(script, script_name, 'exec')
        except Exception as e:
            self.print(str(e))
            self.__stack.current_index = 1
            self.continue_after_parse_error(script_path)
            return

        class AddCallFunctionNodeTransformer(ast.NodeTransformer):
            def __init__(self, func_id: str, arg_id: str) -> None:
                self.__func_id = func_id
                self.__arg_id = arg_id

            def visit_Module(self, node: typing.Any) -> typing.Any:
                name_expr = ast.Name(id=self.__func_id, ctx=ast.Load())
                arg_expr = ast.Name(id=self.__arg_id, ctx=ast.Load())
                call_expr = ast.Expr(value=ast.Call(func=name_expr, args=[arg_expr], keywords=[]))
                new_node = copy.deepcopy(node)
                new_node.body.append(call_expr)
                ast.fix_missing_locations(new_node)
                return new_node

        is_script_main = False
        is_internal_main = False

        # if script_main exists, add a node to call it
        for node in script_ast.body:
            if getattr(node, "name", None) == "script_main":
                script_ast = AddCallFunctionNodeTransformer('script_main', 'api_broker').visit(script_ast)
                is_script_main = True

        # if _internal_main exists, add a node to call it
        if not is_script_main:
            for node in script_ast.body:
                if getattr(node, "name", None) == "_internal_main":
                    script_ast = AddCallFunctionNodeTransformer('_internal_main', '_window').visit(script_ast)
                    is_internal_main = True

        compiled = compile(script_ast, script_name, 'exec')

        print_fn = self.print

        class StdoutCatcher:
            def write(self, stuff: str) -> None:
                print_fn(stuff, end=str())

            def flush(self) -> None:
                pass

        # the redirection lasts until the dialog closes or runs again, so that a thread the script starts with a copy of
        # its context writes to this dialog after the script returns.
        stdout = StdoutCatcher()
        output_redirection = Utility.OutputRedirection(stdout, stdout)
        self.__output_redirection = output_redirection

        # the script's print writes to this run's redirection from any thread, with the sep and end arguments of the
        # built-in print, and to sys.stdout once the run has ended.
        def script_print(*values: object, sep: str | None = " ", end: str | None = "\n") -> None:
            text = _format_print_text(values, sep, end)
            if not output_redirection.write(text, False):
                sys.stdout.write(text)

        def run_it(compiled: typing.Any, interactive_session: RunScriptDialog) -> None:
            try:
                g: typing.Dict[str, typing.Any] = dict()
                api_broker: Facade.InteractiveAPIBroker = InteractiveScriptAPIBroker(interactive_session, self.__queued_call_interruption)
                g["api_broker"] = api_broker
                g["print"] = script_print
                g["input"] = self.get_string

                if is_internal_main:
                    g["_window"] = self.document_controller

                self.__cancelled = False  # Reset cancelled flag to make "Run again" work after a script was cancelled

                with output_redirection.redirect():
                    try:
                        exec(compiled, g)
                    except ScriptCancelException as e:
                        if not self.__is_closed:
                            self.print(_("Script canceled by user."))
            except Exception:
                self.print(traceback.format_stack())
                self.print("{}: {}".format(_("Error"), traceback.format_exc()))

        self.__stack.current_index = 1

        self.run(script_path, functools.partial(run_it, compiled))

    def continue_after_parse_error(self, script_path: str) -> None:
        def func_continue() -> None:
            try:
                result = self.confirm(_("Finished"), _("Run Again"), _("Close"))
            except ScriptCancelException:
                return
            self.__queue_work("run_", functools.partial(self.run_script, script_path) if result else self.request_close)

        self.__thread = threading.Thread(target=func_continue)
        self.__thread.start()

    def run(self, script_path: str, func: typing.Callable[[RunScriptDialog], None]) -> None:
        def func_run(func: typing.Callable[[RunScriptDialog], None]) -> None:
            try:
                func(self)
            except Exception:
                pass

            if not self.__is_closed:
                try:
                    result = self.confirm(_("Finished"), _("Run Again"), _("Close"))
                except ScriptCancelException:
                    return
                self.__queue_work("run_", functools.partial(self.run_script, script_path) if result else self.request_close)

        self.__thread = threading.Thread(target=func_run, args=(func,))
        self.__thread.start()

    def __handle_output_and_q(self) -> None:
        func = None
        with self.__lock:
            # a closed dialog does no more work.
            if self.__is_closed:
                return
            has_output = len(self.__output_queue) > 0
            while len(self.__output_queue) > 0:
                text = self.__output_queue.popleft()
                if self.__output_line_ended:
                    text = "\n" + text
                self.__output_line_ended = text.endswith("\n")
                if self.__output_line_ended:
                    text = text[:-1]
                self.__output_widget.move_cursor_position("end")
                self.__output_widget.insert_text(text)
            if has_output:
                # inserting text does not scroll the view, so scroll to show the inserted text.
                self.__output_widget.scroll_to_end()
            if len(self.__q) > 0:
                func = self.__q.popleft()
        if callable(func):
            func()

    # changing the row below the output resizes the output, which can hide its last line, so scroll to the end once the
    # dialog has been laid out again.
    def __scroll_output_to_end_after_layout(self) -> None:
        self.document_controller.add_task("scroll_" + str(id(self)), self.__output_widget.scroll_to_end)

    def print(self, *values: typing.Any, sep: str | None = " ", end: str | None = "\n") -> None:
        """Print the values to the output of the dialog, with the sep and end arguments of the built-in print.

        The values go to sys.stdout instead once the dialog has closed.

        Callable from any thread.
        """
        text = _format_print_text(values, sep, end)
        with self.__lock:
            if not self.__is_closed:
                self.__output_queue.append(text)
                self.document_controller.add_task("print_" + str(id(self)), self.__handle_output_and_q)
                return
        sys.stdout.write(text)

    def print_debug(self, text: typing.Any) -> None:
        self.print(text)

    def print_info(self, text: typing.Any) -> None:
        self.print(text)

    def print_warn(self, text: typing.Any) -> None:
        self.print(text)

    def get_string(self, prompt: str, default_str: typing.Optional[str] = None) -> str:
        """Return a string value that the user enters. Raises exception for cancel."""
        with self.sync_event() as accept_event:
            result = None

            def perform() -> None:
                def accepted(text: str) -> None:
                    nonlocal result
                    result = text
                    accept_event.set()

                def rejected() -> None:
                    accept_event.set()

                self.__message_column.remove_all()
                pose_get_string_message_box(self.ui, self.__message_column, prompt, str(default_str), accepted, rejected)
                self.__scroll_output_to_end_after_layout()

            self.__queue_work("ui_", perform)
            accept_event.wait()
            if self.__is_closed:
                raise ScriptCancelException()

        def update_message_column() -> None:
            if not self.__is_closed:
                self.__message_column.remove_all()
                self.__message_column.add(self.__make_cancel_row())
                self.__scroll_output_to_end_after_layout()
        self.document_controller.add_task("ui_" + str(id(self)), update_message_column)
        if result is None:
            raise ScriptCancelException()
        return result

    def get_integer(self, prompt: str, default_value: int = 0) -> int:
        converter = Converter.IntegerToStringConverter()
        result = self.get_string(prompt, converter.convert(default_value))
        return converter.convert_back(result) or 0

    def get_float(self, prompt: str, default_value: float = 0, format_str: typing.Optional[str] = None) -> float:
        converter = Converter.FloatToStringConverter(format_str)
        result = self.get_string(prompt, converter.convert(default_value))
        return converter.convert_back(result) or 0.0

    def show_ndarray(self, data: _NDArray, title: typing.Optional[str] = None) -> None:
        with self.sync_event() as accept_event:

            def perform() -> None:
                result_display_panel = self.document_controller.next_result_display_panel()
                if result_display_panel:
                    data_item = self.document_controller.add_data(data, title)
                    display_item = self.document_controller.document_model.get_display_item_for_data_item(data_item)
                    result_display_panel.set_display_panel_display_item(display_item)
                    result_display_panel.request_focus()
                accept_event.set()

            self.__queue_work("show_", perform)
            accept_event.wait()
            if self.__is_closed:
                raise ScriptCancelException()

    # queue work for the main thread, unless the dialog has closed. callable from any thread.
    def __queue_work(self, task_key: str, func: typing.Callable[[], None]) -> None:
        with self.__lock:
            if not self.__is_closed:
                self.__q.append(func)
                self.document_controller.add_task(task_key + str(id(self)), self.__handle_output_and_q)

    # an event registered after the dialog has closed is set at once, since closing has set the events registered before it.
    def __register_sync_event(self, sync_event: threading.Event) -> None:
        with self.__lock:
            self.__sync_events.add(sync_event)
            if self.__is_closed:
                sync_event.set()

    def __unregister_sync_event(self, sync_event: threading.Event) -> None:
        with self.__lock:
            self.__sync_events.remove(sync_event)

    @contextlib.contextmanager
    def sync_event(self) -> typing.Generator[threading.Event, None, None]:
        sync_event = threading.Event()
        self.__register_sync_event(sync_event)
        try:
            yield sync_event
        finally:
            self.__unregister_sync_event(sync_event)

    def __accept_reject(self, prompt: str, accepted_text: typing.Optional[str], rejected_text: typing.Optional[str], display_rejected: bool) -> bool:
        """Return a boolean value for accept/reject."""
        with self.sync_event() as accept_event:
            result = False

            def perform() -> None:
                def accepted() -> None:
                    nonlocal result
                    result = True
                    accept_event.set()

                def rejected() -> None:
                    nonlocal result
                    result = False
                    accept_event.set()

                self.__message_column.remove_all()
                pose_confirmation_message_box(self.ui, self.__message_column, prompt, accepted, rejected, accepted_text, rejected_text, display_rejected)
                self.__scroll_output_to_end_after_layout()
                # self.__message_column.add(self.__make_cancel_row())

            self.__queue_work("ui_", perform)
            accept_event.wait()
            if self.__is_closed:
                raise ScriptCancelException()

        def update_message_column() -> None:
            if not self.__is_closed:
                self.__message_column.remove_all()
                self.__message_column.add(self.__make_cancel_row())
                self.__scroll_output_to_end_after_layout()
        self.document_controller.add_task("ui_" + str(id(self)), update_message_column)
        return result

    def confirm_ok_cancel(self, prompt: str) -> bool:
        return self.__accept_reject(prompt, _("OK"), _("Cancel"), True)

    def confirm_yes_no(self, prompt: str) -> bool:
        return self.__accept_reject(prompt, _("Yes"), _("No"), True)

    def confirm(self, prompt: str, accepted_text: str, rejected_text: str) -> bool:
        return self.__accept_reject(prompt, accepted_text, rejected_text, True)

    def alert(self, prompt: str, button_label: typing.Optional[str] = None) -> None:
        self.__accept_reject(prompt, button_label, None, False)


class NavigationListCanvasItemDelegate(ScriptListCanvasItemDelegate):
    """Delegate for the file navigation list.

    Overrides some functions due to different display modes.
    Folders in the navigation list are entered (double click) rather than expanded, so no disclosure triangle is shown.
    """

    @staticmethod
    def _closed_folder_icon_strings() -> typing.Tuple[str, str]:
        return str(), "\N{FILE FOLDER} "

    def mouse_pressed_in_item(self, mouse_index: int, pos: Geometry.IntPoint, modifiers: UserInterface.KeyboardModifiers) -> bool:
        return False


class _VerticalExpanderCell(CanvasItem.Cell):
    """Paints a vertical expander strip: a disclosure triangle above a title rotated to read top to bottom."""

    def __init__(self, title: str) -> None:
        super().__init__(padding=Geometry.IntSize(0, 0))
        self.__title = title
        self.__expanded = False
        self.font = "12px"

    @property
    def expanded(self) -> bool:
        return self.__expanded

    @expanded.setter
    def expanded(self, value: bool) -> None:
        if self.__expanded != value:
            self.__expanded = value
            self._update()

    def _size_to_content(self, get_font_metrics_fn: typing.Callable[[str, str], UserInterface.FontMetrics]) -> Geometry.IntSize:
        return Geometry.IntSize(width=22, height=get_font_metrics_fn(self.font, self.__title).width + 40)

    def _paint_cell(self, drawing_context: DrawingContext.DrawingContext, rect: Geometry.FloatRect, style: typing.Set[str]) -> None:
        color = "#888" if "disabled" in style else "#000"
        center_x = rect.left + rect.width / 2
        top = rect.top + 8
        with drawing_context.saver():
            drawing_context.begin_path()
            drawing_context.move_to(rect.left + 0.5, rect.top)
            drawing_context.line_to(rect.left + 0.5, rect.bottom)
            drawing_context.line_width = 1.0
            drawing_context.stroke_style = "#BBB"
            drawing_context.stroke()
            # the preview opens to the right of the strip; the triangle points the way it will move.
            drawing_context.begin_path()
            if self.__expanded:
                drawing_context.move_to(center_x + 3, top)
                drawing_context.line_to(center_x - 3, top + 5)
                drawing_context.line_to(center_x + 3, top + 10)
            else:
                drawing_context.move_to(center_x - 3, top)
                drawing_context.line_to(center_x + 3, top + 5)
                drawing_context.line_to(center_x - 3, top + 10)
            drawing_context.close_path()
            drawing_context.fill_style = color
            drawing_context.fill()
            drawing_context.translate(center_x, top + 18)
            drawing_context.rotate(math.pi / 2)
            drawing_context.font = self.font
            drawing_context.text_align = "left"
            drawing_context.text_baseline = "middle"
            drawing_context.fill_style = color
            drawing_context.fill_text(self.__title, 0, 0)


class _VerticalExpanderCanvasItem(CanvasItem.CellCanvasItem):

    def __init__(self, title: str) -> None:
        self.__expander_cell = _VerticalExpanderCell(title)
        super().__init__(self.__expander_cell)
        self.wants_mouse_events = True

    @property
    def expanded(self) -> bool:
        return self.__expander_cell.expanded

    @expanded.setter
    def expanded(self, value: bool) -> None:
        self.__expander_cell.expanded = value


class VerticalExpanderWidget(UserInterface.Widget):
    """A narrow vertical strip with a disclosure triangle and rotated title, used to expand a side panel.

    The `expanded` and `expander_enabled` properties are bindable. Clicking an enabled expander calls `on_clicked`;
    the owner is responsible for changing `expanded` in response.
    """

    def __init__(self, ui: UserInterface.UserInterface, title: str, properties: typing.Mapping[str, typing.Any] | None = None) -> None:
        column_widget = ui.create_column_widget()
        super().__init__(Widgets.CompositeWidgetBehavior(column_widget))

        self.on_clicked: typing.Callable[[], None] | None = None

        expander_canvas_item = _VerticalExpanderCanvasItem(title)
        canvas_properties: dict[str, typing.Any] = {"width": 22, "min-height": 120, "size-policy-vertical": "expanding"}
        canvas_properties.update(properties or dict())
        canvas_widget = ui.create_canvas_widget(properties=canvas_properties)
        canvas_widget.canvas_item.add_canvas_item(expander_canvas_item)
        column_widget.add(canvas_widget)

        self.__expander_canvas_item = expander_canvas_item

        def clicked() -> None:
            if callable(self.on_clicked):
                self.on_clicked()

        expander_canvas_item.on_clicked = clicked

        def set_expanded(value: bool) -> None:
            self.__expander_canvas_item.expanded = bool(value)

        def set_expander_enabled(value: bool) -> None:
            self.__expander_canvas_item.enabled = bool(value)

        self.__expanded_binding_helper = UserInterface.BindablePropertyHelper[bool](None, set_expanded)
        self.__expander_enabled_binding_helper = UserInterface.BindablePropertyHelper[bool](None, set_expander_enabled)

        self.expanded = False
        self.expander_enabled = True

    def close(self) -> None:
        self.__expanded_binding_helper.close()
        self.__expanded_binding_helper = typing.cast(typing.Any, None)
        self.__expander_enabled_binding_helper.close()
        self.__expander_enabled_binding_helper = typing.cast(typing.Any, None)
        self.on_clicked = None
        super().close()

    @property
    def expanded(self) -> bool:
        return self.__expanded_binding_helper.value

    @expanded.setter
    def expanded(self, value: bool) -> None:
        self.__expanded_binding_helper.value = value

    def bind_expanded(self, binding: Binding.Binding) -> None:
        self.__expanded_binding_helper.bind_value(binding)

    def unbind_expanded(self) -> None:
        self.__expanded_binding_helper.unbind_value()

    @property
    def expander_enabled(self) -> bool:
        return self.__expander_enabled_binding_helper.value

    @expander_enabled.setter
    def expander_enabled(self, value: bool) -> None:
        self.__expander_enabled_binding_helper.value = value

    def bind_expander_enabled(self, binding: Binding.Binding) -> None:
        self.__expander_enabled_binding_helper.bind_value(binding)

    def unbind_expander_enabled(self) -> None:
        self.__expander_enabled_binding_helper.unbind_value()


class _ScriptsDialogDeclarativeConstructor:
    """Declarative constructors for the custom widgets used by the scripts dialog.

    "scripts_dialog_list": a list widget using a delegate and selection held by the handler.
        delegate: handler attribute name of the list canvas item delegate (required)
        selection: handler attribute name of the Selection.IndexedSelection (required)
        on_selection_changed: callback (widget, indexes)
        on_item_selected: callback (widget, index) -> bool; called on double click or return

    "scripts_dialog_vertical_expander": a VerticalExpanderWidget.
        title: text displayed vertically
        expanded: bindable bool
        enabled: bindable bool
        on_clicked: callback (widget)
    """

    def construct(self, d_type: str, ui: UserInterface.UserInterface, window: Window.Window | None,
                  d: Declarative.UIDescription, handler: Declarative.HandlerLike,
                  finishes: typing.List[typing.Callable[[], None]]) -> UserInterface.Widget | None:
        if d_type == "scripts_dialog_list":
            delegate = typing.cast(Widgets.ListCanvasItemDelegate, getattr(handler, d["delegate"]))
            selection = typing.cast(Selection.IndexedSelection, getattr(handler, d["selection"]))
            list_widget = Widgets.ListWidget(ui, delegate, selection=selection, border_color="#888",
                                             properties=Declarative.construct_sizing_properties(d))
            if handler:
                Declarative.connect_name(list_widget, d, handler)
                Declarative.connect_event(list_widget, list_widget, d, handler, "on_selection_changed", ["indexes"])
                Declarative.connect_event(list_widget, list_widget, d, handler, "on_item_selected", ["index"])
                Declarative.connect_attributes(list_widget, d, handler, finishes)
            return list_widget
        if d_type == "scripts_dialog_vertical_expander":
            expander_widget = VerticalExpanderWidget(ui, d.get("title", str()), Declarative.construct_sizing_properties(d))
            if handler:
                Declarative.connect_name(expander_widget, d, handler)
                Declarative.connect_reference_value(expander_widget, d, handler, "expanded", finishes, value_type=bool)
                Declarative.connect_reference_value(expander_widget, d, handler, "enabled", finishes, binding_name="expander_enabled", value_type=bool)
                Declarative.connect_string_value(expander_widget, d, handler, "tool_tip", finishes)
                Declarative.connect_event(expander_widget, expander_widget, d, handler, "on_clicked", [])
            return expander_widget
        return None


Registry.register_component(_ScriptsDialogDeclarativeConstructor(), {"declarative_constructor"})


def _read_script_preview(script_path: str, max_bytes: int = 1_000_000) -> str:
    try:
        with open(script_path, "rb") as f:
            data = f.read(max_bytes + 1)
    except OSError as e:
        return _("Unable to read file: {}").format(e)
    text = data[:max_bytes].decode("utf-8", errors="replace")
    if len(data) > max_bytes:
        text += "\n" + _("... (preview truncated)")
    return text


def _read_script_description(script_path: str) -> str:
    """Return the module docstring of the script as markdown, or a placeholder if there is none."""
    try:
        with open(script_path) as f:
            script = f.read()
        script_ast = ast.parse(script, pathlib.Path(script_path).stem, 'exec')
    except Exception:
        return NO_DESCRIPTION_AVAILABLE_TEXT
    return ast.get_docstring(script_ast) or NO_DESCRIPTION_AVAILABLE_TEXT


class ScriptsDialog(Declarative.WindowHandler):
    """Dialog to manage favourite scripts, browse for scripts, preview them, and launch them.

    Each script runs in its own RunScriptDialog, placed beside this dialog, so this dialog remains available.
    """

    script_filter_pattern = "(?<!__init__)\\.py$"
    run_dialog_gap = 16
    run_dialog_cascade_offset = 24
    run_dialog_estimated_width = 580
    preview_min_width = 420
    favourites_tab_index = 0
    browse_tab_index = 1

    def __init__(self, document_controller: DocumentController.DocumentController, *,
                 root_directory: pathlib.Path | None = None) -> None:
        super().__init__()

        ui = document_controller.ui
        self.__ui = ui
        self.__document_controller = document_controller

        app = typing.cast(typing.Any, document_controller.app)  # trick typing
        self.__profile: Profile.Profile | None = app.profile if app else None

        self.__root_directory = pathlib.Path(os.path.abspath(root_directory or pathlib.Path("C:\\") if sys.platform == "win32" else pathlib.Path("/")))
        self.__current_directory = self.__get_initial_directory()
        self.__preview_requested = ui.get_persistent_string("scripts_dialog/preview_expanded", "false") == "true"
        # the width the window grows by when the preview opens; updated to the actual width each time it closes.
        self.__preview_width = self.preview_min_width
        # the window is shown before the preview visibility binding applies, so the restored (or default) window
        # width may be widened to fit the hidden preview. read the saved geometry now, before showing the window
        # overwrites it, so that it can be reapplied once the preview is hidden.
        saved_geometry = ui.get_persistent_string("scripts_dialog/Geometry", str())
        saved_state = ui.get_persistent_string("scripts_dialog/State", str())
        self.__preview_path: str | None = None
        self.__preview_loaded = False
        self.__description_path: str | None = None
        self.__open_run_dialog_count = 0

        # the favourite folders and scripts, including those the filter hides.
        self.__favourite_items: list[ScriptListItem] = list()
        # the text the favourite scripts must contain, in their names or contents.
        self.__favourites_filter_text = str()
        self.__script_text_cache = ScriptTextCache()

        # handler attributes used by the declarative description.
        self.favourites_selection = Selection.IndexedSelection(Selection.Style.single_or_none)
        self.browse_selection = Selection.IndexedSelection(Selection.Style.single_or_none)
        self.favourites_delegate = ScriptListCanvasItemDelegate(ui, document_controller, self.__rebuild_favourites)
        self.browse_delegate = NavigationListCanvasItemDelegate(ui, document_controller, self.__refresh_browse)
        self.favourites_list_widget = typing.cast(Widgets.ListWidget, None)
        self.favourites_filter_widget = typing.cast(UserInterface.LineEditWidget, None)
        self.browse_list_widget = typing.cast(Widgets.ListWidget, None)
        self.left_column = typing.cast(UserInterface.BoxWidget, None)
        self.preview_text_edit = typing.cast(UserInterface.TextEditWidget, None)
        self.preview_expander = typing.cast(VerticalExpanderWidget, None)
        self.preview_column = typing.cast(UserInterface.BoxWidget, None)

        self.__current_tab = self.favourites_tab_index
        self.favourites_message_text = Model.PropertyModel[str](str())
        self.browse_directory_text = Model.PropertyModel[str](str())
        self.browse_up_enabled = Model.PropertyModel[bool](False)
        self.add_file_enabled = Model.PropertyModel[bool](False)
        self.add_folder_enabled = Model.PropertyModel[bool](False)
        self.remove_enabled = Model.PropertyModel[bool](False)
        self.run_enabled = Model.PropertyModel[bool](False)
        self.preview_enabled = Model.PropertyModel[bool](False)
        self.preview_visible = Model.PropertyModel[bool](False)
        self.preview_text = Model.PropertyModel[str](str())
        self.description_text = Model.PropertyModel[str](NO_DESCRIPTION_AVAILABLE_TEXT)

        u = Declarative.DeclarativeUI()

        favourites_list = {"type": "scripts_dialog_list", "name": "favourites_list_widget",
                           "delegate": "favourites_delegate", "selection": "favourites_selection",
                           "on_selection_changed": "handle_favourites_selection_changed",
                           "on_item_selected": "handle_favourites_item_selected",
                           "min_width": 460, "min_height": 240, "size_policy_vertical": "expanding"}

        browse_list = {"type": "scripts_dialog_list", "name": "browse_list_widget",
                       "delegate": "browse_delegate", "selection": "browse_selection",
                       "on_selection_changed": "handle_browse_selection_changed",
                       "on_item_selected": "handle_browse_item_selected",
                       "min_width": 460, "min_height": 200, "size_policy_vertical": "expanding"}

        favourites_filter = u.create_line_edit(name="favourites_filter_widget",
                                               placeholder_text=_("Search script names and contents"),
                                               clear_button_enabled=True,
                                               on_text_edited="handle_favourites_filter_text_edited")

        favourites_tab = u.create_tab(_("Favourites"), u.create_column(
            favourites_filter, favourites_list, spacing=4, margin=4))

        browse_tab = u.create_tab(_("Browse"), u.create_column(
            u.create_row(
                u.create_push_button(text="\N{UPWARDS ARROW} " + _("Up"), on_clicked="handle_browse_up",
                                     enabled="@binding(browse_up_enabled.value)", tool_tip=_("Go to the parent folder"),
                                     width=56),
                u.create_label(text="@binding(browse_directory_text.value)", size_policy_horizontal="ignored"),
                spacing=8),
            browse_list,
            spacing=4, margin=4))

        # the tab order matches favourites_tab_index and browse_tab_index.
        tabs = u.create_tabs(favourites_tab, browse_tab, current_index="@binding(current_tab)",
                             size_policy_vertical="expanding")

        # reports the result of adding to or removing from the favourites, which may not be visible in the current tab.
        favourites_message_label = u.create_label(text="@binding(favourites_message_text.value)",
                                                  size_policy_horizontal="ignored")

        button_row = u.create_row(
            u.create_push_button(text=_("Add File to Favourites"), on_clicked="handle_add_file",
                                 enabled="@binding(add_file_enabled.value)"),
            u.create_push_button(text=_("Add Folder to Favourites"), on_clicked="handle_add_folder",
                                 enabled="@binding(add_folder_enabled.value)"),
            u.create_push_button(text=_("Remove from Favourites"), on_clicked="handle_remove",
                                 enabled="@binding(remove_enabled.value)"),
            u.create_stretch(),
            u.create_push_button(text=_("Run"), on_clicked="handle_run", enabled="@binding(run_enabled.value)"),
            spacing=4)

        description_browser = u.create_text_browser(markdown="@binding(description_text.value)",
                                                    on_anchor_clicked="handle_description_anchor_clicked",
                                                    height=110)

        left_column = u.create_column(tabs, favourites_message_label, description_browser, button_row, spacing=8,
                                      name="left_column", size_policy_horizontal="expanding")

        preview_expander = {"type": "scripts_dialog_vertical_expander", "name": "preview_expander",
                            "title": _("Preview"), "expanded": "@binding(preview_visible.value)",
                            "enabled": "@binding(preview_enabled.value)", "on_clicked": "handle_preview_clicked",
                            "tool_tip": _("Show or hide a preview of the selected script")}

        preview_column = u.create_column(
            u.create_text_edit(name="preview_text_edit", text="@binding(preview_text.value)", editable=False,
                               min_width=self.preview_min_width, size_policy_horizontal="expanding", size_policy_vertical="expanding"),
            name="preview_column", visible="@binding(preview_visible.value)")

        main_row = u.create_row(left_column, preview_expander, preview_column, spacing=8)

        window = u.create_window(main_row, title=_("Scripts"), margin=12, window_style="tool")
        self.run(window, parent_window=document_controller, persistent_id="scripts_dialog")

        if not self.__preview_requested:
            if saved_geometry:
                self.__restore_window_geometry(saved_geometry, saved_state)
            else:
                # the minimum size limits this to the smallest width that fits the content.
                self.__resize_window(Geometry.IntSize(width=1, height=self.window._document_window.size.height))
        else:
            # pin the left side at the width given by the restored layout, once that layout has been applied.
            self.window.queue_task(functools.partial(self.__pin_left_column, True))
    def init_handler(self) -> None:
        self.preview_text_edit.set_text_font(Panel.Panel.get_monospace_text_font())
        self.preview_text_edit.set_line_height_proportional(Panel.Panel.get_monospace_proportional_line_height())
        self.preview_text_edit.word_wrap_mode = "none"
        self.__load_favourites()
        self.__refresh_browse()

    @property
    def root_directory(self) -> pathlib.Path:
        return self.__root_directory

    @root_directory.setter
    def root_directory(self, value: pathlib.Path) -> None:
        self.__root_directory = pathlib.Path(os.path.abspath(value))
        if not self.__is_within_root(self.__current_directory):
            self.__current_directory = self.__root_directory
        self.__refresh_browse()

    @property
    def current_directory(self) -> pathlib.Path:
        return self.__current_directory

    @property
    def current_tab(self) -> int:
        """The index of the displayed tab, favourites_tab_index or browse_tab_index."""
        return self.__current_tab

    @current_tab.setter
    def current_tab(self, value: int) -> None:
        if value != self.__current_tab:
            self.__current_tab = value
            self.notify_property_changed("current_tab")
            self.__update_selection_state()

    def navigate_to(self, directory: pathlib.Path | str) -> None:
        """Show the contents of directory in the navigation list, if it is a folder within the root directory."""
        new_directory = pathlib.Path(os.path.abspath(directory))
        if self.__is_within_root(new_directory) and new_directory.is_dir():
            self.__current_directory = new_directory
            self.__ui.set_persistent_string("scripts_dialog/browse_directory", str(new_directory))
            self.__refresh_browse()

    def run_script(self, script_path: str) -> RunScriptDialog:
        """Run the script in a new run dialog, placed so it does not cover this dialog."""
        run_dialog = RunScriptDialog(self.__document_controller)
        position = self.__get_next_run_dialog_position()
        self.__open_run_dialog_count += 1
        old_on_close = run_dialog.on_close

        def run_dialog_closed() -> None:
            self.__open_run_dialog_count -= 1
            if callable(old_on_close):
                old_on_close()

        run_dialog.on_close = run_dialog_closed
        run_dialog.show(position=position)
        run_dialog.run_script(script_path)
        return run_dialog

    # declarative event handlers

    def handle_favourites_selection_changed(self, widget: Declarative.UIWidget, indexes: typing.AbstractSet[int]) -> None:
        self.__update_selection_state()

    def handle_browse_selection_changed(self, widget: Declarative.UIWidget, indexes: typing.AbstractSet[int]) -> None:
        self.__update_selection_state()

    def handle_favourites_item_selected(self, widget: Declarative.UIWidget, index: int) -> bool:
        items = self.favourites_list_widget.items
        if 0 <= index < len(items):
            self.__run_item(items[index])
        return True

    def handle_favourites_filter_text_edited(self, widget: Declarative.UIWidget, text: str) -> None:
        # show only the favourite scripts whose names or contents contain the text, ignoring case, or all for empty
        # text. the selection follows the selected item, or clears if the filter hides it.
        self.__favourites_filter_text = text
        self.__rebuild_favourites()

    def handle_browse_item_selected(self, widget: Declarative.UIWidget, index: int) -> bool:
        items = self.browse_list_widget.items
        if 0 <= index < len(items):
            item = items[index]
            if isinstance(item, FolderListItem):
                self.navigate_to(item.full_path)
            else:
                self.__run_item(item)
        return True

    def handle_browse_up(self, widget: Declarative.UIWidget) -> None:
        if self.__current_directory != self.__root_directory:
            self.navigate_to(self.__current_directory.parent)

    def handle_add_file(self, widget: Declarative.UIWidget) -> None:
        item = self.__get_selected_browse_item()
        if item is not None and type(item) is ScriptListItem:
            self.add_file_to_favourites(item.full_path)

    def handle_add_folder(self, widget: Declarative.UIWidget) -> None:
        item = self.__get_selected_browse_item()
        folder_path = item.full_path if isinstance(item, FolderListItem) else str(self.__current_directory)
        self.add_folder_to_favourites(folder_path)

    def handle_remove(self, widget: Declarative.UIWidget) -> None:
        item = self.__get_selected_favourite()
        if self.__profile and item is not None and item.indent_level == 0:
            if item.script_item:
                # removing a script from the list cannot be undone, so the undelete log is not kept.
                self.__profile.remove_script_item(item.script_item).close()
            items = [i for i in self.__favourite_items if i is not item]
            self.favourites_selection.clear()
            self.__update_favourites(items)
            message = _("Removed folder \"{}\" from Favourites.") if isinstance(item, FolderListItem) else _("Removed \"{}\" from Favourites.")
            self.favourites_message_text.value = message.format(item.basename)

    def handle_run(self, widget: Declarative.UIWidget) -> None:
        item = self.__get_selected_tab_item()
        if item is not None:
            self.__run_item(item)

    def handle_preview_clicked(self, widget: Declarative.UIWidget) -> None:
        # grow or shrink the window by the preview width, leaving the left side and the expander exactly where they
        # are. the row spacing remains when the preview is hidden, so it is not included.
        document_window = self.window._document_window
        window_size = document_window.size
        collapsing = self.__preview_requested
        if collapsing:
            self.__preview_width = self.preview_column.size.width
            new_width = window_size.width - self.__preview_width
        else:
            self.__pin_left_column(True)
            new_width = window_size.width + self.__preview_width
        self.__preview_requested = not self.__preview_requested
        self.__ui.set_persistent_string("scripts_dialog/preview_expanded", "true" if self.__preview_requested else "false")
        self.__update_selection_state()
        # resize now, before anything is drawn, so that no intermediate layout is visible (e.g. the left side briefly
        # filling the space of the hidden preview). showing the preview lays out the window immediately, but hiding
        # it only schedules a layout, leaving the old minimum width in place, which would limit the resize. showing a
        # widget lays out all of its ancestors immediately, so briefly hide and show the expander (a sibling of the
        # preview) to apply the pending layout.
        if collapsing:
            self.preview_expander.visible = False
            self.preview_expander.visible = True
        document_window.resize(Geometry.IntSize(width=new_width, height=window_size.height))
        if collapsing:
            self.__pin_left_column(False)

    def __pin_left_column(self, pinned: bool) -> None:
        # the left side and the preview both expand, so the layout would share any extra width between them, moving
        # the expander when the preview opens or the window is resized. while the preview is open, fix the width of
        # the left side so that the preview takes all of the extra width.
        if pinned:
            self.left_column.set_property("width", self.left_column.size.width)
            self.left_column.set_property("size-policy-horizontal", "fixed")
        else:
            # the property is scaled by the display scaling; stay within the largest allowed widget width (16777215)
            # for display scaling up to 4x.
            self.left_column.set_property("min-width", 0)
            self.left_column.set_property("max-width", 16777215 // 4)
            self.left_column.set_property("size-policy-horizontal", "expanding")

    def handle_description_anchor_clicked(self, widget: Declarative.UIWidget, anchor: str) -> bool:
        o = urllib.parse.urlparse(anchor)
        if o.scheme in ("http", "https"):
            webbrowser.open(anchor)
            return True
        return False

    # favourites

    def add_file_to_favourites(self, file_path: str) -> None:
        if not self.__profile:
            return
        items = list(self.__favourite_items)
        full_path = os.path.abspath(file_path)
        basename = os.path.basename(full_path)
        if any(type(i) is ScriptListItem and i.indent_level == 0 and i.full_path == full_path for i in items):
            self.favourites_message_text.value = _("\"{}\" is already in Favourites.").format(basename)
            return
        script_item = Profile.FileScriptItem(pathlib.Path(full_path))
        self.__profile.append_script_item(script_item)
        script_list_item = ScriptListItem(full_path)
        script_list_item.script_item = script_item
        items.append(script_list_item)
        self.__update_favourites(items)
        self.favourites_message_text.value = _("Added \"{}\" to Favourites.").format(basename)

    def add_folder_to_favourites(self, folder_path: str) -> None:
        if not self.__profile:
            return
        items = list(self.__favourite_items)
        full_path = os.path.abspath(folder_path)
        basename = os.path.basename(full_path) or full_path
        if any(isinstance(i, FolderListItem) and i.indent_level == 0 and i.full_path == full_path for i in items):
            self.favourites_message_text.value = _("Folder \"{}\" is already in Favourites.").format(basename)
            return
        script_item = Profile.FolderScriptItem(pathlib.Path(full_path))
        self.__profile.append_script_item(script_item)
        folder_list_item = FolderListItem(full_path)
        folder_list_item.script_item = script_item
        folder_list_item.folder_closed = script_item.is_closed
        items.append(folder_list_item)
        self.__update_favourites(items)
        self.favourites_message_text.value = _("Added folder \"{}\" to Favourites.").format(basename)

    def __load_favourites(self) -> None:
        items: list[ScriptListItem] = list()
        if self.__profile:
            for script_item in self.__profile.script_items:
                if isinstance(script_item, Profile.FileScriptItem):
                    script_list_item = ScriptListItem(str(script_item.path))
                    script_list_item.script_item = script_item
                    items.append(script_list_item)
                elif isinstance(script_item, Profile.FolderScriptItem):
                    folder_list_item = FolderListItem(str(script_item.folder_path))
                    folder_list_item.script_item = script_item
                    folder_list_item.folder_closed = script_item.is_closed
                    items.append(folder_list_item)
        self.__update_favourites(items)

    def __update_favourites(self, new_items: typing.Sequence[ScriptListItem]) -> None:
        selected_item = self.__get_selected_favourite()
        self.__favourite_items = [item for item in new_items if item.indent_level == 0]
        for item in self.__favourite_items:
            if isinstance(item, FolderListItem):
                item.update_content_from_file_system(filter_pattern=self.script_filter_pattern)
        # with filter text, only the scripts whose names or contents contain it are shown. the cache keeps the text of
        # only the scripts in the list, so it does not grow as scripts are removed or deleted.
        matches_fn: typing.Callable[[ScriptListItem], bool] | None = None
        if self.__favourites_filter_text:
            matches_fn = functools.partial(_script_matches_filter, filter_text=self.__favourites_filter_text,
                                           script_text_cache=self.__script_text_cache)
            listed_paths = {item.full_path for item in self.__favourite_items}
            for item in self.__favourite_items:
                if isinstance(item, FolderListItem):
                    listed_paths.update(content_item.full_path for content_item in item.content)
            self.__script_text_cache.retain(listed_paths)
        items = _build_sorted_scripts_list(self.__favourite_items, matches_fn)
        for item in items:
            item.check_existence()
        self.favourites_list_widget.items = items
        # the list may have been reordered, filtered or folders opened/closed; keep the same item selected.
        new_index: int | None = None
        if selected_item is not None:
            for index, item in enumerate(items):
                if type(item) is type(selected_item) and item.full_path == selected_item.full_path and item.indent_level == selected_item.indent_level:
                    new_index = index
                    break
        if new_index is not None:
            self.favourites_list_widget.set_selected_index(new_index)
        else:
            self.favourites_selection.clear()
        self.favourites_list_widget.update()
        self.__update_selection_state()

    def __rebuild_favourites(self) -> None:
        self.__update_favourites(self.__favourite_items)

    # navigation

    def __is_within_root(self, directory: pathlib.Path) -> bool:
        return directory == self.__root_directory or directory.is_relative_to(self.__root_directory)

    def __get_initial_directory(self) -> pathlib.Path:
        for persistent_key in ("scripts_dialog/browse_directory", "import_directory"):
            directory_str = self.__ui.get_persistent_string(persistent_key, str())
            if directory_str:
                directory = pathlib.Path(os.path.abspath(directory_str))
                if self.__is_within_root(directory) and directory.is_dir():
                    return directory
        return self.__root_directory

    def __list_directory(self, directory: pathlib.Path) -> list[ScriptListItem]:
        folders: list[ScriptListItem] = list()
        files: list[ScriptListItem] = list()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            entries = list()
        for entry in entries:
            if entry.name.startswith(".") or entry.name == "__pycache__":
                continue
            try:
                if entry.is_dir():
                    folders.append(FolderListItem(entry.path, show_dirname=False))
                elif entry.is_file() and entry.name.lower().endswith(".py"):
                    files.append(ScriptListItem(entry.path, show_dirname=False))
            except OSError:
                continue
        items = sorted(folders) + sorted(files)
        for item in items:
            item.check_existence()
        return items

    def __refresh_browse(self) -> None:
        directory = self.__current_directory
        self.browse_list_widget.items = self.__list_directory(directory)
        self.browse_selection.clear()
        self.browse_list_widget.update()
        self.browse_directory_text.value = str(directory)
        self.browse_up_enabled.value = directory != self.__root_directory
        self.__update_selection_state()

    # selection

    @staticmethod
    def __get_selected_item(list_widget: Widgets.ListWidget, selection: Selection.IndexedSelection) -> ScriptListItem | None:
        indexes = selection.indexes
        if list_widget and len(indexes) == 1:
            index = next(iter(indexes))
            items = list_widget.items
            if 0 <= index < len(items):
                return typing.cast(ScriptListItem, items[index])
        return None

    def __get_selected_favourite(self) -> ScriptListItem | None:
        return self.__get_selected_item(self.favourites_list_widget, self.favourites_selection)

    def __get_selected_browse_item(self) -> ScriptListItem | None:
        return self.__get_selected_item(self.browse_list_widget, self.browse_selection)

    def __get_selected_tab_item(self) -> ScriptListItem | None:
        # each tab keeps its own selection; only the selection in the displayed tab applies.
        if self.__current_tab == self.browse_tab_index:
            return self.__get_selected_browse_item()
        return self.__get_selected_favourite()

    def __get_selected_file_path(self) -> str | None:
        item = self.__get_selected_tab_item()
        # use "type" instead of "isinstance" to exclude folders
        if item is not None and type(item) is ScriptListItem:
            return item.full_path
        return None

    def __update_selection_state(self) -> None:
        on_favourites_tab = self.__current_tab == self.favourites_tab_index
        on_browse_tab = self.__current_tab == self.browse_tab_index
        favourite = self.__get_selected_favourite()
        browse_item = self.__get_selected_browse_item()
        selected_file_path = self.__get_selected_file_path()
        self.add_file_enabled.value = self.__profile is not None and on_browse_tab and browse_item is not None and type(browse_item) is ScriptListItem
        # adds the selected folder, or the displayed folder if no folder is selected.
        self.add_folder_enabled.value = self.__profile is not None and on_browse_tab
        self.remove_enabled.value = self.__profile is not None and on_favourites_tab and favourite is not None and favourite.indent_level == 0
        self.run_enabled.value = selected_file_path is not None
        # once open, the preview stays open (and the expander stays enabled so it can be closed) regardless of selection.
        self.preview_enabled.value = selected_file_path is not None or self.__preview_requested
        self.preview_visible.value = self.__preview_requested
        if selected_file_path != self.__description_path:
            self.__description_path = selected_file_path
            self.description_text.value = _read_script_description(selected_file_path) if selected_file_path else NO_DESCRIPTION_AVAILABLE_TEXT
        if not self.__preview_requested:
            self.__preview_loaded = False
        elif not self.__preview_loaded or selected_file_path != self.__preview_path:
            # load lazily, only while the preview is open.
            self.__preview_path = selected_file_path
            self.__preview_loaded = True
            self.preview_text.value = _read_script_preview(selected_file_path) if selected_file_path else _("Unable to preview. Select a script file.")

    def __after_preview_layout(self, apply: typing.Callable[[], bool], attempts: int = 10) -> None:
        # the window minimum size updates only after the layout reacts to the preview visibility change, which
        # may be after a queued task runs. retry until apply reports that the old minimum size no longer limits it.
        def task() -> None:
            if not apply() and attempts > 1:
                self.__after_preview_layout(apply, attempts - 1)

        self.window.queue_task(task)

    def __resize_window(self, size: Geometry.IntSize) -> None:
        def apply() -> bool:
            document_window = self.window._document_window
            document_window.resize(size)
            return document_window.size.width <= size.width

        self.__after_preview_layout(apply)

    def __restore_window_geometry(self, geometry: str, state: str) -> None:
        initial_width = self.window._document_window.size.width

        def apply() -> bool:
            self.window.restore(geometry, state)
            return self.window._document_window.size.width != initial_width

        self.__after_preview_layout(apply)

    # running

    def __run_item(self, item: ScriptListItem) -> None:
        item.check_existence()
        # use "type" instead of "isinstance" to exclude folders
        if type(item) is ScriptListItem and item.exists:
            self.run_script(item.full_path)

    def __get_next_run_dialog_position(self) -> Geometry.IntPoint:
        document_window = self.window._document_window
        position = document_window.position
        size = document_window.size
        screen_size = self.window.screen_size
        gap = self.run_dialog_gap
        run_dialog_width = self.run_dialog_estimated_width
        x = position.x + size.width + gap
        # if this dialog fits on the screen but a run dialog to its right would not, place it on the left instead.
        if position.x + size.width <= screen_size.width < x + run_dialog_width and position.x - gap - run_dialog_width >= 0:
            x = position.x - gap - run_dialog_width
        cascade = self.run_dialog_cascade_offset * (self.__open_run_dialog_count % 8)
        return Geometry.IntPoint(x=x + cascade, y=position.y + cascade)

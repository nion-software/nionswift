from __future__ import annotations

# standard libraries
import copy
import dataclasses
import functools
import gettext
import json
import math
import random
import string
import threading
import time
import types
import typing
import uuid
import weakref

# third party libraries
# None

# local libraries
from nion.swift import DisplayPanel
from nion.swift import FilterPanel
from nion.swift import MimeTypes
from nion.swift import Panel
from nion.swift import Undo
from nion.swift.model import CommandHistory
from nion.swift.model import Persistence
from nion.swift.model import Utility
from nion.swift.model import WorkspaceLayout
from nion.ui import CanvasItem
from nion.ui import UserInterface
from nion.utils import Event
from nion.utils import Geometry
from nion.utils import Process

if typing.TYPE_CHECKING:
    from nion.swift import DocumentController
    from nion.swift.model import DisplayItem
    from nion.swift.model import DocumentModel
    from nion.swift.model import Project


_ = gettext.gettext

MAX_SPLIT_FROM_SELECTION = 60  # Maximum number of display items placed in a split from a selection


def create_image_desc() -> Persistence.PersistentDictType:
    return {"type": "image", "identifier": "".join([random.choice(string.ascii_uppercase) for _ in range(2)]), "uuid": str(uuid.uuid4())}


def create_splitter_desc(orientation: str, splits: typing.Sequence[float], children: typing.Sequence[Persistence.PersistentDictType]) -> Persistence.PersistentDictType:
    return {"type": "splitter", "orientation": orientation, "splits": list(splits), "children": list(children)}


def _swap_orientation(orientation: typing.Optional[str]) -> typing.Optional[str]:
    """Swap "horizontal" and "vertical".

    The persisted layout format keeps the orientation meaning used before splitter orientations were standardized
    (the opposite of CanvasItem.SplitterCanvasItem's orientation), so this is applied when reading a persisted
    orientation into a splitter canvas item and when writing a splitter canvas item's orientation to be persisted.
    """
    if orientation == "horizontal":
        return "vertical"
    if orientation == "vertical":
        return "horizontal"
    return orientation


class CreateWorkspaceCommand(Undo.UndoableCommand):
    def __init__(self, workspace_controller: Workspace, name: str, *, command_id: str = "create_workspace") -> None:
        super().__init__("Create Workspace", command_id=command_id)
        self.__workspace_controller = workspace_controller
        self.__workspace_layout_uuid = workspace_controller._workspace.uuid
        self.__new_name = name
        # captured from the created workspace on undo, so that a subsequent redo restores that
        # exact workspace rather than building an approximation of it.
        self.__new_workspace_dict: Persistence.PersistentDictType | None = None
        self.initialize()

    def _get_modified_state(self) -> typing.Any:
        return self.__workspace_controller._project.modified_state

    def _set_modified_state(self, modified_state: typing.Any) -> None:
        self.__workspace_controller._project.modified_state = modified_state

    def _perform(self) -> None:
        if self.__new_workspace_dict is not None:
            new_workspace = self.__workspace_controller.new_workspace_from_dict(self.__new_workspace_dict)
        else:
            new_workspace = self.__workspace_controller.new_workspace(name=self.__new_name)
        self.__workspace_controller._change_workspace(new_workspace)

    def _undo(self) -> None:
        new_workspace = self.__workspace_controller._workspace
        workspace_layout = self.__workspace_controller.get_workspace_layout_by_uuid(self.__workspace_layout_uuid)
        assert workspace_layout
        self.__new_workspace_dict = new_workspace.write_to_dict()
        self.__workspace_controller._change_workspace(workspace_layout)
        self.__workspace_controller._project.remove_item("workspaces", new_workspace)

    def _redo(self) -> None:
        self.perform()


class CreateWorkspaceFromSelectionCommand(CreateWorkspaceCommand):
    """Create a workspace, then split the panels and insert the selected display items."""
    def __init__(self, workspace_controller: Workspace, name: str,
                 selection: list[DisplayItem.DisplayItem], layout_shape: tuple[int, int]) -> None:
        super().__init__(workspace_controller, name, command_id="create_workspace_from_selection")
        self.__selection = selection
        self.__layout_shape = layout_shape
        self.__workspace_controller = workspace_controller

    def _perform(self) -> None:
        super()._perform()
        # The newly created workspace will have one display panel which is the selected one
        selected_display_panel = self.__workspace_controller.document_controller.selected_display_panel
        assert selected_display_panel
        self.__workspace_controller.split_panel_and_insert_display_items(selected_display_panel, self.__selection, self.__layout_shape)


class RemoveWorkspaceCommand(Undo.UndoableCommand):
    def __init__(self, workspace_controller: Workspace):
        super().__init__("Remove Workspace", command_id="remove_workspace")
        self.__workspace_controller = workspace_controller
        self.__old_workspace_dict = workspace_controller._workspace.write_to_dict()
        self.__old_workspace_index = workspace_controller._project.workspaces.index(workspace_controller._workspace)
        old_workspace_id = workspace_controller._workspace.workspace_id
        sorted_workspaces = workspace_controller._project.sorted_workspaces
        assert len(sorted_workspaces) > 1
        current_index = [w.workspace_id for w in sorted_workspaces].index(old_workspace_id)
        next_index = (current_index + 1) % len(sorted_workspaces)
        self.__next_workspace_id = sorted_workspaces[next_index].workspace_id
        self.initialize()

    def _get_modified_state(self) -> typing.Any:
        return self.__workspace_controller._project.modified_state

    def _set_modified_state(self, modified_state: typing.Any) -> None:
        self.__workspace_controller._project.modified_state = modified_state

    def _perform(self) -> None:
        assert len(self.__workspace_controller._project.workspaces) > 1
        old_workspace = self.__workspace_controller._workspace
        if self.__next_workspace_id:
            self.__workspace_controller.change_to_workspace_id(self.__next_workspace_id)
        self.__workspace_controller._project.remove_item("workspaces", old_workspace)

    def _undo(self) -> None:
        new_workspace = self.__workspace_controller.new_workspace_from_dict(self.__old_workspace_dict, index=self.__old_workspace_index)
        self.__workspace_controller._change_workspace(new_workspace)

    def _redo(self) -> None:
        self.perform()


class RenameWorkspaceCommand(Undo.UndoableCommand):
    def __init__(self, workspace_controller: Workspace, name: str):
        super().__init__("Rename Workspace", command_id="rename_workspace")
        self.__workspace_controller = workspace_controller
        self.__old_name = workspace_controller._workspace.name
        self.__new_name = name
        self.initialize()

    def _get_modified_state(self) -> typing.Any:
        return self.__workspace_controller._project.modified_state

    def _set_modified_state(self, modified_state: typing.Any) -> None:
        self.__workspace_controller._project.modified_state = modified_state

    def _perform(self) -> None:
        self.__workspace_controller._workspace.name = self.__new_name

    def _undo(self) -> None:
        self.__workspace_controller._workspace.name = self.__old_name

    def _redo(self) -> None:
        self.perform()


class CloneWorkspaceCommand(Undo.UndoableCommand):
    def __init__(self, workspace_controller: Workspace, name: str):
        super().__init__("Clone Workspace", command_id="clone_workspace")
        self.__workspace_controller = workspace_controller
        self.__workspace_layout_uuid = workspace_controller._workspace.uuid
        self.__new_name = name
        # captured from the clone itself on undo, so that a subsequent redo restores that exact
        # workspace rather than building an approximation of it.
        self.__new_workspace_dict: Persistence.PersistentDictType | None = None
        self.initialize()

    def _get_modified_state(self) -> typing.Any:
        return self.__workspace_controller._project.modified_state

    def _set_modified_state(self, modified_state: typing.Any) -> None:
        self.__workspace_controller._project.modified_state = modified_state

    def _perform(self) -> None:
        if self.__new_workspace_dict is not None:
            new_workspace = self.__workspace_controller.new_workspace_from_dict(self.__new_workspace_dict)
        else:
            # a clone copies everything about the source workspace except its identity and its
            # timestamps; dropping 'created' and 'modified' keeps the clone sorted as newly created.
            new_workspace_dict = dict(self.__workspace_controller._workspace.write_to_dict())
            new_workspace_dict.pop("uuid", None)
            new_workspace_dict.pop("workspace_id", None)
            new_workspace_dict.pop("created", None)
            new_workspace_dict.pop("modified", None)
            new_workspace_dict["name"] = self.__new_name
            new_workspace = self.__workspace_controller.new_workspace_from_dict(new_workspace_dict)
        self.__workspace_controller._change_workspace(new_workspace)

    def _undo(self) -> None:
        new_workspace = self.__workspace_controller._workspace
        workspace_layout = self.__workspace_controller.get_workspace_layout_by_uuid(self.__workspace_layout_uuid)
        assert workspace_layout
        self.__new_workspace_dict = new_workspace.write_to_dict()
        self.__workspace_controller._change_workspace(workspace_layout)
        self.__workspace_controller._project.remove_item("workspaces", new_workspace)

    def _redo(self) -> None:
        self.perform()


class ChangeWorkspaceContentsCommand(Undo.UndoableCommand):
    def __init__(self, workspace_controller: Workspace, title: str, old_workspace_layout: typing.Optional[Persistence.PersistentDictType] = None, *, command_id: str | None = None):
        super().__init__(title, command_id=command_id)
        self.__workspace_controller = workspace_controller
        self.__old_workspace_layout = old_workspace_layout if old_workspace_layout else workspace_controller.deconstruct()
        self.__new_workspace_layout: typing.Optional[Persistence.PersistentDictType] = None
        self.initialize()

    @property
    def _old_workspace_layout(self) -> typing.Optional[Persistence.PersistentDictType]:
        return self.__old_workspace_layout

    def _get_modified_state(self) -> typing.Any:
        return self.__workspace_controller._project.modified_state

    def _set_modified_state(self, modified_state: typing.Any) -> None:
        self.__workspace_controller._project.modified_state = modified_state

    def _undo(self) -> None:
        self.__new_workspace_layout = self.__workspace_controller.deconstruct()
        self.__workspace_controller.reconstruct(self.__old_workspace_layout)

    def _redo(self) -> None:
        assert self.__new_workspace_layout is not None
        self.__workspace_controller.reconstruct(self.__new_workspace_layout)


class Workspace:
    """
        The Workspace object keeps the overall layout of the window. It contains
        root item which contains tab groups arranged into boxes (rows and columns).
        The boxes contain other boxes or tab groups. Tab groups contain tabs which contain
        a single panel.

        The Workspace is able to save/restore itself from a text stream. It is also able to
        record changes to the workspace from the enclosing application. When restoring its
        layout, it is able to handle cases where the size/shape of the window is different
        from its original size/shape when saved.
    """

    def __init__(self, document_controller: DocumentController.DocumentController, workspace_id: str):
        self.__document_controller_weakref = weakref.ref(document_controller)

        self.ui = document_controller.ui

        self.workspace_manager = WorkspaceManager()

        self.workspace_id = workspace_id

        self.dock_panels: typing.List[Panel.Panel] = []
        self.__display_panels: typing.List[DisplayPanel.DisplayPanel] = []
        self.display_panel_content_changed_event = Event.Event()
        self.__display_panel_display_items_changed_event_listeners: typing.List[Event.EventListener] = list()

        self.__canvas_item = typing.cast(CanvasItem.CanvasItemComposition, None)

        # create the root element
        root_widget = self.ui.create_column_widget(properties={"min-width": 640, "min-height": 480})
        self.__content_column = self.ui.create_column_widget()
        self.message_column = self.ui.create_column_widget()
        self.filter_panel = self.workspace_manager.create_filter_panel(document_controller)
        self.filter_row = self.filter_panel.widget
        self.image_row = self.ui.create_column_widget()
        self.__content_column.add(self.message_column)
        self.__content_column.add(self.filter_row)
        self.__content_column.add(self.image_row, fill=True)
        self.filter_row.visible = False
        root_widget.add(self.__content_column)

        self.__message_boxes: typing.Dict[str, UserInterface.BoxWidget] = dict()

        # configure the document window (central widget)
        document_controller.attach_widget(root_widget)

        # the open state of each dock panel, by panel id, as the command log last recorded it. it is None until the window's
        # opening line is written and again after its closing line, so that changes made while the window is built and its
        # layout restored are not written. it is used only on the main thread, where the open state changes are reported.
        self.__command_log_panel_open_states: dict[str, bool] | None = None

        # the listeners to each dock panel's open state, held as long as the dock panels.
        self.__dock_panel_is_open_changed_listeners: list[Event.EventListener] = list()

        visible_panels = []
        if self.workspace_id == "library":
            visible_panels = ["toolbar-panel", "data-panel", "histogram-panel", "info-panel", "inspector-panel"]

        self.create_panels(visible_panels)

        self.__workspace: typing.Optional[WorkspaceLayout.WorkspaceLayout] = None
        self.__change_splitter_command: typing.Optional[Undo.UndoableCommand] = None
        self.__change_splitter_splits: typing.List[float] = list()

        self.property_changed_event = Event.Event()

    def close(self) -> None:
        for message_box_widget in copy.copy(list(self.__message_boxes.values())):
            self.message_column.remove(message_box_widget)
        self.__message_boxes.clear()
        self.__display_panels = list()
        self.__display_panel_display_items_changed_event_listeners = list()
        self.__canvas_item = typing.cast(CanvasItem.CanvasItemComposition, None)
        self.__workspace = None
        self.__command_log_panel_open_states = None
        self.__dock_panel_is_open_changed_listeners = list()
        for dock_panel in self.dock_panels:
            dock_panel.close()
        self.__content_column = typing.cast(typing.Any, None)
        self.filter_row = typing.cast(typing.Any, None)
        self.image_row = typing.cast(typing.Any, None)
        self.document_controller.detach_widget()

    @property
    def display_panels(self) -> typing.Sequence[DisplayPanel.DisplayPanel]:
        return self.__display_panels

    def __insert_display_panel(self, index: int, display_panel: DisplayPanel.DisplayPanel) -> None:
        self.__display_panels.insert(index, display_panel)

        # when display panel contents change, write the layout to persistent storage
        display_panel.on_contents_changed = self.__sync_layout

        def handle_display_items_changed() -> None:
            self.display_panel_content_changed_event.fire(display_panel)

        self.__display_panel_display_items_changed_event_listeners.insert(index, display_panel.display_items_changed_event.listen(handle_display_items_changed))

    def __remove_display_panel_at_index(self, index: int) -> None:
        self.__display_panel_display_items_changed_event_listeners.pop(index).close()
        display_panel = self.__display_panels.pop(index)
        display_panel.on_contents_changed = None

    @property
    def dock_widgets(self) -> typing.List[UserInterface.DockWidget]:
        if self.dock_panels:
            return list(dock_panel.dock_widget for dock_panel in self.dock_panels)
        return list()

    def periodic(self) -> None:
        for dock_panel in self.dock_panels:
            with Process.audit(f"dock_panel.{dock_panel.panel_id}"):
                dock_panel.periodic()

    def write_window_opened_to_command_log(self) -> None:
        """Write the window's opening line, listing its open panels, to the command log, and start writing each panel opened or closed.

        Call it once the window is shown with its layout restored. It does nothing while the window's panels are already being written.
        """
        if self.__command_log_panel_open_states is None:
            self.__command_log_panel_open_states = {dock_panel.panel_id: dock_panel.dock_widget.is_open for dock_panel in self.dock_panels}
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.WINDOW, "window opened", details=self.__command_log_open_panels_text.strip())

    def write_window_closed_to_command_log(self) -> None:
        """Write the window's closing line, listing its open panels, to the command log, and stop writing each panel opened or closed.

        Call it when the window is about to close. A panel change which has not been reported yet is written before the closing line. It
        does nothing unless the window's opening line was written.
        """
        if self.__command_log_panel_open_states is not None:
            for dock_panel in self.dock_panels:
                self.__handle_dock_panel_is_open_changed(dock_panel.panel_id, dock_panel.dock_widget.is_open)
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.WINDOW, "window closed", details=self.__command_log_open_panels_text.strip())
            self.__command_log_panel_open_states = None

    @property
    def __command_log_open_panels_text(self) -> str:
        # the text after the colon of a window line: a space and the sorted ids of the panels recorded as open, separated by
        # commas, or nothing when none is open.
        open_states = self.__command_log_panel_open_states or dict()
        open_panel_ids = sorted(panel_id for panel_id, is_open in open_states.items() if is_open)
        return f" {', '.join(open_panel_ids)}" if open_panel_ids else str()

    def __handle_dock_panel_is_open_changed(self, panel_id: str, is_open: bool) -> None:
        # write a panel's change while the window's panels are being written, when it differs from the state last written for it.
        open_states = self.__command_log_panel_open_states
        if open_states is not None and open_states.get(panel_id) != is_open:
            open_states[panel_id] = is_open
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.PANEL, "panel opened" if is_open else "panel closed", identifier=panel_id)

    def restore_geometry_state(self) -> typing.Tuple[str, str]:
        geometry = self.ui.get_persistent_string(f"Workspace/{self.workspace_id}/Geometry")
        state = self.ui.get_persistent_string(f"Workspace/{self.workspace_id}/State")
        return geometry, state

    def save_geometry_state(self, geometry: str, state: str) -> None:
        self.ui.set_persistent_string(f"Workspace/{self.workspace_id}/Geometry", geometry)
        self.ui.set_persistent_string(f"Workspace/{self.workspace_id}/State", state)

    @property
    def document_controller(self) -> DocumentController.DocumentController:
        document_controller = self.__document_controller_weakref()
        assert document_controller
        return document_controller

    @property
    def document_model(self) -> DocumentModel.DocumentModel:
        assert self.document_controller
        return self.document_controller.document_model

    @property
    def _project(self) -> Project.Project:
        return self.document_controller.project

    @property
    def _canvas_item(self) -> CanvasItem.CanvasItemComposition:
        return self.__canvas_item

    def _find_dock_panel(self, dock_panel_id: str) -> typing.Optional[Panel.Panel]:
        for dock_panel in self.dock_panels:
            if dock_panel.panel_id == dock_panel_id:
                return dock_panel
        return None

    def create_panels(self, visible_panels: typing.Optional[typing.List[str]] = None) -> None:
        # get the document controller
        document_controller = self.document_controller

        # load the custom panels
        custom_panels_str = self.ui.get_persistent_string(f"Workspace/{self.workspace_id}/CustomPanels", "{}")
        try:
            custom_panels_dict = json.loads(custom_panels_str)
        except Exception as e:
            custom_panels_dict = dict()
        Panel.PanelManager().load(custom_panels_dict)

        # add registered panels
        for panel_id in Panel.PanelManager().panel_ids:
            title, positions, position, properties = Panel.PanelManager().get_panel_info(panel_id)
            if position != "central" and Panel.PanelManager().is_panel_enabled(panel_id):
                dock_panel = self.create_panel(document_controller, panel_id, title, positions, position, properties)
                if dock_panel:  # could have failed to create due to exception
                    if visible_panels is None or panel_id in visible_panels:
                        dock_panel.show()
                    else:
                        dock_panel.hide()

    def create_panel(self, document_controller: DocumentController.DocumentController, panel_id: str, title: str,
                     positions: typing.Sequence[str], position: str,
                     properties: typing.Optional[Persistence.PersistentDictType]) -> typing.Optional[Panel.Panel]:
        try:
            panel = Panel.PanelManager().create_panel_content(document_controller, panel_id, title, positions, position, properties)
            assert panel is not None, f"panel is None [{panel_id}]"
            assert panel.widget is not None, f"panel widget is None [{panel_id}]"
            self.dock_panels.append(panel)
            self.__dock_panel_is_open_changed_listeners.append(panel.dock_widget.is_open_changed_event.listen(functools.partial(self.__handle_dock_panel_is_open_changed, panel.panel_id)))
            return panel
        except Exception as e:
            import traceback
            print("Exception creating panel '" + panel_id + "': " + str(e))
            traceback.print_exc()
            traceback.print_stack()
            return None

    def display_display_item_in_display_panel(self, display_item: DisplayItem.DisplayItem, display_panel_id: str) -> None:
        for display_panel in self.__display_panels:
            if display_panel.display_panel_id == display_panel_id:
                display_panel.set_display_panel_display_item(display_item)
                # the layout has changed, write it to persistent storage
                self.__sync_layout()

    def _construct(self, desc: Persistence.PersistentDictType, display_panels: typing.List[DisplayPanel.DisplayPanel]) -> typing.Tuple[typing.Optional[CanvasItem.AbstractCanvasItem], typing.Optional[DisplayPanel.DisplayPanel]]:
        selected_display_panel = None
        type = desc["type"]
        container = None
        item = None
        def _post_children_adjust() -> None: pass
        post_children_adjust = _post_children_adjust
        if type == "splitter":
            splitter_canvas_item = CanvasItem.SplitterCanvasItem(orientation=_swap_orientation(desc.get("orientation")))
            splitter_canvas_item.collapsible = False
            splitter_canvas_item.on_splits_will_change = functools.partial(self._splits_will_change, splitter_canvas_item)
            splitter_canvas_item.on_splits_changed = functools.partial(self._splits_did_change, splitter_canvas_item)
            def splitter_post_children_adjust() -> None:
                splits = desc.get("splits")
                if splits is not None:
                    splitter_canvas_item.splits = splits
            post_children_adjust = splitter_post_children_adjust
            container = splitter_canvas_item
        elif type == "image":
            # note: display panels constructed here will eventually get added with __insert_display_panel
            display_panel = DisplayPanel.DisplayPanel(self.document_controller, desc)
            display_panels.append(display_panel)
            if desc.get("selected", False):
                selected_display_panel = display_panel
            item = display_panel
        if container:
            children = desc.get("children", list())
            for child_desc in children:
                child_canvas_item, child_selected_display_panel = self._construct(child_desc, display_panels)
                if child_canvas_item:
                    container.add_canvas_item(child_canvas_item)
                selected_display_panel = child_selected_display_panel if child_selected_display_panel else selected_display_panel
            post_children_adjust()
            return container, selected_display_panel
        return item, selected_display_panel

    def deconstruct(self) -> Persistence.PersistentDictType:
        return self._deconstruct(self.__canvas_item.canvas_items[0])

    def reconstruct(self, d: Persistence.PersistentDictType) -> None:
        display_panels: typing.List[DisplayPanel.DisplayPanel] = list()
        selected_display_panel = self._reconstruct(d, self.__canvas_item, self.__canvas_item.canvas_items[0], display_panels)
        while len(self.__display_panels) > 0:
            self.__remove_display_panel_at_index(0)
        for display_panel in display_panels:
            self.__insert_display_panel(len(self.__display_panels), display_panel)
        self.document_controller.selected_display_panel = selected_display_panel

    def _reconstruct(self, d: Persistence.PersistentDictType, container: CanvasItem.CanvasItemComposition, canvas_item: CanvasItem.AbstractCanvasItem, display_panels: typing.List[DisplayPanel.DisplayPanel]) -> typing.Optional[DisplayPanel.DisplayPanel]:
        selected_display_panel = None
        type = d["type"]
        if type == "splitter":
            if isinstance(canvas_item, CanvasItem.SplitterCanvasItem) and canvas_item.orientation == _swap_orientation(d.get("orientation", None)):
                canvas_item_container = canvas_item
                children = d.get("children", list())
                if len(children) == len(canvas_item_container.canvas_items):
                    for child_desc, child_canvas_item in zip(children, canvas_item_container.canvas_items):
                        child_selected_display_panel = self._reconstruct(child_desc, canvas_item_container,
                                                                         child_canvas_item, display_panels)
                        selected_display_panel = child_selected_display_panel if child_selected_display_panel else selected_display_panel
                    splits = d.get("splits")
                    if splits is not None:
                        canvas_item_container.splits = splits
                    return selected_display_panel
            # fall through
            new_canvas_item, selected_display_panel = self._construct(d, display_panels)
            if new_canvas_item:
                container.replace_canvas_item(canvas_item, new_canvas_item)
            return selected_display_panel
        elif type == "image":
            if isinstance(canvas_item, DisplayPanel.DisplayPanel):
                display_panel = canvas_item
                display_panels.append(display_panel)
                display_panel.change_display_panel_content(d)
                if d.get("selected", False):
                    selected_display_panel = display_panel
                return selected_display_panel
            # fall through
            new_canvas_item, selected_display_panel = self._construct(d, display_panels)
            if new_canvas_item:
                container.replace_canvas_item(canvas_item, new_canvas_item)
            return selected_display_panel
        return selected_display_panel

    def __get_display_panel_by_canvas_item(self, canvas_item: CanvasItem.AbstractCanvasItem) -> typing.Optional[DisplayPanel.DisplayPanel]:
        for display_panel in self.__display_panels:
            if display_panel == canvas_item:
                return display_panel
        return None

    def get_display_panel_by_uuid(self, display_panel_uuid: uuid.UUID) -> typing.Optional[DisplayPanel.DisplayPanel]:
        for display_panel in self.__display_panels:
            if display_panel.uuid == display_panel_uuid:
                return display_panel
        return None

    def _deconstruct(self, canvas_item: CanvasItem.AbstractCanvasItem) -> Persistence.PersistentDictType:
        if isinstance(canvas_item, CanvasItem.SplitterCanvasItem):
            children = [self._deconstruct(child_canvas_item) for child_canvas_item in canvas_item.canvas_items]
            orientation = _swap_orientation(canvas_item.orientation)
            assert orientation is not None
            d = create_splitter_desc(orientation, canvas_item.splits, children)
            return d
        if isinstance(canvas_item, DisplayPanel.DisplayPanel):
            display_panel = canvas_item
            d = create_image_desc()
            if display_panel._is_selected():
                d["selected"] = True
            d.update(display_panel.save_contents())
            return d
        return dict()

    @property
    def _workspace(self) -> WorkspaceLayout.WorkspaceLayout:
        assert self.__workspace
        return self.__workspace

    @property
    def _workspace_layout(self) -> Persistence.PersistentDictType:
        return self.deconstruct()

    def close_display_panels(self, display_panels: typing.Sequence[DisplayPanel.DisplayPanel]) -> None:
        command = ChangeWorkspaceContentsCommand(self, _("Close Display Panel"), command_id="close_display_panel")
        for display_panel in display_panels:
            if len(self.__display_panels) > 1:
                self._remove_display_panel(display_panel, None)
        self.document_controller.push_undo_command(command)

    def clear_display_panels(self, display_panels: typing.Sequence[DisplayPanel.DisplayPanel], title: str) -> None:
        command = ChangeWorkspaceContentsCommand(self, title, command_id="clear_display_panel")
        d = {"type": "image", "display-panel-type": "empty-display-panel"}
        for display_panel in display_panels:
            display_panel.change_display_panel_content(d)
        self.document_controller.push_undo_command(command)

    def select_sibling_display_panels(self, display_panels: typing.Sequence[DisplayPanel.DisplayPanel]) -> None:
        select_display_panels = list(display_panels)

        def append_child_display_panels(splitter_canvas_item: CanvasItem.SplitterCanvasItem,
                                        display_panels: typing.List[DisplayPanel.DisplayPanel]) -> None:
            for canvas_item in splitter_canvas_item.canvas_items:
                if isinstance(canvas_item, DisplayPanel.DisplayPanel):
                    if canvas_item not in display_panels:
                        display_panels.append(canvas_item)
                elif isinstance(canvas_item, CanvasItem.SplitterCanvasItem):
                    append_child_display_panels(canvas_item, display_panels)

        def get_ancestor_splitter(display_panel: DisplayPanel.DisplayPanel, display_panels: typing.Sequence[DisplayPanel.DisplayPanel]) -> typing.Optional[CanvasItem.SplitterCanvasItem]:
            container = display_panel.container
            while isinstance(container, CanvasItem.SplitterCanvasItem):
                descendant_display_panels: typing.List[DisplayPanel.DisplayPanel] = list()
                append_child_display_panels(container, descendant_display_panels)
                # check if all descendants are in the initial set of display panels
                if set(descendant_display_panels) - set(display_panels):
                    # not all descendant are selected
                    return container
                container = container.container
            return None

        for display_panel in display_panels:
            splitter_canvas_item = get_ancestor_splitter(display_panel, display_panels)
            if splitter_canvas_item:
                append_child_display_panels(splitter_canvas_item, select_display_panels)

        for display_panel in select_display_panels:
            if display_panel != self.document_controller.selected_display_panel:
                self.document_controller.add_secondary_display_panel(display_panel)

    def switch_to_display_content(self, display_panel: DisplayPanel.DisplayPanel, display_panel_type: str, display_item: typing.Optional[DisplayItem.DisplayItem] = None) -> None:
        d: Persistence.PersistentDictType = {"type": "image", "display-panel-type": display_panel_type}
        if display_item and display_panel_type != "empty-display-panel":
            d["display_item_specifier"] = Persistence.write_persistent_specifier(display_item.uuid)
        command = ChangeWorkspaceContentsCommand(self, _("Replace Display Panel"), command_id="replace_display_panel")
        display_panel.change_display_panel_content(d)
        self.document_controller.push_undo_command(command)

    def change_workspace(self, workspace_layout: WorkspaceLayout.WorkspaceLayout) -> None:
        command = ChangeWorkspaceContentsCommand(self, _("Change Workspace"), command_id="change_workspace")
        self._change_workspace(workspace_layout)
        self.document_controller.push_undo_command(command)

    def _change_workspace(self, workspace_layout: WorkspaceLayout.WorkspaceLayout) -> None:
        assert workspace_layout is not None
        # save the current workspace so we know to fire the property changed event below.
        old_workspace = self.__workspace
        self.__workspace = None
        # remove existing layout and canvas item
        while len(self.__display_panels) > 0:
            self.__remove_display_panel_at_index(0)
        for child in copy.copy(self.image_row.children):
            self.image_row.remove(child)
        # create new layout and canvas item
        self.__canvas_item = CanvasItem.CanvasItemComposition()
        canvas_widget = self.ui.create_canvas_widget(layout_render=CanvasItem.RootLayoutRender)
        canvas_widget.canvas_item.add_canvas_item(self.__canvas_item)
        self._canvas_widget = canvas_widget  # only for testing
        # root canvas item should NOT be focusable or else it will grab focus in cases where no children have it.
        # no point in the root canvas item having focus.
        # self.__canvas_item.focusable = True
        # now construct the workspace
        selected_display_panel = None  # avoids warning
        display_panels: typing.List[DisplayPanel.DisplayPanel]
        try:
            display_panels = list()  # to be populated by _construct
            workspace_layout_d = workspace_layout.layout or dict()
            canvas_item, selected_display_panel = self._construct(workspace_layout_d, display_panels)
            # store the new workspace
            if canvas_item:
                self.__workspace = workspace_layout
                for display_panel in display_panels:
                    self.__insert_display_panel(len(self.__display_panels), display_panel)
                assert self.__canvas_item  # for type checking
                self.__canvas_item.add_canvas_item(canvas_item)
                self.image_row.add(canvas_widget)
        except Exception as e:
            import traceback
            traceback.print_exc()
            traceback.print_stack()
        if self.__workspace == None:  # handle error condition by creating known simple workspace and replacing bad one
            d = create_image_desc()
            d["selected"] = True
            workspace_layout.layout = d
            display_panels = list()  # to be populated by _construct
            canvas_item, selected_display_panel = self._construct(workspace_layout.layout, display_panels)
            # store the new workspace
            if canvas_item:
                self.__workspace = workspace_layout
                for display_panel in display_panels:
                    self.__insert_display_panel(len(self.__display_panels), display_panel)
                assert self.__canvas_item  # for type checking
                self.__canvas_item.add_canvas_item(canvas_item)
                self.image_row.add(canvas_widget)
        self.document_controller.selected_display_panel = selected_display_panel
        self.document_controller.project.workspace_uuid = workspace_layout.uuid
        # fire the property changed event if the workspace layout changed. use the more accurate 'workspace_layout'
        # name until the workspace, workspace controller, and workspace layout naming is cleaned up.
        if old_workspace != workspace_layout:
            self.property_changed_event.fire("workspace_layout")

    def restore(self, workspace_uuid: typing.Optional[uuid.UUID]) -> None:
        """
            Restore the workspace to the given workspace_uuid.

            If workspace_uuid is None then create a new workspace and use it.
        """
        workspace = next((workspace for workspace in self._project.workspaces if workspace.uuid == workspace_uuid), None)
        if workspace is None:
            workspace = self.new_workspace()
        self._change_workspace(workspace)

    def change_to_workspace_id(self, workspace_id: str) -> None:
        workspace = next((workspace for workspace in self._project.workspaces if workspace.workspace_id == workspace_id), None)
        if workspace:
            self.change_workspace(workspace)

    def change_to_previous_workspace(self) -> None:
        workspace_uuid = self.document_controller.project.workspace_uuid
        workspace = next((workspace for workspace in self._project.workspaces if workspace.uuid ==workspace_uuid), None)
        workspace_index = self._project.workspaces.index(workspace)
        workspace_index = (workspace_index - 1) % len(self._project.workspaces)
        self.change_workspace(self._project.workspaces[workspace_index])

    def change_to_next_workspace(self) -> None:
        workspace_uuid = self.document_controller.project.workspace_uuid
        workspace = next((workspace for workspace in self._project.workspaces if workspace.uuid == workspace_uuid), None)
        workspace_index = self._project.workspaces.index(workspace)
        workspace_index = (workspace_index + 1) % len(self._project.workspaces)
        self.change_workspace(self._project.workspaces[workspace_index])

    def new_workspace(self, name: typing.Optional[str] = None, layout: typing.Optional[Persistence.PersistentDictType] = None,
                      workspace_id: typing.Optional[str] = None,
                      index: typing.Optional[int] = None) -> WorkspaceLayout.WorkspaceLayout:
        """ Create a new workspace, insert into document_model, and return it. """
        workspace = WorkspaceLayout.WorkspaceLayout()
        self._project.insert_item("workspaces", index if index is not None else len(self._project.workspaces), workspace)
        d = create_image_desc()
        d["selected"] = True
        workspace.layout = layout if layout is not None else d
        workspace.name = name if name is not None else _("Workspace")
        if workspace_id:
            workspace.workspace_id = workspace_id
        return workspace

    def new_workspace_from_dict(self, d: Persistence.PersistentDictType, index: int | None = None) -> WorkspaceLayout.WorkspaceLayout:
        """ Create a workspace from a full persistent dict, insert into document_model, and return it.

        Unlike new_workspace, this restores every persistent property of the original workspace,
        including its uuid and creation timestamp. Use it when an undo or redo must bring back a
        particular workspace rather than make a similar one.
        """
        workspace = WorkspaceLayout.WorkspaceLayout()
        workspace.begin_reading()
        workspace.read_from_dict(d)
        workspace.finish_reading()
        self._project.insert_item("workspaces", index if index is not None else len(self._project.workspaces), workspace)
        return workspace

    def ensure_workspace(self, name: str, layout: Persistence.PersistentDictType, workspace_id: str) -> None:
        """Looks for a workspace with workspace_id.

        If none is found, create a new one, add it, and change to it.
        """
        workspace = next((workspace for workspace in self._project.workspaces if workspace.workspace_id == workspace_id), None)
        if not workspace:
            workspace = self.new_workspace(name=name, layout=layout, workspace_id=workspace_id)
        self._change_workspace(workspace)

    def get_workspace_layout_by_uuid(self, workspace_layout_uuid: uuid.UUID) -> typing.Optional[WorkspaceLayout.WorkspaceLayout]:
        for workspace_layout in self._project.workspaces:
            if workspace_layout.uuid == workspace_layout_uuid:
                return workspace_layout
        return None

    def pose_tool_tip_box(self, caption: str, timeout: float, message_box_id: typing.Optional[str] = None) -> typing.Optional[UserInterface.BoxWidget]:
        message_box_id = message_box_id if message_box_id else str(uuid.uuid4())
        if message_box_id in self.__message_boxes:
            return None
        accepted_text = '\u274C'
        message_box_widget = self.ui.create_column_widget()  # properties={"stylesheet": "background: #FFD"}
        lock = threading.Lock()
        def remove_box() -> None:
            with lock:
                if message_box_id in self.__message_boxes:
                    self.message_column.remove(message_box_widget)
                    assert message_box_id
                    del self.__message_boxes[message_box_id]

        def accept_button_clicked() -> None:
            remove_box()

        def wait_for_timeout() -> None:
            time.sleep(timeout)
            self.document_controller.queue_task(remove_box)

        accepted_button = self.ui.create_push_button_widget(accepted_text)
        accepted_button.on_clicked = accept_button_clicked
        caption_row = self.ui.create_row_widget()
        caption_row.add_spacing(12)
        caption_row.add(self.ui.create_label_widget(caption))
        caption_row.add_spacing(12)
        caption_row.add(accepted_button)
        caption_row.add_stretch()
        message_box_widget.add_spacing(6)
        message_box_widget.add(caption_row)
        message_box_widget.add_spacing(4)
        self.message_column.add(message_box_widget)
        self.__message_boxes[message_box_id] = message_box_widget
        threading.Thread(target=wait_for_timeout, daemon=True).start()
        setattr(message_box_widget, "remove_now", remove_box)  # argh. type checking.
        return message_box_widget

    def get_workspace_rect(self) -> Geometry.IntRect | None:
        """Get the bounds of the workspace area using the canvas items widget and bounds.

        The rectangle is mapped to the global origin.
        Returns None when the canvas item has invalid bounds or widget.
        """
        root_canvas_item = self._canvas_item
        canvas_widget = root_canvas_item.canvas_widget
        canvas_bounds = root_canvas_item.canvas_bounds
        if canvas_bounds is None or canvas_widget is None:
            return None

        canvas_origin = root_canvas_item.canvas_origin or Geometry.IntPoint(0, 0)
        global_canvas_origin = canvas_widget.map_to_global(canvas_origin)
        return Geometry.IntRect(global_canvas_origin, canvas_bounds.size)

    def handle_drag_enter(self, display_panel: DisplayPanel.DisplayPanel, mime_data: UserInterface.MimeData) -> str:
        if mime_data.has_format(MimeTypes.DISPLAY_ITEM_MIME_TYPE):
            return "copy"
        if mime_data.has_format("text/uri-list"):
            return "copy"
        if mime_data.has_format(MimeTypes.DISPLAY_PANEL_MIME_TYPE):
            return "copy"
        if mime_data.has_format(MimeTypes.DISPLAY_ITEMS_MIME_TYPE):
            return "copy"
        return "ignore"

    def handle_drag_leave(self, display_panel: DisplayPanel.DisplayPanel) -> str:
        return "ignore"

    def handle_drag_move(self, display_panel: DisplayPanel.DisplayPanel, mime_data: UserInterface.MimeData, x: int, y: int) -> str:
        if mime_data.has_format(MimeTypes.DISPLAY_ITEM_MIME_TYPE):
            return "copy"
        if mime_data.has_format("text/uri-list"):
            return "copy"
        if mime_data.has_format(MimeTypes.DISPLAY_PANEL_MIME_TYPE):
            return "copy"
        if mime_data.has_format(MimeTypes.DISPLAY_ITEMS_MIME_TYPE):
            return "copy"
        return "ignore"

    def should_handle_drag_for_mime_data(self, mime_data: UserInterface.MimeData) -> bool:
        return (mime_data.has_format(MimeTypes.DISPLAY_ITEM_MIME_TYPE) or mime_data.has_format("text/uri-list") or
                mime_data.has_format(MimeTypes.DISPLAY_PANEL_MIME_TYPE) or mime_data.has_format(MimeTypes.DISPLAY_ITEMS_MIME_TYPE))

    def handle_drop(self, destination_display_panel: DisplayPanel.DisplayPanel, mime_data: UserInterface.MimeData, region: str, x: int, y: int) -> str:
        """Handle dropping a display panel, display item(s), or external file(s) on a region of a display panel.

        The drop is placed as get_drop_placement decides. Dragged files are imported first, and the grid is sized by the files which imported.
        When dragging a display panel the interaction will move the panel contents into the destination, otherwise it will copy the display items into the destination.
        The replaced_display_panel_content is set on the "move" which will clear the source panel after the drop.
        Returns "move" on success when dragging a display panel, "copy" on success when dragging display items or external files,
        or "ignore" if the drop was not handled, such as when none of the dragged display items exist or none of the files could be imported.
        """
        placement = self.get_drop_placement(destination_display_panel, mime_data, region)
        if not placement:
            return "ignore"  # The dragged display items no longer exist or nothing which can be dropped was dragged
        if placement.file_paths:
            index = len(self.document_model.data_items)
            display_items = self.document_controller.receive_files(placement.file_paths, None, index)
            if not display_items:
                return "ignore"  # None of the files could be imported
            placement = dataclasses.replace(placement, layout_shape=self.get_split_for_selection(len(display_items)), display_items=tuple(display_items), file_paths=tuple())
        self.__apply_drop_placement(destination_display_panel, placement)
        return "move" if placement.panel_contents is not None else "copy"

    def get_drop_placement(self, display_panel: DisplayPanel.DisplayPanel, mime_data: UserInterface.MimeData, region: str) -> DisplayPanel.DisplayPanelDropPlacement | None:
        """Return where dropping the mime data on the region of the display panel would put the dragged content.

        The source can be a display panel, one or more display items, or one or more external files, in that order of precedence.
        A single display item replaces the display panel's content, or goes into a new display panel when the region is "left", "right", "top" or "bottom".
        On the "plus" region a single display item is added as a layer when the display panel provides a "plus" region for it.
        Multiple display items or files are placed in a grid which replaces the display panel, or which goes into a new display panel at an edge region.
        Nothing is imported or changed, so the layout for files counts every dragged file, including any which later fail to import.
        Returns None when nothing which can be dropped was dragged, such as when none of the dragged display items exist.
        """
        display_items: typing.Sequence[DisplayItem.DisplayItem] = tuple()
        file_paths: typing.Sequence[str] = tuple()
        panel_contents: typing.Mapping[str, typing.Any] | None = None
        if mime_data.has_format(MimeTypes.DISPLAY_PANEL_MIME_TYPE):
            panel_display_item, details = MimeTypes.mime_data_get_panel(mime_data, self.document_model)
            display_items = (panel_display_item,) if panel_display_item else tuple()
            panel_contents = types.MappingProxyType(details)
        elif mime_data.has_format(MimeTypes.DISPLAY_ITEMS_MIME_TYPE):
            display_items = MimeTypes.mime_data_get_display_items(mime_data, self.document_model)
        elif mime_data.has_format(MimeTypes.DISPLAY_ITEM_MIME_TYPE):
            display_item = MimeTypes.mime_data_get_display_item(mime_data, self.document_model)
            display_items = (display_item,) if display_item else tuple()
        elif mime_data.has_format("text/uri-list"):
            file_paths = mime_data.file_paths

        if not display_items and not file_paths and panel_contents is None:
            return None

        # The display panel decides whether a display item can be added as a layer, through its "plus" drop region.
        if region == "plus" and len(display_items) == 1 and "plus" in display_panel.get_drop_regions_map(display_items[0]):
            drop_type = DisplayPanel.DisplayPanelDropType.COMPOSITE
        elif region in ("left", "right", "top", "bottom"):
            drop_type = DisplayPanel.DisplayPanelDropType.INSERT
        else:
            drop_type = DisplayPanel.DisplayPanelDropType.REPLACE
        layout_shape = self.get_split_for_selection(len(display_items) + len(file_paths))
        return DisplayPanel.DisplayPanelDropPlacement(drop_type, region, layout_shape, tuple(display_items), tuple(file_paths), panel_contents)

    def __apply_drop_placement(self, display_panel: DisplayPanel.DisplayPanel, placement: DisplayPanel.DisplayPanelDropPlacement) -> None:
        """Change the display panel as the placement describes and push the undo command."""
        display_items = placement.display_items
        if placement.drop_type == DisplayPanel.DisplayPanelDropType.COMPOSITE and display_panel.handle_drop_display_item(placement.region, display_items[0]):
            return
        command: Undo.UndoableCommand
        if placement.layout_shape != (1, 1):
            command = ChangeWorkspaceContentsCommand(self, _("Split Display Panel"))
            self.split_panel_and_insert_display_items(display_panel, display_items, placement.layout_shape, placement.region)
        else:
            # Prefer the panel contents over its display item when a display panel is dragged
            panel_contents = dict(placement.panel_contents) if placement.panel_contents is not None else None
            display_item = display_items[0] if display_items and panel_contents is None else None
            if placement.drop_type == DisplayPanel.DisplayPanelDropType.INSERT:
                command = self.insert_display_panel(display_panel, placement.region, display_item, panel_contents)
            else:
                command = self.__replace_displayed_display_item(display_panel, display_item, panel_contents)
        self.document_controller.push_undo_command(command)

    def _replace_displayed_display_item(self, display_panel: DisplayPanel.DisplayPanel,
                                        display_item: typing.Optional[DisplayItem.DisplayItem],
                                        d: typing.Optional[Persistence.PersistentDictType] = None) -> Undo.UndoableCommand:
        return self.__replace_displayed_display_item(display_panel, display_item, d)

    def __replace_displayed_display_item(self, display_panel: DisplayPanel.DisplayPanel,
                                         display_item: typing.Optional[DisplayItem.DisplayItem],
                                         d: typing.Optional[Persistence.PersistentDictType] = None) -> Undo.UndoableCommand:
        """ Used in drag/drop support. """
        if self.document_controller.replaced_display_panel_content_flag:
            self.document_controller.replaced_display_panel_content = display_panel.save_contents()
        command = ChangeWorkspaceContentsCommand(self, _("Replace Display Panel"), command_id="replace_display_panel")
        if display_item:
            display_panel.set_display_panel_display_item(display_item, detect_controller=True)
        elif d is not None:
            display_panel.change_display_panel_content(d)
        display_panel.request_focus()

        # the layout has changed, write it to persistent storage
        self.__sync_layout()

        return command

    def insert_display_panel(self, display_panel: DisplayPanel.DisplayPanel, region: str,
                             display_item: typing.Optional[DisplayItem.DisplayItem] = None,
                             d: typing.Optional[Persistence.PersistentDictType] = None, new_uuid: typing.Optional[uuid.UUID] = None,
                             new_splits: typing.Optional[typing.List[float]] = None) -> Undo.UndoableCommand:
        assert self.__workspace
        if self.document_controller.replaced_display_panel_content_flag:
            self.document_controller.replaced_display_panel_content = {"uuid": display_panel.uuid, "identifier": display_panel.identifier}
        command = ChangeWorkspaceContentsCommand(self, _("Split Display Panel"), command_id="split_display_panel")
        self._insert_display_panel(display_panel, region, display_item, d, new_uuid, new_splits)
        return command

    def _insert_display_panel(self, display_panel: DisplayPanel.DisplayPanel, region: str,
                              display_item: typing.Optional[DisplayItem.DisplayItem], d: typing.Optional[Persistence.PersistentDictType],
                              new_uuid: typing.Optional[uuid.UUID],
                              new_splits: typing.Optional[typing.List[float]] = None) -> typing.Tuple[typing.Optional[typing.List[float]], typing.Optional[DisplayPanel.DisplayPanel]]:
        assert isinstance(display_panel, DisplayPanel.DisplayPanel)
        orientation = "horizontal" if region in ("left", "right") else "vertical"
        new_display_panel = None
        container = display_panel.container
        assert container
        # record old splits for undo if modifying an existing splitter; otherwise removing the display panel is trivial
        old_splits = list(container.splits) if isinstance(container, CanvasItem.SplitterCanvasItem) and container.orientation == orientation else None
        # always wrap target panel in new splitter. this makes it easier to close splitters without affecting other layout.
        splitter_canvas_item = CanvasItem.SplitterCanvasItem(orientation=orientation)
        splitter_canvas_item.collapsible = False
        splitter_canvas_item.on_splits_will_change = functools.partial(self._splits_will_change, splitter_canvas_item)
        splitter_canvas_item.on_splits_changed = functools.partial(self._splits_did_change, splitter_canvas_item)
        container.wrap_canvas_item(display_panel, splitter_canvas_item)
        container = splitter_canvas_item
        index = container.canvas_items.index(display_panel)
        if isinstance(container, CanvasItem.SplitterCanvasItem):
            # modify the existing splitter
            splits = list(container.splits)
            old_split = container.splits[index] if not new_splits else 0.0
            new_index_adj = 1 if region == "right" or region == "bottom" else 0
            new_display_panel = DisplayPanel.DisplayPanel(self.document_controller, dict(), new_uuid)
            self.__insert_display_panel(self.__display_panels.index(display_panel) + new_index_adj, new_display_panel)
            if display_item:
                new_display_panel.set_display_panel_display_item(display_item, detect_controller=True)
            elif d is not None:
                new_display_panel.change_display_panel_content(d)
            container.insert_canvas_item(index + new_index_adj, new_display_panel)
            self.document_controller.selected_display_panel = new_display_panel
            # adjust the splits
            if new_splits:
                container.splits = copy.copy(new_splits)
            else:
                # splits = list(container.splits)
                splits[index] = old_split * 0.5
                splits.insert(index, old_split * 0.5)
                splits[index] = old_split * 0.5
                splits[index + 1] = old_split * 0.5
                container.splits = splits
            new_display_panel.request_focus()

        # the layout has changed, write it to persistent storage
        self.__sync_layout()

        return old_splits, new_display_panel

    def remove_display_panel(self, display_panel: DisplayPanel.DisplayPanel,
                             splits: typing.Optional[typing.List[float]] = None) -> Undo.UndoableCommand:
        assert self.__workspace
        command = ChangeWorkspaceContentsCommand(self, _("Remove Display Panel"), command_id="remove_display_panel")
        self._remove_display_panel(display_panel, splits)
        return command

    def _remove_display_panel(self, display_panel: DisplayPanel.DisplayPanel,
                              splits: typing.Optional[typing.List[float]]) -> typing.Tuple[typing.Optional[DisplayPanel.DisplayPanel], typing.Optional[typing.List[float]], str]:
        # first make sure the display panel has no content
        display_panel.change_display_panel_content({"type": "image", "display-panel-type": "empty-display-panel"})
        # now remove it
        container = display_panel.container
        region_id = str()
        old_display_panel: typing.Optional[DisplayPanel.DisplayPanel] = None
        old_splits: typing.Optional[typing.List[float]] = None
        if isinstance(container, CanvasItem.SplitterCanvasItem):
            old_splits = list(container.splits)
            if display_panel in container.canvas_items:
                if len(container.canvas_items) > 1:
                    # configure the redo
                    display_panel_index = container.canvas_items.index(display_panel)
                    if display_panel_index > 0:
                        old_display_panel = typing.cast(DisplayPanel.DisplayPanel, container.canvas_items[display_panel_index - 1])
                        region_id = "right" if container.orientation == "horizontal" else "bottom"
                    else:
                        old_display_panel = typing.cast(DisplayPanel.DisplayPanel, container.canvas_items[1])
                        region_id = "left" if container.orientation == "horizontal" else "top"
                self.__remove_display_panel_at_index(self.__display_panels.index(display_panel))
                container.remove_canvas_item(display_panel)
                if len(container.canvas_items) == 1:
                    container.unwrap_canvas_item(container.canvas_items[0])
                else:
                    if splits is not None:
                        container.splits = copy.copy(splits)

        # the layout has changed, write it to persistent storage
        self.__sync_layout()

        return old_display_panel, old_splits, region_id

    def apply_layouts(self, primary_display_panel: DisplayPanel.DisplayPanel, display_panels: typing.Sequence[DisplayPanel.DisplayPanel], w: int, h: int) -> list[DisplayPanel.DisplayPanel]:
        """Split each display panel in display_panels to have w by h display panels.

        The primary_display_panel will have the focus set on completion.
        Returns the newly created display panels in the order they appear in the workspace display panels.
        """

        assert self.__workspace

        new_display_panels = list()

        for display_panel in display_panels:
            # find the display panel container
            display_panel_container = display_panel.container
            assert display_panel_container

            row_display_panels = list[DisplayPanel.DisplayPanel]()

            if h > 1:
                # insert the rows
                row_splitter_canvas_item = CanvasItem.SplitterCanvasItem(orientation="vertical")
                row_splitter_canvas_item.collapsible = False
                row_splitter_canvas_item.on_splits_will_change = functools.partial(self._splits_will_change, row_splitter_canvas_item)
                row_splitter_canvas_item.on_splits_changed = functools.partial(self._splits_did_change, row_splitter_canvas_item)
                display_panel_container.wrap_canvas_item(display_panel, row_splitter_canvas_item)
                row_display_panels.append(display_panel)
                last_display_panel = display_panel
                for row in range(1, h):
                    row_display_panel = DisplayPanel.DisplayPanel(self.document_controller, dict())
                    self.__insert_display_panel(self.__display_panels.index(last_display_panel) + 1, row_display_panel)
                    row_display_panels.append(row_display_panel)
                    last_display_panel = row_display_panel
                    row_splitter_canvas_item.insert_canvas_item(row + 1, row_display_panel)
                row_splitter_canvas_item.splits = [1 // h] * h
            else:
                row_display_panels.append(display_panel)

            if w > 1:
                for row_display_panel in row_display_panels:
                    # insert the columns
                    column_splitter_canvas_item = CanvasItem.SplitterCanvasItem(orientation="horizontal")
                    column_splitter_canvas_item.collapsible = False
                    column_splitter_canvas_item.on_splits_will_change = functools.partial(self._splits_will_change, column_splitter_canvas_item)
                    column_splitter_canvas_item.on_splits_changed = functools.partial(self._splits_did_change, column_splitter_canvas_item)
                    row_display_panel_container = row_display_panel.container
                    assert row_display_panel_container
                    row_display_panel_container.wrap_canvas_item(row_display_panel, column_splitter_canvas_item)
                    new_display_panels.append(row_display_panel)
                    last_display_panel = row_display_panel
                    for column in range(1, w):
                        column_display_panel = DisplayPanel.DisplayPanel(self.document_controller, dict())
                        new_display_panels.append(column_display_panel)
                        self.__insert_display_panel(self.__display_panels.index(last_display_panel) + 1, column_display_panel)
                        last_display_panel = column_display_panel
                        column_splitter_canvas_item.insert_canvas_item(column + 1, column_display_panel)
                    column_splitter_canvas_item.splits = [1//w] * w
            else:
                # When no column splits are made, the returned panels need to include the row panels.
                new_display_panels.extend(row_display_panels)

        # the layout has changed, write it to persistent storage
        self.__sync_layout()

        primary_display_panel.request_focus()

        return new_display_panels

    def _splits_will_change(self, splitter_canvas_item: CanvasItem.SplitterCanvasItem) -> None:
        self.__change_splitter_splits = list(splitter_canvas_item.splits)
        self.__change_splitter_command = ChangeWorkspaceContentsCommand(self, _("Change Workspace Contents"), command_id="change_workspace_splits")

    def _splits_did_change(self, splitter_canvas_item: CanvasItem.SplitterCanvasItem) -> None:
        # if the canvas item splits change by way of the user dragging the splitter, write the layout to persistent storage.
        self.__sync_layout()
        if self.__change_splitter_command:
            if splitter_canvas_item.splits != self.__change_splitter_splits:
                self.document_controller.push_undo_command(self.__change_splitter_command)
            else:
                self.__change_splitter_command.close()
            self.__change_splitter_command = None
            self.__change_splitter_splits = list()

    def set_splits(self, splitter_canvas_item: CanvasItem.SplitterCanvasItem, splits: typing.Sequence[float]) -> None:
        # if the splits are set explicitly, write the layout to persistent storage. the splitter canvas will not
        # trigger the splits did change callback.
        splitter_canvas_item.splits = splits
        self.__sync_layout()

    def __sync_layout(self) -> None:
        # ensure that the layout is written to persistent storage
        assert self.__workspace
        self.__workspace.layout = self._deconstruct(self.__canvas_item.canvas_items[0])

    @staticmethod
    def get_split_for_selection(selection_count: int) -> tuple[int, int]:
        """Get a split for the layout that holds the selected items that is approximately a 5:3 ratio.

        Depending on if the division of columns have ceil and floor applied first will affect the final split.
        Both are calculated and the one that will have the least unused panels is returned.
        """
        if selection_count <= 1:
            return 1, 1

        if selection_count > MAX_SPLIT_FROM_SELECTION:
            selection_count = MAX_SPLIT_FROM_SELECTION

        ratio = 0.6
        columns = math.sqrt(selection_count / ratio)

        columns_ceil = math.ceil(columns)
        rows_ceil = math.ceil(selection_count / columns_ceil) if columns_ceil > 0 else 1

        columns_floor = math.floor(columns)
        rows_floor = math.ceil(selection_count / columns_floor) if columns_floor > 0 else 1

        ceil_diff = columns_ceil * rows_ceil - selection_count
        floor_diff = columns_floor * rows_floor - selection_count

        if floor_diff < ceil_diff:
            return columns_floor, rows_floor

        return columns_ceil, rows_ceil

    def split_panel_and_insert_display_items(self, display_panel: DisplayPanel.DisplayPanel,
                                             display_items: typing.Sequence[DisplayItem.DisplayItem],
                                             panel_split: tuple[int, int], region: str = "middle") -> None:
        """Split the display panel into a grid that fits the display items, then populate the new panels with the display items.

        If the region is provided with left, right, top or bottom then the panel will be split in half first before continuing the split and insert on the corresponding panel.
        """
        if region in ("left", "right", "top", "bottom"):  # Insert an empty panel, then use that to split and insert into
            _, new_display_panel = self._insert_display_panel(display_panel, region, None, None, None, None)
            assert new_display_panel
            display_panel = new_display_panel
        horizontal, vertical = panel_split
        # apply_layouts mutates self.display_panels so directly using it would cause recursion, instead pass a new list with the display panel in
        display_panels = self.apply_layouts(display_panel, [display_panel], horizontal, vertical)
        # Populate the display panels with the items. The first panel is the original display panel, so its contents
        # must be fully replaced to close any display panel controller or browser it was showing.
        for display_item, new_display_panel in zip(display_items, display_panels):
            new_display_panel.set_display_panel_display_item(display_item, detect_controller=True)


class WorkspaceManager(metaclass=Utility.Singleton):

    """
        The WorkspaceManager object keeps a list of workspaces and a list of panel
        types. It also creates workspace objects.
        """
    def register_panel(self, panel_class: typing.Type[typing.Any], panel_id: str, name: str,
                       positions: typing.Sequence[str], position: str,
                       properties: typing.Optional[Persistence.PersistentDictType] = None, *, feature_id: str | None = None,
                       is_floating: bool = False) -> None:
        Panel.PanelManager().register_panel(panel_class, panel_id, name, positions, position, properties, feature_id=feature_id, is_floating=is_floating)

    def unregister_panel(self, panel_id: str) -> None:
        Panel.PanelManager().unregister_panel(panel_id)

    def register_filter_panel(self, filter_panel_class: typing.Optional[typing.Callable[[DocumentController.DocumentController], FilterPanel.FilterPanel]]) -> None:
        self.__filter_panel_class = filter_panel_class

    def create_filter_panel(self, document_controller: DocumentController.DocumentController) -> FilterPanel.FilterPanel:
        assert self.__filter_panel_class
        return self.__filter_panel_class(document_controller)

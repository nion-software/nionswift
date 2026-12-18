# standard libraries
import contextlib
import datetime
import logging
import pathlib
import time
import typing
import unittest

# third party libraries
import numpy

# local libraries
from nion.swift import Application
from nion.swift import DataPanel
from nion.swift import DisplayPanel
from nion.swift import Facade
from nion.swift import HistogramPanel
from nion.swift import MimeTypes
from nion.swift import ProjectPanel
from nion.swift.model import DataGroup
from nion.swift.model import DataItem
from nion.swift.test import TestContext
from nion.ui import CanvasItem
from nion.ui import ListCanvasItem
from nion.ui import TestUI
from nion.ui import UserInterface
from nion.ui import Widgets
from nion.utils import Geometry
from nion.utils import ListModel


Facade.initialize()

WidgetType = typing.TypeVar("WidgetType", bound=UserInterface.Widget)


def find_contained_widget(widget: UserInterface.Widget, widget_type: type[WidgetType]) -> WidgetType | None:
    # the first widget of the type, searching the widget and then the widgets it contains, depth first.
    if isinstance(widget, widget_type):
        return widget
    for contained_widget in widget._contained_widgets:
        if found_widget := find_contained_widget(contained_widget, widget_type):
            return found_widget
    return None


def find_collections_canvas_widget(collections_panel: ProjectPanel.CollectionsPanel) -> UserInterface.CanvasWidget:
    # the canvas widget which holds the Collections panel's list, and which receives its clicks and keys.
    list_widget = find_contained_widget(collections_panel.widget, Widgets.ListWidget)
    assert list_widget
    canvas_widget = find_contained_widget(list_widget, UserInterface.CanvasWidget)
    assert canvas_widget
    return canvas_widget


class TestDataPanelClass(unittest.TestCase):

    def setUp(self):
        TestContext.begin_leaks()
        self._test_setup = TestContext.TestSetup()

    def tearDown(self):
        self._test_setup = typing.cast(typing.Any, None)
        TestContext.end_leaks(self)

    def test_data_panel_has_initial_selection(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((4, 4))))
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            document_controller.periodic()
            # data items
            self.assertEqual(1, data_panel._list_canvas_item.canvas_items_count)
            # collections
            self.assertSetEqual({0}, project_panel._collection_selection.indexes)

    # make sure we can delete top level items, and child items
    def test_image_panel_delete(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # data_group
            #   data_item1
            #     data_item1a
            #   data_item2
            #     data_item2a
            #   data_item3
            data_group = DataGroup.DataGroup()
            data_group.title = "data_group"
            document_model.append_data_group(data_group)
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group.append_display_item(display_item1)
            data_item1a = document_model.get_invert_new(display_item1, display_item1.data_item)
            data_item1a.title = "data_item1a"
            display_item1a = document_model.get_display_item_for_data_item(data_item1a)
            data_group.append_display_item(display_item1a)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "data_item2"
            document_model.append_data_item(data_item2)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            data_group.append_display_item(display_item2)
            data_item2a = document_model.get_invert_new(display_item2, display_item2.data_item)
            data_item2a.title = "data_item2a"
            display_item2a = document_model.get_display_item_for_data_item(data_item2a)
            data_group.append_display_item(display_item2a)
            data_item3 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item3.title = "data_item3"
            document_model.append_data_item(data_item3)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item3))
            display_panel = DisplayPanel.DisplayPanel(document_controller, dict())
            with contextlib.closing(display_panel):
                display_panel.set_display_panel_display_item(display_item1)
                data_panel = document_controller.find_dock_panel("data-panel")
                document_controller.select_data_item_in_data_panel(data_item=data_item1)
                document_model.recompute_all()
                document_controller.periodic()
                document_controller.selected_display_panel = display_panel
                # first delete a child of a data item
                self.assertEqual(len(document_model.get_dependent_data_items(data_item1)), 1)
                self.assertEqual(len(data_group.display_items), 5)
                document_controller.select_data_item_in_data_panel(data_item=data_item1a)
                # document_controller.selection.set(3)  # set above by date_item instead
                data_panel._list_canvas_item.handle_delete()
                self.assertEqual(len(document_model.get_dependent_data_items(data_item1)), 0)
                # now delete a child of a data group
                self.assertEqual(len(data_group.display_items), 4)
                document_controller.select_data_item_in_data_panel(data_item=data_item2)
                # document_controller.selection.set(2)  # set above by date_item instead
                data_panel._list_canvas_item.handle_delete()
                self.assertEqual(len(data_group.display_items), 2)

    def test_data_panel_deletes_all_selected_items(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_controller.periodic()
            display_item = document_model.display_items[0]
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            data_panel = document_controller.find_dock_panel("data-panel")
            self.assertEqual(3, len(document_model.data_items))
            document_controller.selection.set_multiple([0, 1, 2])
            document_controller.periodic()
            data_panel._list_canvas_item.handle_delete()
            self.assertEqual(0, len(document_model.data_items))

    def test_delete_key_in_data_panel_after_command_click_deselect_deletes_only_the_selected_item(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(3):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
            document_controller.periodic()
            data_panel = typing.cast(DataPanel.DataPanel, document_controller.find_dock_panel("data-panel"))
            canvas_widget = data_panel.data_view_widget
            canvas_widget.canvas_item.layout_immediate(Geometry.IntSize(width=320, height=480))
            display_items = list(document_controller.filtered_display_items_model.display_items)
            # the items in the list are 80 pixels high. click the first, command-click the second, then command-click the
            # first again to deselect it, leaving the first as the selection's anchor but not selected.
            canvas_widget.simulate_mouse_click(40, 40, CanvasItem.KeyboardModifiers())
            canvas_widget.simulate_mouse_click(40, 120, CanvasItem.KeyboardModifiers(control=True))
            canvas_widget.simulate_mouse_click(40, 40, CanvasItem.KeyboardModifiers(control=True))
            assert canvas_widget.on_key_pressed
            canvas_widget.on_key_pressed(typing.cast(TestUI.UserInterface, document_controller.ui).create_key_by_id("delete"))
            self.assertIn(display_items[0], document_model.display_items)
            self.assertNotIn(display_items[1], document_model.display_items)
            self.assertIn(display_items[2], document_model.display_items)

    def test_data_panel_context_menu_has_no_repeated_separators(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
            document_controller.periodic()
            data_panel = typing.cast(DataPanel.DataPanel, document_controller.find_dock_panel("data-panel"))
            canvas_widget = data_panel.data_view_widget
            canvas_widget.canvas_item.layout_immediate(Geometry.IntSize(width=320, height=480))
            assert canvas_widget.on_context_menu_event
            canvas_widget.on_context_menu_event(40, 40, 40, 40)
            popup = typing.cast(TestUI.UserInterface, document_controller.ui).popup
            assert popup
            repeated_separator_indexes = [index for index, (item, next_item) in enumerate(zip(popup.items, popup.items[1:])) if item.is_separator and next_item.is_separator]
            self.assertEqual([], repeated_separator_indexes)

    # make sure switching between two views containing data items from the same group
    # switch between those data items in the data panel when switching.
    def test_selected_data_item_persistence(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            parent_data_group = DataGroup.DataGroup()
            parent_data_group.title = "parent_data_group"
            data_group = DataGroup.DataGroup()
            data_group.title = "data_group"
            document_model.append_data_group(data_group)
            document_model.append_data_group(parent_data_group)
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item1))
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "data_item2"
            document_model.append_data_item(data_item2)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item2))
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            self.assertSetEqual({0}, project_panel._collection_selection.indexes)
            self.assertSetEqual(set(), document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group, data_item=data_item1)
            self.assertSetEqual({4}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group, data_item=data_item2)
            self.assertSetEqual({4}, project_panel._collection_selection.indexes)
            self.assertSetEqual({1}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group, data_item=data_item1)
            self.assertSetEqual({4}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)

    # make sure switching between two data items in different groups works
    # then make sure the same group is selected if the data item is in multiple groups
    def test_selected_group_persistence(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # create data_item2 earlier than data_item1 so they sort to match old test setup
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "Data 2"
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "Data 1"
            parent_data_group = DataGroup.DataGroup()
            parent_data_group.title = "parent_data_group"
            data_group1 = DataGroup.DataGroup()
            data_group1.title = "Group 1"
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group1.append_display_item(display_item1)
            data_group2 = DataGroup.DataGroup()
            data_group2.title = "Group 2"
            document_model.append_data_item(data_item2)
            data_group2.append_display_item(document_model.get_display_item_for_data_item(data_item2))
            document_model.append_data_group(parent_data_group)
            document_model.append_data_group(data_group1)
            document_model.append_data_group(data_group2)
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            data_panel._request_focus_for_test()
            self.assertSetEqual({0}, project_panel._collection_selection.indexes)
            self.assertEqual(document_controller.selection.indexes, set())
            document_controller.select_data_group_in_data_panel(data_group=data_group1, data_item=data_item1)
            self.assertSetEqual({5}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group2, data_item=data_item2)
            self.assertSetEqual({6}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group1, data_item=data_item1)
            self.assertSetEqual({5}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)
            # now make sure if a data item is in multiple groups, the right one is selected
            data_group2.append_display_item(display_item1)
            document_controller.select_data_group_in_data_panel(data_group=data_group2, data_item=data_item2)
            document_controller.selection.set(1)
            document_controller.select_data_group_in_data_panel(data_group=data_group1, data_item=data_item1)
            document_controller.selection.set(0)
            self.assertEqual(document_controller.selected_data_item, data_item1)
            self.assertSetEqual({5}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group2, data_item=data_item1)
            self.assertSetEqual({6}, project_panel._collection_selection.indexes)
            self.assertSetEqual({1}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group1, data_item=data_item1)
            self.assertEqual(document_controller.selected_data_item, data_item1)
            self.assertSetEqual({5}, project_panel._collection_selection.indexes)
            self.assertSetEqual({0}, document_controller.selection.indexes)
            # now make sure group selections are preserved
            document_controller.select_data_group_in_data_panel(data_group=data_group1, data_item=data_item1)
            document_controller.selection.clear()  # data_group1 now has no data item selected
            self.assertIsNone(document_controller.selected_data_item)
            self.assertSetEqual({5}, project_panel._collection_selection.indexes)
            self.assertSetEqual(set(), document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group2, data_item=data_item1)
            self.assertSetEqual({6}, project_panel._collection_selection.indexes)
            self.assertSetEqual({1}, document_controller.selection.indexes)
            document_controller.select_data_group_in_data_panel(data_group=data_group2)
            self.assertIsNone(document_controller.selected_data_item)
            self.assertSetEqual({6}, project_panel._collection_selection.indexes)
            self.assertSetEqual(set(), document_controller.selection.indexes)
            # make sure root level is handled ok
            document_controller.select_data_group_in_data_panel(data_group=data_group2, data_item=data_item1)
            self.assertSetEqual({6}, project_panel._collection_selection.indexes)
            self.assertSetEqual({1}, document_controller.selection.indexes)

    def test_data_panel_updates_focused_data_item_when_single_item_selected_when_focused(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 2))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 2))))
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._request_focus_for_test()
            document_controller.select_data_item_in_data_panel(document_model.data_items[0])
            self.assertEqual(document_model.data_items[0], document_controller.selected_data_item)
            document_controller.select_data_item_in_data_panel(document_model.data_items[1])
            self.assertEqual(document_model.data_items[1], document_controller.selected_data_item)

    def test_data_panel_clears_selected_data_item_when_multiple_items_selected_when_focused(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 2))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 2))))
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._request_focus_for_test()
            document_controller.select_data_item_in_data_panel(document_model.data_items[0])
            self.assertEqual(document_model.data_items[0], document_controller.selected_data_item)
            document_controller.select_data_items_in_data_panel(document_model.data_items)
            self.assertEqual(None, document_controller.selected_data_item)

    def test_data_panel_clears_selected_data_item_when_clearing_selection_when_focused(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 2))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 2))))
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._request_focus_for_test()
            document_controller.select_data_item_in_data_panel(document_model.data_items[0])
            self.assertEqual(document_model.data_items[0], document_controller.selected_data_item)
            document_controller.select_data_items_in_data_panel([])
            self.assertEqual(None, document_controller.selected_data_item)

    def test_selection_during_operations(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # data_item1
            #   inverted
            # data_item2
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "data_item2"
            document_model.append_data_item(data_item2)
            # finished setting up
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._request_focus_for_test()
            document_controller.select_data_item_in_data_panel(data_item=data_item1)
            # make sure our preconditions are right
            self.assertEqual(document_controller.selected_data_item, data_item1)
            self.assertEqual(len(document_model.get_dependent_data_items(data_item1)), 0)
            # add processing and make sure it appeared
            self.assertEqual(document_controller.selected_data_item, data_item1)
            inverted_data_item = document_controller.processing_invert().data_item
            self.assertEqual(len(document_model.get_dependent_data_items(data_item1)), 1)
            # now make sure data panel shows it as selected
            self.assertEqual(document_controller.selected_data_item, inverted_data_item)
            # switch away and back and make sure selection is still correct
            document_controller.select_data_item_in_data_panel(data_item=data_item2)
            document_controller.select_data_item_in_data_panel(data_item=inverted_data_item)
            self.assertEqual(document_controller.selected_data_item, inverted_data_item)

    def test_existing_item_gets_initially_added_to_binding_data_items(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_group = DataGroup.DataGroup()
            data_group.title = "data_group"
            document_controller.document_model.append_data_group(data_group)
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group.append_display_item(display_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "data_item2"
            document_model.append_data_item(data_item2)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item2))
            filtered_display_items = ListModel.FilteredListModel(items_key="display_items")
            filtered_display_items.container = data_group
            self.assertTrue(display_item1 in filtered_display_items.items)
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.select_data_group_in_data_panel(data_group=data_group, data_item=data_item1)
            filtered_display_items.close()
            filtered_display_items = None

    def test_data_group_data_items_model_should_close_nicely(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_group = DataGroup.DataGroup()
            data_group.title = "data_group"
            document_controller.document_model.append_data_group(data_group)
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group.append_display_item(display_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "data_item2"
            document_model.append_data_item(data_item2)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item2))
            filtered_display_items = ListModel.FilteredListModel(items_key="display_items")
            filtered_display_items.container = data_group
            self.assertTrue(display_item1 in filtered_display_items.items)
            filtered_display_items.close()
            filtered_display_items = None

    def test_data_group_data_items_model_should_replace_data_group_with_itself_without_failing(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_group = DataGroup.DataGroup()
            data_group.title = "data_group"
            document_controller.document_model.append_data_group(data_group)
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group.append_display_item(display_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "data_item2"
            document_model.append_data_item(data_item2)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item2))
            filtered_display_items = ListModel.FilteredListModel(items_key="display_items")
            filtered_display_items.container = data_group
            filtered_display_items.container = data_group
            self.assertTrue(display_item1 in filtered_display_items.items)
            filtered_display_items.close()
            filtered_display_items = None

    def test_add_remove_sync(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # create data group
            data_group = DataGroup.DataGroup()
            data_group.title = "data_group"
            document_controller.document_model.append_data_group(data_group)
            # put three data items in data group
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item1)
            data_item1.title = "data_item1"
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group.append_display_item(display_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item2)
            data_item2.title = "data_item2"
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            data_group.append_display_item(display_item2)
            data_item3 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item3)
            display_item3 = document_model.get_display_item_for_data_item(data_item3)
            data_item3.title = "data_item3"
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item3))
            # set up the data panel
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.select_data_group_in_data_panel(data_group=data_group, data_item=data_item2)
            document_controller.periodic()
            data_panel.periodic()
            # verify assumptions
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 3)
            # delete 2nd item
            data_group.remove_display_item(data_group.display_items[1])
            document_controller.periodic()
            data_panel.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 2)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[0]._canvas_item.title, str(display_item1.title))
            self.assertEqual(data_panel._list_canvas_item.canvas_items[1]._canvas_item.title, str(display_item3.title))
            # insert new item
            data_item4 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item4)
            display_item4 = document_model.get_display_item_for_data_item(data_item4)
            data_item4.title = "data_item4"
            data_group.insert_display_item(1, document_model.get_display_item_for_data_item(data_item4))
            document_controller.periodic()
            data_panel.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 3)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[0]._canvas_item.title, str(display_item1.title))
            self.assertEqual(data_panel._list_canvas_item.canvas_items[1]._canvas_item.title, str(display_item4.title))
            self.assertEqual(data_panel._list_canvas_item.canvas_items[2]._canvas_item.title, str(display_item3.title))

    def test_select_after_receive_files(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item.title = "data_item"
            document_model.append_data_item(data_item)
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._request_focus_for_test()
            self.assertIsNone(document_controller.selected_display_item)
            document_controller.receive_files([pathlib.Path(":/app/scroll_gem.png")], index=0)
            document_controller.periodic()
            self.assertEqual(document_controller.selected_display_item, document_model.display_items[1])

    def test_setting_data_browser_selection_to_multiple_items_via_document_controller_updates_selection_object(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_controller.select_data_items_in_data_panel(document_model.data_items[:-1])
            self.assertEqual({1, 2}, document_controller.selection.indexes)  # items are ordered newest to oldest

    def test_data_panel_remove_group(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_group1 = DataGroup.DataGroup()
            data_group1.title = "data_group1"
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "Green 1"
            document_model.append_data_item(data_item1)
            data_group1.append_display_item(document_model.get_display_item_for_data_item(data_item1))
            document_controller.document_model.append_data_group(data_group1)
            green_group = DataGroup.DataGroup()
            green_group.title = "green_group"
            green_group.append_display_item(document_model.get_display_item_for_data_item(data_item1))
            document_controller.document_model.insert_data_group(0, green_group)
            self.assertEqual(len(green_group.display_items), 1)
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.remove_data_group_from_container(document_controller.document_model.data_groups[0], document_controller.document_model._project)

    def test_data_panel_remove_item_by_key(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_group1 = DataGroup.DataGroup()
            data_group1.title = "data_group1"
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "Green 1"
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_group1.append_display_item(display_item1)
            green_group = DataGroup.DataGroup()
            green_group.title = "green_group"
            green_group.append_display_item(display_item1)
            document_controller.document_model.insert_data_group(0, green_group)
            document_controller.document_model.append_data_group(data_group1)
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.select_data_group_in_data_panel(data_group=data_group1, data_item=data_item1)
            self.assertTrue(display_item1 in data_group1.display_items)
            document_controller.selection.set(0)
            data_panel._list_canvas_item.handle_delete()
            self.assertFalse(display_item1 in data_group1.display_items)

    def test_remove_item_should_remove_children_when_both_parent_and_child_are_selected(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "data_item1"
            document_model.append_data_item(data_item1)
            data_item1a = DataItem.DataItem()
            data_item1a.title = "data_item1a"
            document_model.append_data_item(data_item1a)
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.periodic()
            document_controller.selection.set_multiple([0, 1])
            data_panel._list_canvas_item.handle_delete()

    def test_data_panel_should_save_and_restore_state_when_no_data_group_is_selected(self):
        # TODO: implement data panel save/restore test
        self.assertTrue(True)

    def test_data_items_are_inserted_correctly_when_switching_from_none_to_all_selected(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for i in range(3):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            project_panel._collection_selection.set(2)
            project_panel._collection_selection.set(1)

    def test_display_filter_filters_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for i in range(3):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                data_item.title = "X" if i != 1 else "Y"
                document_model.append_data_item(data_item)
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.periodic()  # changes to filter will be queued. update that here.
            self.assertEqual(len(document_controller.filtered_display_items_model.items), 3)
            document_controller.display_filter = ListModel.TextFilter("title", "Y")
            document_controller.periodic()  # changes to filter will be queued. update that here.
            self.assertEqual(len(document_controller.filtered_display_items_model.items), 1)

    def test_changing_display_limits_causes_display_changed_message(self):
        with TestContext.create_memory_context() as test_context:
            document_model = test_context.create_document_model()
            # necessary to make the thumbnails update in the data panel
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_changed_ref = [False]
            def display_changed():
                display_changed_ref[0] = True
            with contextlib.closing(display_item.display_changed_event.listen(display_changed)):
                display_item.display_data_channels[0].display_limits = (0.25, 0.75)
                self.assertTrue(display_changed_ref[0])

    def test_change_from_group_with_selected_items_to_group_with_no_items_updates_data_items_correctly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # create two data groups
            data_group1 = DataGroup.DataGroup()
            data_group1.title = "data_group1"
            document_model.append_data_group(data_group1)
            data_group2 = DataGroup.DataGroup()
            data_group2.title = "data_group1"
            document_model.append_data_group(data_group2)
            # add items to data group 1
            data_item1a = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1a.title = "data_item1a"
            document_model.append_data_item(data_item1a)
            data_group1.append_display_item(document_model.get_display_item_for_data_item(data_item1a))
            data_item1b = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1b.title = "data_item1a"
            document_model.append_data_item(data_item1b)
            data_group1.append_display_item(document_model.get_display_item_for_data_item(data_item1b))
            # now select the first group in the data panel
            document_controller.select_data_group_in_data_panel(data_group=data_group1)
            data_panel = document_controller.find_dock_panel("data-panel")
            document_controller.selection.set_multiple([0, 1])
            document_controller.select_data_group_in_data_panel(data_group=data_group2)

    def test_change_from_group_with_selected_items_to_all_updates_data_items_correctly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # create two data groups
            data_group1 = DataGroup.DataGroup()
            data_group1.title = "data_group1"
            document_model.append_data_group(data_group1)
            # add items to data group 1
            data_item1a = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1a.title = "data_item1a"
            document_model.append_data_item(data_item1a)
            data_group1.append_display_item(document_model.get_display_item_for_data_item(data_item1a))
            data_item1b = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1b.title = "data_item1a"
            document_model.append_data_item(data_item1b)
            # now select the first group in the data panel
            document_controller.select_data_group_in_data_panel(data_group=data_group1)
            self.assertEqual(len(document_controller.filtered_display_items_model.items), 1)
            document_controller.set_filter(filter_id="all")
            self.assertEqual(len(document_controller.filtered_display_items_model.items), 2)

    def test_change_from_filter_to_group_and_back_and_forth_updates_without_recursion(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # create two data groups
            data_group1 = DataGroup.DataGroup()
            data_group1.title = "data_group1"
            document_model.append_data_group(data_group1)
            data_group2 = DataGroup.DataGroup()
            data_group2.title = "data_group1"
            document_model.append_data_group(data_group2)
            # now select the first group in the data panel
            document_controller.set_filter(filter_id="all")
            document_controller.select_data_group_in_data_panel(data_group=data_group2)

    def test_data_panel_list_contents_resize_properly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            data_panel = document_controller.find_dock_panel("data-panel")
            width = 320
            data_panel._data_list_canvas_item.layout_immediate(Geometry.IntSize(width=width, height=148))
            self.assertEqual(width - 16, data_panel._scroll_area_canvas_item.canvas_bounds.width)
            self.assertEqual(width - 16, data_panel._scroll_area_canvas_item.content.canvas_bounds.width)
            width = 344
            data_panel._data_list_canvas_item.layout_immediate(Geometry.IntSize(width=width, height=148))
            self.assertEqual(width - 16, data_panel._scroll_area_canvas_item.canvas_bounds.width)
            self.assertEqual(width - 16, data_panel._scroll_area_canvas_item.content.canvas_bounds.width)

    def test_data_panel_scroll_bar_works_properly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(10):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._data_list_canvas_item.layout_immediate(Geometry.IntSize(width=320, height=160))
            self.assertEqual(data_panel._scroll_area_canvas_item.content_origin, Geometry.IntPoint(0, 0))
            self.assertEqual(data_panel._scroll_area_canvas_item.content_size, Geometry.IntSize(800, 304))
            data_panel._scroll_bar_canvas_item.simulate_drag((8, 8), (24, 8))
            self.assertEqual(data_panel._scroll_area_canvas_item.content_origin, Geometry.IntPoint(-80, 0))
            self.assertEqual(data_panel._scroll_area_canvas_item.content_size, Geometry.IntSize(800, 304))

    def test_data_panel_draws_thumbnails_only_for_items_scrolled_into_view(self):
        # drawing the thumbnail of every item when a large project loads is slow and uses memory.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(10):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            canvas_size = Geometry.IntSize(width=320, height=160)
            data_panel._data_list_canvas_item.layout_immediate(canvas_size)
            document_controller.periodic()
            item_canvas_items = [grid_flow_item_canvas_item._canvas_item for grid_flow_item_canvas_item in data_panel._list_canvas_item.canvas_items]
            self.assertTrue(item_canvas_items[0]._has_thumbnail_source)
            self.assertFalse(item_canvas_items[-1]._has_thumbnail_source)
            data_panel._scroll_area_canvas_item.update_content_origin(Geometry.IntPoint(y=-10000))
            document_controller.periodic()
            self.assertTrue(item_canvas_items[-1]._has_thumbnail_source)
            end_time = time.monotonic() + 5.0
            while item_canvas_items[-1]._thumbnail is None and time.monotonic() < end_time:
                document_controller.periodic()
                time.sleep(0.01)
            self.assertIsNotNone(item_canvas_items[-1]._thumbnail)

    def test_data_panel_detail_browser_makes_thumbnail_sources_only_for_items_in_view(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(40):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._switch_to_browser_type_for_test("detail")
            data_panel._data_detail_canvas_item.layout_immediate(Geometry.IntSize(width=320, height=160))
            document_controller.periodic()
            item_canvas_items = [grid_flow_item_canvas_item._canvas_item for grid_flow_item_canvas_item in data_panel._detail_canvas_item.canvas_items]
            self.assertTrue(item_canvas_items[0]._has_thumbnail_source)
            self.assertFalse(item_canvas_items[-1]._has_thumbnail_source)

    def test_data_panel_detail_browser_formats_dates_only_for_items_in_view(self):
        # formatting the date of every item when a large project loads is slow.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(40):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._switch_to_browser_type_for_test("detail")
            data_panel._data_detail_canvas_item.layout_immediate(Geometry.IntSize(width=320, height=160))
            document_controller.periodic()
            item_canvas_items = [grid_flow_item_canvas_item._canvas_item for grid_flow_item_canvas_item in data_panel._detail_canvas_item.canvas_items]
            self.assertTrue(item_canvas_items[0]._date_str)
            self.assertFalse(item_canvas_items[-1]._date_str)

    def test_data_panel_detail_item_shows_seconds_at_the_next_changing_update_once_its_data_changes(self):
        # an item which becomes live has to show its seconds at once, even if its date was shown without them.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._switch_to_browser_type_for_test("detail")
            data_panel._data_detail_canvas_item.layout_immediate(Geometry.IntSize(width=320, height=160))
            document_controller.periodic()
            detail_item = data_panel._detail_canvas_item.canvas_items[0]._canvas_item
            detail_item._update_date(detail_item.date_for_sorting_local + datetime.timedelta(minutes=2))
            date_str_before_change = detail_item._date_str
            data_item.set_data(numpy.ones((8, 8), numpy.uint32))
            # stands in for the periodic update each second.
            DataPanel.update_detail_dates_in_view(data_panel._detail_canvas_item, True)
            self.assertTrue(detail_item._is_date_with_seconds)
            self.assertNotEqual(date_str_before_change, detail_item._date_str)

    def test_detail_date_shows_seconds_within_a_minute_and_shorter_forms_for_earlier_dates(self):
        now = datetime.datetime(2026, 11, 9, 15, 30, 45)
        self.assertEqual("jms", DataPanel.get_detail_date_skeleton(now - datetime.timedelta(seconds=59), now))
        self.assertEqual("jm", DataPanel.get_detail_date_skeleton(now - datetime.timedelta(seconds=60), now))
        self.assertEqual("MMMd", DataPanel.get_detail_date_skeleton(datetime.datetime(2026, 11, 8, 23, 59, 0), now))
        self.assertEqual("MMMd", DataPanel.get_detail_date_skeleton(now - datetime.timedelta(weeks=48), now))
        self.assertEqual("yMM", DataPanel.get_detail_date_skeleton(now - datetime.timedelta(weeks=48, seconds=1), now))

    def test_detail_date_of_a_future_item_shows_no_seconds(self):
        # a date ahead of the clock, such as from a clock change or another computer, should not look like it is from now.
        now = datetime.datetime(2026, 11, 9, 15, 30, 45)
        self.assertEqual("jm", DataPanel.get_detail_date_skeleton(now + datetime.timedelta(seconds=30), now))
        self.assertEqual("MMMd", DataPanel.get_detail_date_skeleton(datetime.datetime(2027, 3, 1, 9, 0), now))

    def test_data_panel_detail_item_drops_seconds_from_its_date_once_a_minute_has_passed(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            detail_item = data_panel._detail_canvas_item.canvas_items[0]._canvas_item
            date_local = detail_item.date_for_sorting_local
            detail_item._update_date(date_local + datetime.timedelta(seconds=10))
            date_str_with_seconds = detail_item._date_str
            detail_item._update_date(date_local + datetime.timedelta(seconds=90))
            self.assertFalse(detail_item._is_date_with_seconds)
            self.assertNotEqual(date_str_with_seconds, detail_item._date_str)

    def test_data_panel_list_item_shows_its_date_in_the_user_interface_locale(self):
        # the test user interface has no locale data, so it writes the date in its fixed form.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            list_item = data_panel._list_canvas_item.canvas_items[0]._canvas_item
            self.assertEqual(list_item.date_for_sorting_local.strftime("%a %Y-%m-%d %H:%M:%S"), list_item.datetime_str)

    def test_data_panel_item_tool_tip_shows_its_date_in_the_user_interface_locale(self):
        # the test user interface has no locale data, so it writes the date in its fixed form.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            grid_flow_item_canvas_item = data_panel._list_canvas_item.canvas_items[0]
            date_local = grid_flow_item_canvas_item._canvas_item.date_for_sorting_local
            self.assertIn(date_local.strftime("%a %Y-%m-%d %H:%M:%S"), grid_flow_item_canvas_item.tool_tip.split("\n"))

    def test_data_panel_item_moved_by_sorting_keeps_showing_its_thumbnail(self):
        # updating the data of an item moves it to the top, which recreates its canvas item. it should not show blank.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(3):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            canvas_size = Geometry.IntSize(width=320, height=480)
            data_panel._data_list_canvas_item.layout_immediate(canvas_size)
            item_canvas_items = [grid_flow_item_canvas_item._canvas_item for grid_flow_item_canvas_item in data_panel._list_canvas_item.canvas_items]
            end_time = time.monotonic() + 5.0
            while any(item_canvas_item._thumbnail is None for item_canvas_item in item_canvas_items) and time.monotonic() < end_time:
                document_controller.periodic()
                time.sleep(0.01)
            bottom_display_item = item_canvas_items[-1].display_item
            bottom_display_item.data_item.set_data(numpy.ones((8, 8), numpy.uint32))
            top_canvas_item = data_panel._list_canvas_item.canvas_items[0]._canvas_item
            self.assertEqual(bottom_display_item, top_canvas_item.display_item)
            self.assertIsNotNone(top_canvas_item._thumbnail)

    def test_data_panel_detail_item_moved_by_sorting_keeps_showing_its_date(self):
        # updating the data of an item moves it to the top, which recreates its canvas item. it should not show blank.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(3):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            document_controller.periodic()
            data_panel = document_controller.find_dock_panel("data-panel")
            data_panel._switch_to_browser_type_for_test("detail")
            data_panel._data_detail_canvas_item.layout_immediate(Geometry.IntSize(width=320, height=160))
            document_controller.periodic()
            bottom_display_item = data_panel._detail_canvas_item.canvas_items[-1]._canvas_item.display_item
            bottom_display_item.data_item.set_data(numpy.ones((8, 8), numpy.uint32))
            top_canvas_item = data_panel._detail_canvas_item.canvas_items[0]._canvas_item
            self.assertEqual(bottom_display_item, top_canvas_item.display_item)
            self.assertTrue(top_canvas_item._date_str)

    def test_data_panel_item_changed_during_transaction_moves_only_when_transaction_ends(self):
        # items must not move around in the data panel while a mouse drag or acquisition is changing them.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(3):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            display_items_model = document_controller.display_items_model
            bottom_display_item = display_items_model.items[-1]
            with document_model.begin_display_item_transaction(bottom_display_item):
                bottom_display_item.data_item.set_data(numpy.ones((8, 8), numpy.uint32))
                document_controller.periodic()
                self.assertEqual(bottom_display_item, display_items_model.items[-1])
            document_controller.periodic()
            self.assertEqual(bottom_display_item, display_items_model.items[0])

    def test_data_panel_item_becoming_live_during_transaction_moves_to_top(self):
        # acquisition starts a transaction before the item becomes live; live items are shown at the top.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            for _ in range(3):
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32)))
            display_items_model = document_controller.display_items_model
            bottom_display_item = display_items_model.items[-1]
            with document_model.item_transaction(bottom_display_item.data_item), document_model.data_item_live(bottom_display_item.data_item):
                document_controller.periodic()
                self.assertEqual(bottom_display_item, display_items_model.items[0])

    def test_data_panel_sorts_acquisition_channels_by_key_ahead_of_other_live_items(self):
        # a hardware source starts a data item reference for each channel it acquires, keyed by its id and channel id.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item_references = list()
            try:
                for hardware_source_id, channel_id, title in (("scan", "b", "Scan (BF)"), ("scan", "a", "Scan (HAADF)"), ("ronchigram", None, "Ronchigram")):
                    data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                    data_item.title = title
                    document_model.append_data_item(data_item)
                    data_item_reference_key = document_model.make_data_item_reference_key(hardware_source_id, channel_id)
                    document_model.setup_channel(data_item_reference_key, data_item)
                    data_item_reference = document_model.get_data_item_reference(data_item_reference_key)
                    data_item_reference.start()
                    data_item_references.append(data_item_reference)
                haadf_display_item = document_model.get_display_item_for_data_item(data_item_references[1].data_item)
                fft_data_item = document_model.get_fft_new(haadf_display_item, haadf_display_item.data_item)
                fft_data_item.title = "zFFT"
                # the image is newer than the FFT, so the FFT comes before it only as a live item.
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                data_item.title = "Image"
                document_model.append_data_item(data_item)
                document_controller.periodic()
                titles = [display_item.title for display_item in document_controller.display_items_model.items]
                self.assertEqual(["Ronchigram", "Scan (HAADF)", "Scan (BF)", "zFFT", "Image"], titles)
                # switching the collection sorts the whole list again.
                document_controller.set_filter("persistent")
                titles = [display_item.title for display_item in document_controller.display_items_model.items]
                self.assertEqual(["Ronchigram", "Scan (HAADF)", "Scan (BF)", "zFFT", "Image"], titles)
            finally:
                for data_item_reference in data_item_references:
                    data_item_reference.stop()

    def test_data_panel_grid_contents_resize_properly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_panel = document_controller.find_dock_panel("data-panel")
            width = 320
            data_panel._data_list_canvas_item.layout_immediate(Geometry.IntSize(width=width, height=148))
            self.assertEqual(width, data_panel._data_list_canvas_item.canvas_bounds.width)
            self.assertEqual(width - 16, data_panel._data_list_canvas_item.canvas_items[0].canvas_bounds.width)
            width = 344
            data_panel._data_grid_canvas_item.layout_immediate(Geometry.IntSize(width=width, height=148))
            self.assertEqual(width, data_panel._data_grid_canvas_item.canvas_bounds.width)
            self.assertEqual(width - 16, data_panel._data_grid_canvas_item.canvas_items[0].canvas_bounds.width)

    def test_switching_to_temporary_group_displays_temporary_items(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item2 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item2.category = "temporary"
            document_model.append_data_item(data_item1)
            document_model.append_data_item(data_item2)
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            project_panel._collection_selection.set(1)  # persistent
            document_controller.periodic()
            self.assertEqual(1, data_panel._list_canvas_item.canvas_items_count)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[0]._canvas_item.display_item.data_item, data_item1)
            project_panel._collection_selection.set(2)  # temporary
            document_controller.periodic()
            self.assertEqual(1, data_panel._list_canvas_item.canvas_items_count)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[0]._canvas_item.display_item.data_item, data_item2)

    def test_processing_temporary_data_item_keeps_temporary_items_displayed(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item1.category = "temporary"
            data_item2 = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item1)
            document_model.append_data_item(data_item2)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            # index, parent_row, parent_id
            project_panel._collection_selection.set(2)
            document_controller.periodic()
            document_controller.selected_display_panel.set_display_panel_display_item(display_item1)
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 1)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[0]._canvas_item.display_item.data_item, data_item1)
            data_item3 = document_model.get_invert_new(display_item1, display_item1.data_item)
            document_model.recompute_all()
            document_controller.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 2)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[0]._canvas_item.display_item.data_item, data_item3)
            self.assertEqual(data_panel._list_canvas_item.canvas_items[1]._canvas_item.display_item.data_item, data_item1)

    def test_switching_to_latest_session_group_displays_latest_session(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item2 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item3 = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item1)
            document_model.append_data_item(data_item2)
            document_model.append_data_item(data_item3)
            data_item1.session_id = document_model.session_id
            data_item2.session_id = "20170101-120000"
            data_item3.session_id = "20170101-120000"
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            # index, parent_row, parent_id
            project_panel._collection_selection.set(1)
            document_controller.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 3)
            list_data_items = [list_item_canvas_item._canvas_item.display_item.data_item for list_item_canvas_item in data_panel._list_canvas_item.canvas_items]
            self.assertIn(data_item1, list_data_items)
            self.assertIn(data_item2, list_data_items)
            self.assertIn(data_item3, list_data_items)
            project_panel._collection_selection.set(3)
            document_controller.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 1)
            list_data_items = [list_item_canvas_item._canvas_item.display_item.data_item for list_item_canvas_item in data_panel._list_canvas_item.canvas_items]
            self.assertIn(data_item1, list_data_items)

    def test_switching_from_latest_group_to_all_group_displays_all(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item2 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item3 = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item1)
            document_model.append_data_item(data_item2)
            document_model.append_data_item(data_item3)
            data_item1.session_id = document_model.session_id
            data_item2.session_id = "20170101-120000"
            data_item3.session_id = "20170101-120000"
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            # index, parent_row, parent_id
            project_panel._collection_selection.set(1)
            document_controller.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 3)
            project_panel._collection_selection.set(3)
            document_controller.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 1)
            project_panel._collection_selection.set(1)
            document_controller.periodic()
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 3)

    def test_new_display_panel_does_not_change_the_filter(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((4, 4))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((4, 4))))
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            document_controller.periodic()
            # select temporary items
            project_panel._collection_selection.set(2)
            document_controller.periodic()
            # check assumptions, temporary group selected
            self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 0)
            self.assertSetEqual({2}, project_panel._collection_selection.indexes)
            # create display panel
            data_panel = document_controller.find_dock_panel("data-panel")
            display_panel = DisplayPanel.DisplayPanel(document_controller, dict())
            with contextlib.closing(display_panel):
                document_controller.selected_display_panel = display_panel
                # create a temporary data item
                data_item = DataItem.DataItem(numpy.zeros((4, 4)))
                data_item.category = "temporary"
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_panel.set_display_panel_display_item(display_item)
                # check that changing display updates to the one temporary data item in the data panel
                self.assertEqual(data_panel._list_canvas_item.canvas_items_count, 1)
                self.assertSetEqual({2}, project_panel._collection_selection.indexes)

    def test_data_item_starts_drag_with_data_item_mime_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            data_panel = document_controller.find_dock_panel("data-panel")
            project_panel = document_controller.find_dock_panel("collections-panel")
            # index, parent_row, parent_id
            project_panel._collection_selection.set(1)
            document_controller.periodic()
            document_controller.selected_display_panel.set_display_panel_display_item(display_item)
            mime_data, thumbnail = DataPanel.get_mime_data_and_thumbnail_data(ListCanvasItem.ListCanvasItem2DragStartedEvent(display_item, [display_item], Geometry.IntPoint(), CanvasItem.KeyboardModifiers()), data_panel.ui)
            self.assertTrue(mime_data.has_format(MimeTypes.DISPLAY_ITEM_MIME_TYPE))

    def test_multi_drag_from_data_panel_has_correct_items_in_mime_data(self):
        """Test that a drag started in the data panel with multiple selected items has all the expected items in the mime data.

        The anchor index will be 2 for this configuration ensuring that get_mime_data_and_thumbnail_data does not index into the selected_display_items list with the anchor index which would produce an index out of range.
        """
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item_1 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item_2 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item_3 = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item_1)
            document_model.append_data_item(data_item_2)
            document_model.append_data_item(data_item_3)

            data_panel = document_controller.find_dock_panel("data-panel")
            assert data_panel is not None
            project_panel = document_controller.find_dock_panel("collections-panel")

            display_item_3 = document_model.get_display_item_for_data_item(data_item_3)
            display_item_2 = document_model.get_display_item_for_data_item(data_item_2)
            display_item_1 = document_model.get_display_item_for_data_item(data_item_1)
            # The order of the display items means display_item_1 is index 2
            self.assertEqual(document_controller.display_items_model.items, [display_item_3, display_item_2, display_item_1])
            selected_display_items = [display_item_1, display_item_2]
            # index, parent_row, parent_id
            project_panel._collection_selection.set(1)
            document_controller.periodic()
            # display_item_1 is passed in first so the anchor index will be 2, which is greater than the number of items in the selection, if get_mime_data_and_thumbnail_data indexed into the selection itself there would be an error
            document_controller.select_display_items_in_data_panel(selected_display_items)
            mime_data, thumbnail = DataPanel.get_mime_data_and_thumbnail_data(ListCanvasItem.ListCanvasItem2DragStartedEvent(selected_display_items[0], selected_display_items, Geometry.IntPoint(), CanvasItem.KeyboardModifiers()), data_panel.ui)
            self.assertTrue(mime_data.has_format(MimeTypes.DISPLAY_ITEMS_MIME_TYPE))
            mime_data_display_items = MimeTypes.mime_data_get_display_items(mime_data, document_model)
            self.assertEqual(mime_data_display_items, selected_display_items)

    def test_changing_filter_validates_data_browser_selection(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((16, 16))))
            document_controller.select_data_items_in_data_panel(document_model.data_items[1:])
            self.assertEqual({0, 1}, document_controller.selection.indexes)  # items are ordered newest to oldest
            document_controller.set_filter(filter_id="none")
            self.assertEqual(list(), document_controller.selected_display_items)
            self.assertEqual(set(), document_controller.selection.indexes)  # items are ordered newest to oldest

    def test_collections_filter_is_persistent(self):
        with TestContext.MemoryProfileContext() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_group = DataGroup.DataGroup()
                document_model.append_data_group(data_group)
                data_item = DataItem.DataItem(numpy.zeros((256, 256)))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_group.append_display_item(display_item)
                document_controller.set_data_group(data_group)
                document_controller.set_filter(filter_id="persistent")
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                self.assertEqual((None, "persistent"), document_controller.get_data_group_and_filter_id())

    def test_collections_data_group_is_persistent(self):
        with TestContext.MemoryProfileContext() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_group = DataGroup.DataGroup()
                document_model.append_data_group(data_group)
                data_item = DataItem.DataItem(numpy.zeros((256, 256)))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_group.append_display_item(display_item)
                document_controller.set_filter(filter_id="persistent")
                document_controller.set_data_group(data_group)
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                data_group = document_controller.document_model.data_groups[0]
                self.assertEqual((data_group, None), document_controller.get_data_group_and_filter_id())

    def test_focused_display_item_updates_properly(self):
        with TestContext.MemoryProfileContext() as profile_context:
            document_controller = profile_context.create_document_controller()
            data_panel = typing.cast(DataPanel.DataPanel, document_controller.find_dock_panel("data-panel"))
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((256, 256)))
            data_item2 = DataItem.DataItem(numpy.zeros((128, 128)))
            # add in reverse order so they appear in the data panel in order 1, 2
            document_model.append_data_item(data_item2)
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            items = document_controller.filtered_display_items_model.items
            document_controller.workspace_controller.display_panels[0].set_display_item(items[0])
            document_controller.workspace_controller.display_panels[0].set_focused(True)
            self.assertEqual(items[0], document_controller.focused_display_item)
            data_panel._list_canvas_item.request_focus()
            data_panel._selection.set(1)
            self.assertEqual(items[1], document_controller.focused_display_item)
            data_panel._list_canvas_item.clear_focus()
            document_controller.workspace_controller.display_panels[0].set_focused(True)
            self.assertEqual(items[0], document_controller.focused_display_item)
            data_panel._list_canvas_item.request_focus()
            data_panel._selection.set(1)
            self.assertEqual(items[1], document_controller.focused_display_item)

    def test_drop_external_file(self):
        with TestContext.MemoryProfileContext() as profile_context:
            document_controller = profile_context.create_document_controller()
            data_panel = typing.cast(DataPanel.DataPanel, document_controller.find_dock_panel("data-panel"))
            document_model = document_controller.document_model
            image_path = pathlib.Path(__file__).parent.parent / "resources" / "1x1_icon.png"
            mime_data = TestUI.MimeData({"text/uri-list": pathlib.Path(image_path)})  # this is the format used by TestUI
            self.assertTrue(data_panel._list_canvas_item._delegate.can_drop_mime_data(mime_data, "copy", None))
            data_panel._list_canvas_item._delegate.drop_mime_data(mime_data, "copy", None)
            self.assertEqual(1, len(document_model.data_items))
            data_panel._grid_canvas_item._delegate.drop_mime_data(mime_data, "copy", None)
            self.assertEqual(2, len(document_model.data_items))

    def test_data_panel_updates_selection(self):
        # this is a messy test for issue #1326 which occurred when the data panel selection drawing was out of sync
        # with the selection itself and also with the selected_display_items property in DocumentController
        with TestContext.MemoryProfileContext() as profile_context:
            document_controller = profile_context.create_document_controller()
            data_panel = typing.cast(DataPanel.DataPanel, document_controller.find_dock_panel("data-panel"))
            document_model = document_controller.document_model
            # add the first item
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item1)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            display_item_stream = HistogramPanel.TargetDisplayItemStream(document_controller)
            # show the first item
            document_controller.show_display_item(display_item1)
            self.assertTrue(data_panel._list_canvas_item._grid_flow_item_canvas_items[0].is_selected)
            self.assertEqual(document_controller.selected_display_items, [display_item1])
            self.assertEqual(document_controller.selected_display_item, display_item1)
            self.assertEqual(display_item_stream.value, display_item1)
            # add the second item
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item2)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            self.assertEqual(display_item_stream.value, display_item1)
            # confirm that the selection did not change
            self.assertFalse(data_panel._list_canvas_item._grid_flow_item_canvas_items[0].is_selected)
            self.assertTrue(data_panel._list_canvas_item._grid_flow_item_canvas_items[1].is_selected)
            self.assertEqual(document_controller.selected_display_items, [display_item1])
            self.assertEqual(document_controller.selected_display_item, display_item1)
            self.assertEqual(display_item_stream.value, display_item1)
            # show the second item with the data panel focused
            document_controller.data_panel_focused()  # ensure display panel is not focused so selection in data panel gets updated
            document_controller.show_display_item(display_item2)
            # confirm that the selection did change to the new item
            self.assertTrue(data_panel._list_canvas_item._grid_flow_item_canvas_items[0].is_selected)
            self.assertFalse(data_panel._list_canvas_item._grid_flow_item_canvas_items[1].is_selected)
            self.assertEqual(document_controller.selected_display_items, [display_item2])
            self.assertEqual(document_controller.selected_display_item, display_item2)
            self.assertEqual(display_item_stream.value, display_item2)

    def test_collections_panel_updates_counts_when_property_changes(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((4, 4)))
            data_item1.category = "temporary"
            data_item2 = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item1)
            document_model.append_data_item(data_item2)
            project_panel = typing.cast(ProjectPanel.CollectionsPanel, document_controller.find_dock_panel("collections-panel"))
            # index, parent_row, parent_id
            project_panel._collection_selection.set(2)
            self.assertTrue(project_panel._collection_info_list_stream.value[2].title.endswith("(1)"))
            data_item2.category = "temporary"
            self.assertTrue(project_panel._collection_info_list_stream.value[2].title.endswith("(2)"))
            data_item1.category = None
            self.assertTrue(project_panel._collection_info_list_stream.value[2].title.endswith("(1)"))

    def test_pressing_delete_on_an_empty_collection_in_the_collections_panel_removes_it(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_controller.add_group()
            data_group = document_model.data_groups[0]
            collections_panel = typing.cast(ProjectPanel.CollectionsPanel, document_controller.find_dock_panel("collections-panel"))
            canvas_widget = find_collections_canvas_widget(collections_panel)
            canvas_widget.canvas_item.layout_immediate(Geometry.IntSize(width=320, height=400))
            # the rows are 20 pixels high, and the first data group follows the four smart collections. click it, then
            # press the Delete key.
            canvas_widget.simulate_mouse_click(40, 4 * 20 + 10, CanvasItem.KeyboardModifiers())
            assert canvas_widget.on_key_pressed
            canvas_widget.on_key_pressed(typing.cast(TestUI.UserInterface, document_controller.ui).create_key_by_id("delete"))
            self.assertNotIn(data_group, document_model.data_groups)

    def test_edit_delete_on_a_collection_with_items_in_the_collections_panel_does_not_remove_it(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_controller.add_group()
            data_group = document_model.data_groups[0]
            data_item = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item)
            data_group.append_display_item(document_model.get_display_item_for_data_item(data_item))
            collections_panel = typing.cast(ProjectPanel.CollectionsPanel, document_controller.find_dock_panel("collections-panel"))
            canvas_widget = find_collections_canvas_widget(collections_panel)
            canvas_widget.canvas_item.layout_immediate(Geometry.IntSize(width=320, height=400))
            # the rows are 20 pixels high, and the first data group follows the four smart collections.
            canvas_widget.simulate_mouse_click(40, 4 * 20 + 10, CanvasItem.KeyboardModifiers())
            document_controller.perform_edit_command("delete")
            self.assertIn(data_group, document_model.data_groups)
            self.assertEqual(1, len(data_group.display_items))

    def test_delete_shortcut_works_on_an_empty_collection_selected_after_the_menu_showed_one_with_items(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            document_controller.add_group()
            document_controller.add_group()
            data_group_with_item, empty_data_group = document_model.data_groups
            data_item = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item)
            data_group_with_item.append_display_item(document_model.get_display_item_for_data_item(data_item))
            collections_panel = typing.cast(ProjectPanel.CollectionsPanel, document_controller.find_dock_panel("collections-panel"))
            canvas_widget = find_collections_canvas_widget(collections_panel)
            canvas_widget.canvas_item.layout_immediate(Geometry.IntSize(width=320, height=400))
            # the rows are 20 pixels high, and the first data group follows the four smart collections.
            canvas_widget.simulate_mouse_click(40, 4 * 20 + 10, CanvasItem.KeyboardModifiers())
            edit_menu = document_controller._document_window.get_menu("edit")
            edit_menu.about_to_show()
            delete_menu_action = next(action for action in edit_menu.get_menu_actions() if action.edit_command_id == "delete")
            # nothing refreshes the item when the selection changes below.
            self.assertTrue(delete_menu_action.enabled, "a disabled Delete item ignores its shortcut")
            canvas_widget.simulate_mouse_click(40, 5 * 20 + 10, CanvasItem.KeyboardModifiers())
            delete_menu_action.trigger()
            self.assertEqual([data_group_with_item], list(document_model.data_groups))


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.DEBUG)
    unittest.main()

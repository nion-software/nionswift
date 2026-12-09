# standard imports
import contextlib
import locale
import logging
import math
import typing
import unittest

# third-party imports
import numpy

# local imports
from nion.data import Calibration
from nion.data import DataAndMetadata
from nion.swift import ComputationInspector
from nion.swift import DisplayPanel
from nion.swift import Facade
from nion.swift import GraphicsInspector
from nion.swift import Inspector
from nion.swift import LinePlotCanvasItem
from nion.swift.model import DataItem
from nion.swift.model import DisplayItem
from nion.swift.model import Feature
from nion.swift.model import Graphics
from nion.swift.model import Symbolic
from nion.swift.test import TestContext
from nion.utils import Binding
from nion.utils import Converter
from nion.utils import Geometry
from nion.utils import Observable
from nion.utils import Registry


Facade.initialize()


class TestInspectorClass(unittest.TestCase):

    def setUp(self):
        TestContext.begin_leaks()
        self._test_setup = TestContext.TestSetup()

    def tearDown(self):
        self._test_setup = typing.cast(typing.Any, None)
        TestContext.end_leaks(self)

    def test_info_inspector_section_follows_title_change(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            data_item.title = "Title1"
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_section = inspector_panel.widget.find_widget_by_id("info_inspector_section")
            self.assertEqual(inspector_section.info_title_label.text, "Title1")
            data_item.title = "Title2"
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(inspector_section.info_title_label.text, "Title2")

    def test_display_item_title_follows_title_change_in_inspector(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            data_item.title = "Title1"
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            inspector_section = Inspector.InfoInspectorSection(document_controller, display_item)
            with contextlib.closing(inspector_section):
                inspector_section.info_title_label.editing_finished("Title2")
                self.assertEqual("Title2", display_item.title)

    def test_inspector_shows_created_dates_in_the_user_interface_locale(self):
        # the test user interface has no locale data, so it writes the date in its fixed form.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_data_channel = display_item.display_data_channels[0]
            info_inspector_section = Inspector.InfoInspectorSection(document_controller, display_item)
            data_info_inspector_section = Inspector.DataInfoInspectorSection(document_controller, display_data_channel)
            with contextlib.closing(info_inspector_section), contextlib.closing(data_info_inspector_section):
                self.assertEqual(display_item.created_local.strftime("%a %Y-%m-%d %H:%M:%S"), info_inspector_section._info_section_handler._created_date_model.value)
                self.assertEqual(data_item.created_local.strftime("%a %Y-%m-%d %H:%M:%S"), data_info_inspector_section._data_info_handler._created_date_model.value)
                image_data_inspector_model = Inspector.ImageDataInspectorModel(document_controller, display_data_channel, display_item)
                self.assertEqual(data_item.created_local.strftime("%a %Y-%m-%d %H:%M:%S"), image_data_inspector_model.info_datetime_model.value)

    def test_undo_title_changes_to_two_display_items_in_inspector_restores_both_titles(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item1.title = "A"
            document_model.append_data_item(data_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            data_item2.title = "B"
            document_model.append_data_item(data_item2)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            document_controller.selected_display_panel = None  # this would occur when user clicks in data panel
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            # select each display item in the data panel in turn and edit its title in the inspector.
            for display_item, title in ((display_item1, "A2"), (display_item2, "B2")):
                document_controller.select_display_items_in_data_panel([display_item])
                document_controller.periodic()  # needed to build the inspector
                inspector_section = inspector_panel.widget.find_widget_by_id("info_inspector_section")
                inspector_section.info_title_label.editing_finished(title)
            self.assertEqual(("A2", "B2"), (display_item1.title, display_item2.title))
            document_controller.handle_undo()
            document_controller.handle_undo()
            self.assertEqual(("A", "B"), (display_item1.title, display_item2.title))

    def test_undo_intensity_and_dimensional_calibration_changes_in_inspector_restores_both_calibrations(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(
                data=numpy.zeros((32, 32)),
                dimensional_calibrations=[Calibration.Calibration(units="x"), Calibration.Calibration(units="x")],
                intensity_calibration=Calibration.Calibration(units="u"))
            )
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                calibration_section._intensity_calibration_model.units = "v"
                calibration_section._dimensional_calibrations_model.items[1].units = "y"
                document_controller.handle_undo()
                document_controller.handle_undo()
                self.assertEqual("u", data_item.intensity_calibration.units)
                self.assertEqual(["x", "x"], [calibration.units for calibration in data_item.dimensional_calibrations])

    def test_redo_restores_rectangle_after_inspector_updates_for_undo(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            document_controller.add_rectangle_graphic()
            document_controller.periodic()
            document_controller.handle_undo()
            document_controller.periodic()  # the inspector rebuilds for the changed graphic selection
            document_controller.handle_redo()
            self.assertEqual(1, len(display_item.graphics))

    def test_selecting_image_shown_in_inspector_leaves_undo_disabled(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            document_controller.selected_display_panel = None  # this would occur when user clicks in data panel
            document_controller.select_display_items_in_data_panel([display_item])
            document_controller.periodic()  # needed to build the inspector
            self.assertFalse(document_controller.get_undo_menu_item_state().enabled)

    def test_showing_image_in_inspector_leaves_its_display_properties_unchanged(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_properties = dict(display_item.display_properties)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            self.assertEqual(display_properties, display_item.display_properties)

    def test_display_limits_inspector_should_bind_to_display_without_errors(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            # configure the inspectors
            document_controller.notify_focused_display_changed(display_item)
            document_controller.periodic()  # force UI to update
            document_controller.notify_focused_display_changed(None)

    def test_adjusting_rectangle_width_should_keep_center_constant(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            rect_graphic = Graphics.RectangleGraphic()
            rect_graphic.bounds = ((0.25, 0.25), (0.5, 0.5))
            center = rect_graphic.center
            class BoolModel(Observable.Observable):
                def __init__(self) -> None:
                    super(BoolModel, self).__init__()
                    self.calibration_style_id = "relative-top-left"
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            size_width_binding = ComputationInspector.CalibratedSizeBinding(0, display_item, Binding.TuplePropertyBinding(rect_graphic, "size", 0))
            size_width_binding.update_source("0.6")
            self.assertEqual(center, rect_graphic.center)
            size_width_binding = None
            rect_graphic.close()

    def test_calibration_inspector_section_binds(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            data_item.set_dimensional_calibration(0, Calibration.Calibration(offset=5.1, scale=1.2, units="mm"))
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                self.assertEqual(2, len(calibration_section._dimensional_calibrations_model.items))
                dimensional_calibration_model = calibration_section._dimensional_calibrations_model.items[0]
                self.assertEqual(dimensional_calibration_model.offset_str, "5.1")
                self.assertEqual(dimensional_calibration_model.scale_str, "1.2")
                self.assertEqual(dimensional_calibration_model.units, u"mm")
                data_item.set_dimensional_calibration(0, Calibration.Calibration(offset=1.5, scale=2.1, units="mmm"))
                self.assertEqual(dimensional_calibration_model.offset_str, "1.5")
                self.assertEqual(dimensional_calibration_model.scale_str, "2.1")
                self.assertEqual(dimensional_calibration_model.units, u"mmm")
                self.assertEqual("Y", dimensional_calibration_model.axis_name)

    def test_calibration_inspector_section_follows_spatial_calibration_change(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm"))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm"))
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                self.assertEqual(2, len(calibration_section._dimensional_calibrations_model.items))
                dimensional_calibration_model = calibration_section._dimensional_calibrations_model.items[1]
                self.assertEqual(dimensional_calibration_model.units, u"mm")
                data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mmm"))
                self.assertEqual(dimensional_calibration_model.units, u"mmm")
                self.assertEqual("X", dimensional_calibration_model.axis_name)

    def test_calibration_inspector_handles_deleted_data_item(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.RectangleGraphic())
            data_item.set_dimensional_calibration(0, Calibration.Calibration(offset=5.1, scale=1.2, units="mm"))
            inspector = Inspector.InspectorPanel(document_controller, "x", {})
            with contextlib.closing(inspector):
                display_panel = document_controller.selected_display_panel
                display_panel.set_display_panel_display_item(display_item)
                document_controller.periodic()
                document_controller.delete_display_items([display_item])

    def test_graphic_inspector_section_follows_spatial_calibration_change(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.PointGraphic())
            display_item.calibration_style_id = "calibrated"
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm"))
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            point_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            x_model = point_handler._point_position_x_model
            self.assertEqual(x_model.value, "128.0 mm")
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mmm"))
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "128.0 mmm")

    def test_changing_calibration_style_to_calibrated_displays_correct_values(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((100, 100), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            point_graphic = Graphics.PointGraphic()
            display_item.add_graphic(point_graphic)
            display_item.calibration_style_id = "calibrated"
            display_item.data_item.set_dimensional_calibration(0, Calibration.Calibration(offset=-100, scale=2, units="mm"))
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(offset=-100, scale=2, units="mm"))
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            # check the values
            point_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            x_model = point_handler._point_position_x_model
            y_model = point_handler._point_position_y_model
            self.assertEqual(x_model.value, "0.0 mm")
            self.assertEqual(y_model.value, "0.0 mm")
            x_model.value = "-10"
            y_model.value = "20"
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(point_graphic.position, (0.6, 0.45))

    def test_graphic_inspector_section_displays_sensible_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.PointGraphic())
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            point_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            x_model = point_handler._point_position_x_model
            # check the values
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(scale=math.sqrt(2.0), units="mm"))
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "181.0 mm")
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(scale=math.sqrt(2.0), offset=5.55555, units="mm"))
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "186.6 mm")
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(scale=math.sqrt(2.0)/10, units="mm"))
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "18.10 mm")
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(scale=math.sqrt(2.0)/10, offset=0.55555, units="mm"))
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "18.66 mm")
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(scale=-math.sqrt(2.0)/10, units="mm"))
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "-18.10 mm")

    def test_graphic_inspector_display_calibrated_length_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((200, 100), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_region = Graphics.LineGraphic()
            line_region.start = (0, 0)
            line_region.end = (1, 1)
            display_item.add_graphic(line_region)
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm"))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm"))
            document_controller.periodic()  # needed to update the inspector
            line_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            self.assertEqual(line_handler._length_model.value, "223.607 mm")  # sqrt(100*100 + 200*200)

    def test_graphic_inspector_sets_calibrated_length_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((200, 100), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_region = Graphics.LineGraphic()
            line_region.start = (0, 0)
            line_region.end = (0.5, 0.5)
            display_item.add_graphic(line_region)
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            # check the values
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm"))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm"))
            document_controller.periodic()  # needed to update the inspector
            length_str = "{0:g}".format(math.sqrt(100 * 100 + 200 * 200))
            line_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            length_model = line_handler._length_model
            length_model.value = length_str
            self.assertAlmostEqual(line_region.end[0], 1.0, 3)
            self.assertAlmostEqual(line_region.end[1], 1.0, 3)

    def test_graphic_inspector_sets_calibrated_angle_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((200, 100), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_region = Graphics.LineGraphic()
            line_region.start = (0, 0)
            line_region.end = (0.25, 0.5)
            display_item.add_graphic(line_region)
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            # check the values
            document_controller.periodic()  # needed to update the inspector
            line_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            angle_model = line_handler._angle_model
            self.assertEqual(-45.0, Converter.FloatToStringConverter().convert_back(angle_model.value))
            angle_model.value = "45"
            self.assertAlmostEqual(line_region.end[0], -0.25, 3)
            self.assertAlmostEqual(line_region.end[1], 0.5, 3)

    def test_line_angle_field_updates_when_setting_positions(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((100, 100), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_region = Graphics.LineGraphic()
            line_region.start = (0, 0)
            line_region.end = (1, 1)
            display_item.add_graphic(line_region)
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm"))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm"))
            document_controller.periodic()  # needed to update the inspector
            line_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            line_handler._x0_model.value = "10"
            line_handler._x1_model.value = "90"
            line_handler._y0_model.value = "10"
            line_handler._y1_model.value = "90"
            self.assertAlmostEqual(line_region.start[0], 0.1)
            self.assertAlmostEqual(line_region.start[1], 0.1)
            self.assertAlmostEqual(line_region.end[0], 0.9)
            self.assertAlmostEqual(line_region.end[1], 0.9)
            self.assertEqual(line_handler._angle_model.value, "-45.0000\N{DEGREE SIGN}")
            line_handler._x0_model.value = "20 mm"
            line_handler._x1_model.value = "80 mm"
            line_handler._y0_model.value = "20 mm"
            line_handler._y1_model.value = "80 mm"
            self.assertAlmostEqual(line_region.start[0], 0.2)
            self.assertAlmostEqual(line_region.start[1], 0.2)
            self.assertAlmostEqual(line_region.end[0], 0.8)
            self.assertAlmostEqual(line_region.end[1], 0.8)
            self.assertEqual(line_handler._angle_model.value, "-45.0000\N{DEGREE SIGN}")

    def test_graphics_inspector_uses_non_calibrated_units_for_non_uniformly_calibrated_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((100, 100), numpy.uint32))
            data_item.set_dimensional_calibration(0, Calibration.Calibration(offset=5.1, scale=1.2, units="mm"))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_region = Graphics.LineGraphic()
            display_item.add_graphic(line_region)
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            # check the length inspector
            line_region.start = (0, 0)
            line_region.end = (0.4, 0.3)
            document_controller.periodic()  # needed to update the inspector
            line_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            length_model = line_handler._length_model
            self.assertEqual("50", length_model.value)
            length_model.value = "100"
            self.assertAlmostEqual(Geometry.FloatPoint(), line_region.start)
            self.assertAlmostEqual(Geometry.FloatPoint(0.8, 0.6), line_region.end)
            # check the angle inspector
            line_region.start = (0, 0)
            line_region.end = (0.5, math.cos(math.radians(30)))
            document_controller.periodic()  # needed to update the inspector
            angle_model = line_handler._angle_model
            self.assertEqual(-30.0, Converter.FloatToStringConverter().convert_back(angle_model.value))
            angle_model.value = "-60"
            self.assertAlmostEqual(Geometry.FloatPoint(), line_region.start)
            self.assertAlmostEqual(Geometry.FloatPoint(math.cos(math.radians(30)), 0.5), line_region.end)

    def test_line_profile_inspector_display_calibrated_width_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((200, 100), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_profile = Graphics.LineProfileGraphic()
            line_profile.start = (0, 0)
            line_profile.end = (1, 1)
            line_profile.width = 10
            display_item.add_graphic(line_profile)
            display_item.calibration_style_id = "calibrated"
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm"))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm"))
            document_controller.periodic()  # needed to update the inspector
            line_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            self.assertEqual(line_handler._line_profile_width_model.value, "10.0 mm")

    def test_inspector_handles_sliced_3d_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((32, 32, 16)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            document_controller.selected_display_panel = None
            document_controller.selected_display_panel = display_panel
            document_controller.perform_action("processing.slice_sum")
            document_model.recompute_all()
            data_item1 = document_model.data_items[1]
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            display_panel.set_display_panel_display_item(display_item1)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertTrue(len(inspector_panel._get_inspector_sections()) > 0)

    def test_line_plot_with_one_data_item_displays_inspector(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((32, )))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            self.assertEqual(1, len(display_item.display_layers))
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertIn(Inspector.LinePlotDisplayInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))

    def test_line_plot_with_two_data_items_displays_inspector(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((32, )))
            data_item2 = DataItem.DataItem(numpy.zeros((32, )))
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2, False)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            display_item.append_display_data_channel(DisplayItem.DisplayDataChannel(data_item=data_item2))
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            inspector_sections = list(type(i) for i in inspector_panel._get_inspector_sections())
            self.assertIn(Inspector.LinePlotDisplayInspectorSection, inspector_sections)

    def test_line_plot_with_data_item_with_two_rows_adds_display_layer_for_each_row(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((2, 32)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            self.assertEqual(2, len(display_item.display_layers))
            # check for unique data rows and fill colors
            self.assertEqual(display_item.get_display_layer_display_data_channel(0), display_item.get_display_layer_display_data_channel(1))
            self.assertNotEqual(display_item.get_display_layer_property(0, "data_row"), display_item.get_display_layer_property(1, "data_row"))
            self.assertNotEqual(display_item.get_display_layer_property(0, "fill_color"), display_item.get_display_layer_property(1, "fill_color"))
            display_item.display_type = "image"
            self.assertEqual(1, len(display_item.display_layers))

    def test_line_plot_with_data_item_with_three_rows_adds_display_layer_for_each_row(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((3, 32)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            self.assertEqual(3, len(display_item.display_layers))
            # check for unique data rows and fill colors
            self.assertEqual(1, len({display_item.get_display_layer_display_data_channel(i) for i in range(len(display_item.display_layers))}))
            self.assertEqual(3, len({display_item.get_display_layer_property(i, "data_row") for i in range(len(display_item.display_layers))}))
            self.assertEqual(3, len({display_item.get_display_layer_property(i, "fill_color") for i in range(len(display_item.display_layers))}))

    def test_line_plot_with_one_data_items_and_two_rows_and_two_layers_displays_inspector(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((2, 32)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_display_layer_for_display_data_channel(display_item.display_data_channels[0], data_row=1)
            display_item.display_type = "line_plot"
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = typing.cast(Inspector.InspectorPanel, document_controller.find_dock_panel("inspector-panel"))
            document_controller.periodic()
            self.assertIn(Inspector.LinePlotDisplayInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))

    def test_line_plot_with_two_data_items_interval_inspector(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((32, )))
            data_item2 = DataItem.DataItem(numpy.zeros((32, )))
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2, False)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            display_item.append_display_data_channel(DisplayItem.DisplayDataChannel(data_item=data_item2))
            display_panel.set_display_panel_display_item(display_item)
            display_panel.layout_immediate(Geometry.IntSize(240, 1000))
            display_panel.display_canvas_item.refresh_layout_immediate()
            document_controller.periodic()
            line_plot_canvas_item = display_panel.display_canvas_item
            line_plot_canvas_item._mouse_dragged(0.3, 0.5)

    def test_line_plot_inspector_display_limits_undo(self):
        # note: testing this manually you need to unfocus the field to undo, otherwise it is a text undo.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.array([1,2]))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_section = inspector_panel.widget.find_widget_by_id("line_plot_display_inspector_section")
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_min_model.value)
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_max_model.value)
            # test undo after editing (only testing y_min field)
            inspector_section._line_plot_display_section_handler.y_min_field.editing_finished("0.0")
            self.assertEqual(0.0, inspector_section._line_plot_display_section_handler._y_min_model.value)
            document_controller.handle_undo()
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_min_model.value)

    def test_line_plot_inspector_display_limits_update_when_using_auto_display(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.array([1,2]))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_section = inspector_panel.widget.find_widget_by_id("line_plot_display_inspector_section")
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_min_model.value)
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_max_model.value)
            line_plot_canvas_item = typing.cast(LinePlotCanvasItem.LinePlotCanvasItem, display_panel.display_canvas_item)
            line_plot_canvas_item.handle_auto_display()
            # these values are manually determined by the auto display algorithm.
            self.assertEqual(0.0, inspector_section._line_plot_display_section_handler._y_min_model.value)
            self.assertEqual(2.4, inspector_section._line_plot_display_section_handler._y_max_model.value)
            document_controller.handle_undo()
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_min_model.value)
            self.assertEqual(None, inspector_section._line_plot_display_section_handler._y_max_model.value)
            document_controller.handle_redo()
            self.assertEqual(0.0, inspector_section._line_plot_display_section_handler._y_min_model.value)
            self.assertEqual(2.4, inspector_section._line_plot_display_section_handler._y_max_model.value)

    def test_slice_inspector_section_uses_correct_dimension(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 4, 32), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_data_channel = display_item.display_data_channels[0]
            display_data_channel.slice_center = 16
            display_data_channel.slice_width = 4
            slice_inspector_section = Inspector.SliceInspectorSection(document_controller, display_item.display_data_channels[0])
            with contextlib.closing(slice_inspector_section):
                self.assertEqual(slice_inspector_section._slice_section_handler.slice_center_model.value, 16)
                self.assertEqual(slice_inspector_section._slice_section_handler.slice_center_maximum, 31)
                self.assertEqual(slice_inspector_section._slice_section_handler.slice_width_model.value, 4)
                self.assertEqual(slice_inspector_section._slice_section_handler.slice_width_maximum, 32)

    def test_image_display_inspector_shows_empty_fields_for_none_display_limits(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 4), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_data_channel = display_item.display_data_channels[0]
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_section = inspector_panel.widget.find_widget_by_id("image_data_inspector_section")
            display_data_channel.display_limits = None
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_low.text, None)
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_high.text, None)
            display_data_channel.display_limits = (None, None)
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_low.text, None)
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_high.text, None)
            display_data_channel.display_limits = (1, None)
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_low.text, "1.0")
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_high.text, None)
            display_data_channel.display_limits = (None, 2)
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_low.text, None)
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_high.text, "2.0")
            display_data_channel.display_limits = (1, 2)
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_low.text, "1.0")
            self.assertEqual(inspector_section.image_data_inspector_handler.display_limits_limit_high.text, "2.0")

    def test_image_display_inspector_sets_display_limits_when_text_is_changed(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 4), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_data_channel = display_item.display_data_channels[0]
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_section = inspector_panel.widget.find_widget_by_id("image_data_inspector_section")
            self.assertEqual(display_data_channel.display_limits, None)
            inspector_section.image_data_inspector_handler.display_limits_limit_low.editing_finished("1")
            self.assertEqual(display_data_channel.display_limits, (1.0, None))
            inspector_section.image_data_inspector_handler.display_limits_limit_high.editing_finished("2")
            self.assertEqual(display_data_channel.display_limits, (1.0, 2.0))
            inspector_section.image_data_inspector_handler.display_limits_limit_low.editing_finished("")
            self.assertEqual(display_data_channel.display_limits, (None, 2.0))
            inspector_section.image_data_inspector_handler.display_limits_limit_high.editing_finished("")
            self.assertEqual(display_data_channel.display_limits, None)

    def test_image_display_inspector_updates_data_range_when_data_changes(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.array([[1,2], [3,4]]))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_data_channel = display_item.display_data_channels[0]
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_section = inspector_panel.widget.find_widget_by_id("image_data_inspector_section")
            self.assertEqual(1, inspector_section.image_data_inspector_handler._model.data_range_low_model.value)
            self.assertEqual(4, inspector_section.image_data_inspector_handler._model.data_range_high_model.value)
            data_item.set_data(numpy.array([[5,6], [7,8]]))
            document_controller.periodic()
            self.assertEqual(5, inspector_section.image_data_inspector_handler._model.data_range_low_model.value)
            self.assertEqual(8, inspector_section.image_data_inspector_handler._model.data_range_high_model.value)

    def test_image_data_inspector_handles_missing_color_table(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 4), numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_data_channel = display_item.display_data_channels[0]
            display_data_channel.color_map_id = "__missing__"
            Inspector.ImageDataInspectorModel(document_controller, display_data_channel, display_item)

    def test_inspector_handles_deleted_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((32, 32)))
            document_model.append_data_item(data_item)
            document_controller.periodic()
            document_controller.select_data_item_in_data_panel(data_item=data_item)  # queues the update
            document_model.remove_data_item(data_item)  # removes item while still in queue
            document_controller.periodic()  # execute queue

    def test_inspector_handles_deleted_data_being_displayed(self):
        # if the inspector doesn't watch for the item being deleted, and the inspector's update display
        # doesn't get called during periodic before the item is deleted (which will naturally happen sometimes),
        # then there will be a pending call using a data item that doesn't exist.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.ones((8, 8)))
            document_model.append_data_item(data_item)
            document_controller.show_display_item(document_model.get_display_item_for_data_item(data_item))
            # document_controller.periodic()  # this makes it succeed in all cases
            document_model.remove_data_item(data_item)
            document_controller.periodic()

    def test_inspector_handles_empty_data_item(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem()
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.selected_display_panel = None
            document_controller.selected_display_panel = display_panel
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertTrue(len(inspector_panel._get_inspector_sections()) > 0)

    def test_inspector_handles_all_graphics_on_1d_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.ones((1024, )))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.selected_display_panel = None
            document_controller.selected_display_panel = display_panel
            document_controller.add_point_graphic()
            document_controller.add_line_graphic()
            document_controller.add_rectangle_graphic()
            document_controller.add_ellipse_graphic()
            document_controller.add_interval_graphic()
            display_item.graphic_selection.clear()  # make sure all graphics show up in inspector
            self.assertTrue(len(display_item.graphics) == 5)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertTrue(len(inspector_panel._get_inspector_sections()) > 0)

    def test_inspector_handles_all_graphics_on_2d_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.ones((256, 256)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.selected_display_panel = None
            document_controller.selected_display_panel = display_panel
            document_controller.add_point_graphic()
            document_controller.add_line_graphic()
            document_controller.add_rectangle_graphic()
            document_controller.add_ellipse_graphic()
            document_controller.add_interval_graphic()
            display_item.graphic_selection.clear()  # make sure all graphics show up in inspector
            self.assertTrue(len(display_item.graphics) == 5)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertTrue(len(inspector_panel._get_inspector_sections()) > 0)

    def test_inspector_handles_all_graphics_on_3d_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.ones((5, 5, 5)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.selected_display_panel = None
            document_controller.selected_display_panel = display_panel
            document_controller.add_point_graphic()
            document_controller.add_line_graphic()
            document_controller.add_rectangle_graphic()
            document_controller.add_ellipse_graphic()
            document_controller.add_interval_graphic()
            display_item.graphic_selection.clear()  # make sure all graphics show up in inspector
            self.assertTrue(len(display_item.graphics) == 5)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertTrue(len(inspector_panel._get_inspector_sections()) > 0)

    def test_updating_display_limits_on_fft_does_not_enter_update_cycle(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            d = numpy.random.randn(16, 16)
            d = (d - numpy.min(d)) / (numpy.amax(d) - numpy.amin(d)).astype(numpy.complex128)
            data_item = DataItem.DataItem(d)
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.selected_display_panel = None
            document_controller.selected_display_panel = display_panel
            count = [0]
            def property_changed(property_name):
                if property_name == "display_limits":
                    count[0] += 1
            with display_item.display_data_channels[0].property_changed_event.listen(property_changed):
                document_model.recompute_all()
                document_model.recompute_all()
                self.assertEqual(count[0], 0)

    def test_rectangle_dimensions_show_calibrated_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((256, 256, 37), 0, dtype=numpy.uint32))  # z, y, x
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.RectangleGraphic())
            display_item.calibration_style_id = "calibrated"
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm", scale=0.5))  # y
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm", scale=2.0))  # x
            rectangle_handler= GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, display_item.graphics[0])
            self.assertEqual(rectangle_handler._center_x_model.value, "256.0 mm")  # x
            self.assertEqual(rectangle_handler._center_y_model.value, "64.00 mm")  # y
            self.assertEqual(rectangle_handler._width_model.value, "512.0 mm")  # width
            self.assertEqual(rectangle_handler._height_model.value, "128.00 mm")  # height

    def test_move_to_center_button_moves_rectangle_to_center(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((32, 32)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            rectangle = Graphics.RectangleGraphic()
            rectangle.bounds = Geometry.FloatRect.from_tlhw(0.1, 0.1, 0.2, 0.2)
            display_item.add_graphic(rectangle)
            document_controller.selected_display_panel.set_display_panel_display_item(display_item)
            rectangle_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, rectangle)
            rectangle_handler._align_center_clicked(None)
            self.assertEqual(Geometry.FloatPoint(0.5, 0.5), rectangle.center)

    def test_line_dimensions_show_calibrated_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((100, 100, 37), 0, dtype=numpy.uint32))  # z, y, x
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_graphic = Graphics.LineGraphic()
            line_graphic.start = 0.2, 0.2
            line_graphic.end = 0.8, 0.8
            display_item.add_graphic(line_graphic)
            display_item.calibration_style_id = "calibrated"
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm", scale=0.5))  # y
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm", scale=2.0))  # x
            line_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, line_graphic)
            self.assertEqual(line_handler._x0_model.value, "40.0 mm")  # x0
            self.assertEqual(line_handler._y0_model.value, "10.00 mm")  # y0
            self.assertEqual(line_handler._x1_model.value, "160.0 mm")  # x1
            self.assertEqual(line_handler._y1_model.value, "40.00 mm")  # y1

    def test_point_dimensions_show_calibrated_units(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((256, 256, 37), 0, dtype=numpy.uint32))  # z, y, x
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.PointGraphic())
            display_item.calibration_style_id = "calibrated"
            display_item.data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm", scale=0.5))  # y
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm", scale=2.0))  # x
            point_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, display_item.graphics[0])
            self.assertEqual(point_handler._point_position_x_model.value, "256.0 mm")  # x
            self.assertEqual(point_handler._point_position_y_model.value, "64.00 mm")  # y

    def test_point_dimensions_show_calibrated_units_on_4d(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((16, 16, 24, 24), 0, dtype=numpy.uint32))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.PointGraphic())
            display_item.calibration_style_id = "calibrated"
            display_item.data_item.set_dimensional_calibration(0, Calibration.Calibration(units="mm", scale=0.5))  # a
            display_item.data_item.set_dimensional_calibration(1, Calibration.Calibration(units="mm", scale=2.0))  # b
            display_item.data_item.set_dimensional_calibration(2, Calibration.Calibration(units="nm", scale=0.5))  # y
            display_item.data_item.set_dimensional_calibration(3, Calibration.Calibration(units="nm", scale=2.0))  # x
            point_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, display_item.graphics[0])
            self.assertEqual("6.00 nm", point_handler._point_position_y_model.value)  # y
            self.assertEqual("24.0 nm", point_handler._point_position_x_model.value)  # x

    def test_pixel_center_rounding_correct_on_odd_dimensioned_image(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((139, 89), 0, dtype=numpy.uint32))  # y, x
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            point_graphic = Graphics.PointGraphic()
            point_graphic.position = 0.5, 0.5
            display_item.add_graphic(point_graphic)
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            # check the values
            display_item.calibration_style_id = "pixels-center"
            document_controller.periodic()  # needed to build the inspector
            point_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            self.assertEqual(point_handler._point_position_x_model.value, "0.0")  # x
            self.assertEqual(point_handler._point_position_y_model.value, "0.0")  # y

    def test_editing_pixel_width_on_rectangle_adjusts_rectangle_properly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((100, 50), 0, dtype=numpy.uint32))  # y, x
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            point_graphic = Graphics.RectangleGraphic()
            display_item.add_graphic(point_graphic)
            # find the inspector panel
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            display_item.calibration_style_id = "pixels-center"
            document_controller.periodic()  # needed to update the inspector
            rectangle_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            x_model = rectangle_handler._center_x_model
            y_model = rectangle_handler._center_y_model
            width_model = rectangle_handler._width_model
            height_model = rectangle_handler._height_model
            self.assertEqual(x_model.value, "0.0")  # x
            self.assertEqual(y_model.value, "0.0")  # y
            self.assertEqual(width_model.value, "50.0")  # width
            self.assertEqual(height_model.value, "100.0")  # height
            width_model.value = "40"
            document_controller.periodic()  # needed to update the inspector
            self.assertEqual(x_model.value, "0.0")  # x
            self.assertEqual(y_model.value, "0.0")  # y
            self.assertEqual(width_model.value, "40.0")  # width
            self.assertEqual(height_model.value, "100.0")  # height

    def test_undo_after_rectangle_width_and_rotation_changes_in_graphics_inspector_restores_only_rotation(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((100, 100)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            rectangle = Graphics.RectangleGraphic()
            display_item.add_graphic(rectangle)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            display_item.calibration_style_id = "pixels-center"
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            rectangle_handler = inspector_panel.column.find_widget_by_id("graphics_inspector_section")._handler._graphic_handlers[0]
            rectangle_handler._width_model.value = "40"
            rectangle_handler._rotation_model.value = math.radians(30)
            document_controller.handle_undo()
            self.assertAlmostEqual(0.4, rectangle.size[1])
            self.assertAlmostEqual(0.0, rectangle.rotation)

    def test_undo_after_rectangle_width_and_rotation_changes_in_computation_inspector_restores_only_rotation(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((100, 100, 4)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            pick_data_item = document_model.get_pick_region_new(display_item, data_item)
            computation = document_model.get_data_item_computation(pick_data_item)
            region_variable = computation._get_variable("region")
            rectangle = region_variable.bound_item.value
            handler = ComputationInspector.GraphicHandler(document_controller, computation, region_variable, rectangle)
            width_binding = handler.get_binding(rectangle, "width", None)
            rotation_binding = handler.get_binding(rectangle, "rotation_deg", None)
            width_binding.update_source("40")
            rotation_binding.update_source("30")
            document_controller.handle_undo()
            self.assertAlmostEqual(0.4, rectangle.size[1])
            self.assertAlmostEqual(0.0, rectangle.rotation)
            width_binding.close()
            rotation_binding.close()
            handler.close()

    def test_interval_dimensions_show_calibrated_units_on_single_spectrum(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((100, ), 0, dtype=numpy.uint32))  # time, energy
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            interval_graphic = Graphics.IntervalGraphic()
            interval_graphic.start = 0.2
            interval_graphic.end = 0.4
            display_item.add_graphic(interval_graphic)
            display_item.calibration_style_id = "calibrated"
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="eV", scale=2.0))  # energy
            interval_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, interval_graphic)
            self.assertEqual("40.0 eV", interval_handler._start_model.value)  # energy
            self.assertEqual("80.0 eV", interval_handler._end_model.value)  # energy

    def test_interval_dimensions_show_calibrated_units_on_sequence_of_spectra(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((3, 100), 0, dtype=numpy.uint32))  # time, energy
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            interval_graphic = Graphics.IntervalGraphic()
            interval_graphic.start = 0.2
            interval_graphic.end = 0.4
            display_item.add_graphic(interval_graphic)
            display_item.calibration_style_id = "calibrated"
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="s", scale=1.0))  # time
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="eV", scale=2.0))  # energy
            interval_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, interval_graphic)
            self.assertEqual("40.0 eV", interval_handler._start_model.value)  # energy
            self.assertEqual("80.0 eV", interval_handler._end_model.value)  # energy

    def test_interval_dimensions_show_calibrated_units_on_composite_line_plot(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.full((100, ), 0, dtype=numpy.uint32))  # time, energy
            data_item2 = DataItem.DataItem(numpy.full((100, ), 1, dtype=numpy.uint32))  # time, energy
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2, False)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            display_item.append_display_data_channel(DisplayItem.DisplayDataChannel(data_item=data_item2))
            interval_graphic = Graphics.IntervalGraphic()
            interval_graphic.start = 0.2
            interval_graphic.end = 0.4
            display_item.add_graphic(interval_graphic)
            display_item.calibration_style_id = "calibrated"
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="eV", scale=2.0))  # energy
            interval_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, interval_graphic)
            self.assertEqual("40.0 eV", interval_handler._start_model.value)  # energy
            self.assertEqual("80.0 eV", interval_handler._end_model.value)  # energy

    def test_3d_data_dimensions_show_calibrated(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.ones((2, 4, 8)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1)))
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="nm", scale=1.0))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="nm", scale=1.0))
            data_item.set_dimensional_calibration(2, Calibration.Calibration(units="eV", scale=1.0))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            point_graphic = Graphics.PointGraphic()
            point_graphic.position = Geometry.FloatPoint(0.5, 0.5)
            display_item.add_graphic(point_graphic)
            display_item.calibration_style_id = "relative-top-left"
            point_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, point_graphic)
            point_handler._point_position_x_model.value = "0.75"
            point_handler._point_position_y_model.value = "0.25"
            self.assertEqual(Geometry.FloatPoint(0.25, 0.75), point_graphic.position)
            display_item.calibration_style_id = "calibrated"
            self.assertEqual("3.0 nm", point_handler._point_position_x_model.value)
            self.assertEqual("0.5 nm", point_handler._point_position_y_model.value)

    def test_4d_data_dimensions_show_calibrated(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.ones((2, 3, 4, 8)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 2)))
            data_item.set_dimensional_calibration(0, Calibration.Calibration(units="nm", scale=1.0))
            data_item.set_dimensional_calibration(1, Calibration.Calibration(units="nm", scale=1.0))
            data_item.set_dimensional_calibration(2, Calibration.Calibration(units="cm", scale=1.0))
            data_item.set_dimensional_calibration(3, Calibration.Calibration(units="cm", scale=1.0))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            point_graphic = Graphics.PointGraphic()
            point_graphic.position = Geometry.FloatPoint(0.5, 0.5)
            display_item.add_graphic(point_graphic)
            display_item.calibration_style_id = "relative-top-left"
            point_handler = GraphicsInspector.GraphicsInspectorHandler(document_controller, display_item, point_graphic)
            point_handler._point_position_x_model.value = "0.75"
            point_handler._point_position_y_model.value = "0.25"
            self.assertEqual(Geometry.FloatPoint(0.25, 0.75), point_graphic.position)
            display_item.calibration_style_id = "calibrated"
            self.assertEqual("6.0 cm", point_handler._point_position_x_model.value)
            self.assertEqual("1.0 cm", point_handler._point_position_y_model.value)

    def test_calibration_inspector_updates_for_when_data_shape_changes(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10, 10)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertIn(Inspector.SliceInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))
            data_item.set_data(numpy.zeros((10, 10)))
            document_controller.periodic()
            self.assertNotIn(Inspector.SliceInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))

    def test_calibration_inspector_updates_for_when_empty_data_item_displayed_as_line_plot_gets_data(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem()
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.add_graphic(Graphics.IntervalGraphic())
            display_item.display_type = "line_plot"
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()
            data_item.set_data(numpy.zeros((10, )))

    def test_inspector_updates_for_new_data_item(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            # configure workspace
            d = {"type": "splitter", "orientation": "vertical", "splits": [0.5, 0.5], "children": [
                {"type": "image", "uuid": "0569ca31-afd7-48bd-ad54-5e2bb9f21102", "identifier": "a", "selected": True},
                {"type": "image", "uuid": "acd77f9f-2f6f-4fbf-af5e-94330b73b997", "identifier": "b"}]}
            workspace_2x1 = document_controller.workspace_controller.new_workspace("2x1", d)
            document_controller.workspace_controller.change_workspace(workspace_2x1)
            # put data item in first area
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            # print("data_item {}".format(data_item))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            expected_inspector_section_count = len(inspector_panel._get_inspector_sections())
            # process to add new data item
            new_data_item = document_controller.processing_invert().data_item
            # print("new_data_item {}".format(new_data_item))
            document_model.recompute_all()
            document_controller.periodic()  # update the inspector
            new_display_panel = document_controller.selected_display_panel
            self.assertNotEqual(new_display_panel, display_panel)
            self.assertEqual(new_display_panel.data_item, new_data_item)
            actual_inspector_section_count = len(inspector_panel._get_inspector_sections())
            self.assertEqual(expected_inspector_section_count, actual_inspector_section_count)

    def test_data_item_with_no_data_displays_as_line_plot(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem()
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()

    def test_inspector_updates_when_graphic_associated_with_pick_is_deleted(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((16, 16, 64)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_model.recompute_all()
            document_controller.periodic()
            expected_inspector_section_count = len(inspector_panel._get_inspector_sections())
            # add the point graphic, ensure that inspector is updated with just a section for point graphic
            self.assertEqual(len(document_controller.selected_display_item.graphic_selection.indexes), 0)  # make sure graphic is not selected
            document_model.get_pick_new(display_item, display_item.data_item)
            self.assertEqual(document_controller.selected_data_item, data_item)
            document_controller.selected_display_item.graphic_selection.add(0)
            document_model.recompute_all()
            document_controller.periodic()
            graphic_inspector_section_count = len(inspector_panel._get_inspector_sections())
            self.assertNotEqual(expected_inspector_section_count, graphic_inspector_section_count)
            # now remove the point graphic and ensure that inspector inspecting data item again
            self.assertEqual(len(document_controller.selected_display_item.graphic_selection.indexes), 1)  # make sure graphic is selected
            document_controller.remove_selected_graphics()
            document_model.recompute_all()
            document_controller.periodic()
            self.assertEqual(len(document_controller.selected_display_item.graphic_selection.indexes), 0)  # make sure graphic is not selected
            actual_inspector_section_count = len(inspector_panel._get_inspector_sections())
            self.assertEqual(expected_inspector_section_count, actual_inspector_section_count)

    def test_spot_graphic_inspector_updates_without_exception(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((16, 16)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertIsNone(inspector_panel.column.find_widget_by_id("graphics_inspector_section"))
            document_controller.add_spot_graphic()
            document_controller.periodic()
            graphics_section = inspector_panel.column.find_widget_by_id("graphics_inspector_section")
            self.assertIsNotNone(graphics_section)
            self.assertIn("Spot Graphic", (i._graphic_type_model.value for i in graphics_section._handler._graphic_handlers))

    def test_band_pass_graphic_inspector_updates_without_exception(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((16, 16)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertIsNone(inspector_panel.column.find_widget_by_id("graphics_inspector_section"))
            document_controller.add_band_pass_graphic()
            document_controller.periodic()
            graphics_section = inspector_panel.column.find_widget_by_id("graphics_inspector_section")
            self.assertIsNotNone(graphics_section)
            self.assertIn("Band-Pass Graphic", (i._graphic_type_model.value for i in graphics_section._handler._graphic_handlers))

    def test_wedge_graphic_inspector_updates_without_exception(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((16, 16)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertIsNone(inspector_panel.column.find_widget_by_id("graphics_inspector_section"))
            document_controller.add_angle_graphic()
            document_controller.periodic()
            graphics_section = inspector_panel.column.find_widget_by_id("graphics_inspector_section")
            self.assertIsNotNone(graphics_section)
            self.assertIn("Angular Graphic", (i._graphic_type_model.value for i in graphics_section._handler._graphic_handlers))

    def test_graphic_inspector_updates_for_when_data_shape_changes(self):
        # change from 2d item with a rectangle to a 1d item. what happens?
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((16, 16)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            self.assertNotIn(Inspector.LinePlotDisplayInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))
            data_item.set_data(numpy.zeros((10, )))
            document_controller.periodic()
            self.assertIn(Inspector.LinePlotDisplayInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))
            data_item.set_data(numpy.zeros((10, 10)))
            document_controller.periodic()
            self.assertNotIn(Inspector.LinePlotDisplayInspectorSection, (type(i) for i in inspector_panel._get_inspector_sections()))

    def test_calibration_inspector_shows_correct_labels_for_1d(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, )))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channels[0], display_item)
            with contextlib.closing(calibration_section):
                self.assertEqual(1, len(calibration_section._dimensional_calibrations_model.items))
                dimensional_calibration_model = calibration_section._dimensional_calibrations_model.items[0]
                self.assertEqual("Channel", dimensional_calibration_model.axis_name)

    def test_calibration_inspector_shows_correct_labels_for_2d(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                self.assertEqual(2, len(calibration_section._dimensional_calibrations_model.items))
                self.assertEqual("Y", calibration_section._dimensional_calibrations_model.items[0].axis_name)
                self.assertEqual("X", calibration_section._dimensional_calibrations_model.items[1].axis_name)

    def test_calibration_inspector_shows_correct_labels_for_3d(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8, 16)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                self.assertEqual(3, len(calibration_section._dimensional_calibrations_model.items))
                self.assertEqual("0", calibration_section._dimensional_calibrations_model.items[0].axis_name)
                self.assertEqual("1", calibration_section._dimensional_calibrations_model.items[1].axis_name)
                self.assertEqual("2", calibration_section._dimensional_calibrations_model.items[2].axis_name)

    def test_computation_inspector_updates_when_computation_variable_type_changes(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            document_model.append_data_item(data_item)
            computation = document_model.create_computation()
            x = computation.create_variable("x", "integral", 0)
            document_model.set_data_item_computation(data_item, computation)
            display_panel = document_controller.selected_display_panel
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            inspector_section = next(x for x in inspector_panel._get_inspector_sections() if isinstance(x, Inspector.ComputationInspectorSection))
            line_edit_widget1 = inspector_section.find_widget_by_id("value")
            line_edit_widget1.editing_finished("1")
            self.assertEqual(x.value, 1)
            x.value_type = Symbolic.ComputationVariableType.REAL
            document_controller.periodic()
            line_edit_widget2 = inspector_section.find_widget_by_id("value")
            line_edit_widget2.editing_finished("1.1")
            self.assertEqual(x.value, 1.1)

    def test_computation_inspector_label_follows_computation_label(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            document_model.append_data_item(data_item)
            computation = document_model.create_computation()
            computation.create_variable("x", "integral", 0)
            computation.label = "Label1"
            document_model.set_data_item_computation(data_item, computation)
            display_panel = document_controller.selected_display_panel
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            inspector_section = next(x for x in inspector_panel._get_inspector_sections() if isinstance(x, Inspector.ComputationInspectorSection))
            label_widget = inspector_section.find_widget_by_id("computation_label")
            self.assertEqual("Label1", label_widget.text)
            computation.label = "Label2"
            document_controller.periodic()
            self.assertEqual("Label2", label_widget.text)

    def test_computation_inspector_handles_computation_variable_checkbox_and_undo_redo_cycle(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            new_data_item = document_model.get_transpose_flip_new(display_item, display_item.data_item)
            new_display_item = document_model.get_display_item_for_data_item(new_data_item)
            document_model.recompute_all()
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(new_display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            computation = document_model.get_data_item_computation(new_data_item)
            self.assertFalse(computation.get_input_value("do_transpose"))
            inspector_section = next(x for x in inspector_panel._get_inspector_sections() if isinstance(x, Inspector.ComputationInspectorSection))
            cb_widget = inspector_section.find_widget_by_id("value")
            cb_widget.checked = True
            self.assertTrue(computation.get_input_value("do_transpose"))
            document_controller.handle_undo()
            self.assertFalse(computation.get_input_value("do_transpose"))
            document_controller.handle_redo()
            self.assertTrue(computation.get_input_value("do_transpose"))

    def test_computation_inspector_handles_computation_variable_slider_and_undo_redo_cycle(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            new_data_item = document_model.get_gaussian_blur_new(display_item, display_item.data_item)
            new_display_item = document_model.get_display_item_for_data_item(new_data_item)
            document_model.recompute_all()
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(new_display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            computation = document_model.get_data_item_computation(new_data_item)
            old_sigma = computation.get_input_value("sigma")
            inspector_section = next(x for x in inspector_panel._get_inspector_sections() if isinstance(x, Inspector.ComputationInspectorSection))
            slider_widget = inspector_section.find_widget_by_id("slider_value")
            slider_widget.value = 0
            self.assertEqual(0, computation.get_input_value("sigma"))
            document_controller.handle_undo()
            self.assertEqual(old_sigma, computation.get_input_value("sigma"))
            document_controller.handle_redo()
            self.assertEqual(0, computation.get_input_value("sigma"))

    def test_computation_inspector_handles_computation_variable_int_and_undo_redo_cycle(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            new_data_item = document_model.get_histogram_new(display_item, display_item.data_item)
            new_display_item = document_model.get_display_item_for_data_item(new_data_item)
            document_model.recompute_all()
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_panel_display_item(new_display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            computation = document_model.get_data_item_computation(new_data_item)
            old_bins = computation.get_input_value("bins")
            inspector_section = Inspector.ComputationInspectorSection(ComputationInspector.ComputationInspectorContext(document_controller), new_data_item)
            with contextlib.closing(inspector_section):
                field_widget = inspector_section.find_widget_by_id("value")
                field_widget.editing_finished("100")
                self.assertEqual(100, computation.get_input_value("bins"))
                document_controller.handle_undo()
                self.assertEqual(old_bins, computation.get_input_value("bins"))
                document_controller.handle_redo()
                self.assertEqual(100, computation.get_input_value("bins"))

    def test_computation_inspector_handles_computation_variable_specifier_and_undo_redo_cycle(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, 10)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            new_data_item = document_model.get_invert_new(display_item, display_item.data_item)
            document_model.recompute_all()
            computation = document_model.get_data_item_computation(new_data_item)
            self.assertEqual({data_item}, computation.get_variable_input_items("src"))
            command = ComputationInspector.ChangeComputationVariableCommand(document_model, computation, computation._get_variable("src"), specified_object=None)
            command.perform()
            document_controller.push_undo_command(command)
            self.assertIsNone(computation.get_input("src"))
            self.assertTrue(document_controller._undo_stack.can_undo)
            document_controller.handle_undo()
            self.assertEqual({data_item}, computation.get_variable_input_items("src"))
            document_controller.handle_redo()
            self.assertIsNone(computation.get_input("src"))

    def test_change_property_command_multiple_undo(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            document_model.append_data_item(data_item)
            session_metadata = data_item.session_metadata
            session_metadata["site"] = "S"
            session_metadata["instrument"] = "I"
            session_metadata["task"] = "T"
            data_item.session_metadata = session_metadata
            session_metadata = data_item.session_metadata
            session_metadata["site"] = "SS"
            command = Inspector.ChangePropertyCommand(document_model, data_item, "session_metadata", session_metadata)
            command.perform()
            document_controller.push_undo_command(command)
            session_metadata = data_item.session_metadata
            session_metadata["instrument"] = "II"
            command = Inspector.ChangePropertyCommand(document_model, data_item, "session_metadata", session_metadata)
            command.perform()
            document_controller.push_undo_command(command)
            session_metadata = data_item.session_metadata
            session_metadata["task"] = "TT"
            command = Inspector.ChangePropertyCommand(document_model, data_item, "session_metadata", session_metadata)
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual(1, document_controller._undo_stack._undo_count)
            self.assertEqual({"site": "SS", "instrument": "II", "task": "TT"}, data_item.session_metadata)
            document_controller.handle_undo()
            self.assertEqual(0, document_controller._undo_stack._undo_count)
            self.assertEqual({"site": "S", "instrument": "I", "task": "T"}, data_item.session_metadata)
            document_controller.handle_redo()
            self.assertEqual(1, document_controller._undo_stack._undo_count)
            self.assertEqual({"site": "SS", "instrument": "II", "task": "TT"}, data_item.session_metadata)

    def test_change_property_command_with_different_properties_multiple_undo(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            document_model.append_data_item(data_item)
            command = Inspector.ChangePropertyCommand(document_model, data_item, "title", "T")
            command.perform()
            document_controller.push_undo_command(command)
            command = Inspector.ChangePropertyCommand(document_model, data_item, "caption", "C")
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual(2, document_controller._undo_stack._undo_count)
            document_controller.handle_undo()
            self.assertEqual("T", data_item.title)
            document_controller.handle_undo()
            self.assertEqual(0, document_controller._undo_stack._undo_count)

    def test_change_intensity_calibration_command(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            document_model.append_data_item(data_item)
            command = Inspector.ChangeIntensityCalibrationCommand(document_model, data_item, Calibration.Calibration(scale=3))
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual(Calibration.Calibration(scale=3), data_item.intensity_calibration)
            document_controller.handle_undo()
            self.assertEqual(Calibration.Calibration(), data_item.intensity_calibration)
            document_controller.handle_redo()
            self.assertEqual(Calibration.Calibration(scale=3), data_item.intensity_calibration)

    def test_change_dimensional_calibrations_command(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((256, 256), numpy.uint32))
            document_model.append_data_item(data_item)
            command = Inspector.ChangeDimensionalCalibrationsCommand(document_model, data_item, [Calibration.Calibration(scale=2), Calibration.Calibration(scale=3)])
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual([Calibration.Calibration(scale=2), Calibration.Calibration(scale=3)], list(data_item.dimensional_calibrations))
            document_controller.handle_undo()
            self.assertEqual([Calibration.Calibration(), Calibration.Calibration()], list(data_item.dimensional_calibrations))
            document_controller.handle_redo()
            self.assertEqual([Calibration.Calibration(scale=2), Calibration.Calibration(scale=3)], list(data_item.dimensional_calibrations))

    def test_change_display_type_command(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((2, 256)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            command = Inspector.ChangeDisplayTypeCommand(document_model, display_item, "image")
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual("image", display_item.display_type)
            document_controller.handle_undo()
            self.assertEqual("line_plot", display_item.display_type)
            document_controller.handle_redo()
            self.assertEqual("image", display_item.display_type)

    def test_display_type_chooser_of_item_with_unknown_display_type_shows_the_stored_type(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8,)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "plug_in.not_installed"
            display_type_chooser = Inspector.DisplayTypeChooserHandler(display_item, document_controller)
            self.assertEqual("plug_in.not_installed", display_type_chooser._display_type_items[display_type_chooser._current_index])

    def test_remove_display_layer_command(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, )))
            data_item2 = DataItem.DataItem(numpy.zeros((8, )))
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.append_display_data_channel_for_data_item(data_item2)
            self.assertEqual(2, len(display_item.display_data_channels))
            self.assertEqual(2, len(display_item.display_layers))
            self.assertEqual(display_item.display_data_channels[0], display_item.display_layers[0].display_data_channel)
            self.assertEqual(display_item.display_data_channels[1], display_item.display_layers[1].display_data_channel)
            command = Inspector.RemoveDisplayDataChannelCommand(document_controller, display_item, display_item.display_data_channels[1])
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual(1, len(display_item.display_data_channels))
            self.assertEqual(1, len(display_item.display_layers))
            self.assertEqual(display_item.display_data_channels[0], display_item.display_layers[0].display_data_channel)
            command.undo()
            self.assertEqual(2, len(display_item.display_data_channels))
            self.assertEqual(2, len(display_item.display_layers))
            self.assertEqual(display_item.display_data_channels[0], display_item.display_layers[0].display_data_channel)
            self.assertEqual(display_item.display_data_channels[1], display_item.display_layers[1].display_data_channel)
            command.redo()
            self.assertEqual(1, len(display_item.display_data_channels))
            self.assertEqual(1, len(display_item.display_layers))
            self.assertEqual(display_item.display_data_channels[0], display_item.display_layers[0].display_data_channel)

    def test_change_display_layer_property_command(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, )))
            data_item2 = DataItem.DataItem(numpy.zeros((8, )))
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.append_display_data_channel_for_data_item(data_item2)
            self.assertIsNone(display_item.get_display_layer_property(1, "label"))
            command = Inspector.ChangeDisplayLayerPropertyCommand(document_model, display_item, 1, "label", "A")
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual("A", display_item.get_display_layer_property(1, "label"))
            command.undo()
            self.assertIsNone(display_item.get_display_layer_property(1, "label"))
            command.redo()
            self.assertEqual("A", display_item.get_display_layer_property(1, "label"))

    def test_redo_of_repeated_display_layer_label_edits_in_inspector_restores_last_label(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8,)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # needed to build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            line_plot_display_layer_model = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0]._line_plot_display_layer_model
            # edit the label twice, as a person typing does; the edits merge into one undo entry.
            line_plot_display_layer_model.label_model.value = "x"
            line_plot_display_layer_model.label_model.value = "xy"
            document_controller.handle_undo()
            document_controller.handle_redo()
            self.assertEqual("xy", display_item.get_display_layer_property(0, "label"))

    def test_choosing_the_first_display_layer_plot_kind_in_inspector_stores_the_default(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8,))))
            display_item = document_model.display_items[0]
            display_item.display_layers[0].plot_kind = "line"
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            handler = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0]
            handler.plot_kind_choice_model.index = 0
            self.assertIsNone(display_item.display_layers[0].plot_kind)

    def test_inspector_shows_display_layer_plot_kind_and_style_it_does_not_know_without_changing_them(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8,))))
            display_item = document_model.display_items[0]
            display_layer = display_item.display_layers[0]
            display_layer.plot_kind = "spline"
            display_layer.marker_shape = "star"
            display_layer.stroke_dash = "dash_dot"
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            handler = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0]
            shown_items = tuple(choice_model.items[choice_model.index] for choice_model in
                                (handler.plot_kind_choice_model, handler.marker_shape_choice_model, handler.stroke_dash_choice_model))
            self.assertEqual(("spline", "star", "dash_dot"), shown_items)
            self.assertEqual(("spline", "star", "dash_dot"), (display_layer.plot_kind, display_layer.marker_shape, display_layer.stroke_dash))

    def test_inspector_shows_display_layer_plot_kind_it_does_not_know_after_undo_in_a_rebuilt_inspector(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8,))))
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8,))))
            display_item = document_model.display_items[0]
            display_item.display_layers[0].plot_kind = "spline"
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0].plot_kind_choice_model.index = 1
            # show another display and then this one again, which rebuilds the inspector while the layer is a line.
            display_panel.set_display_panel_display_item(document_model.display_items[1])
            document_controller.periodic()
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()
            document_controller.handle_undo()
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            plot_kind_choice_model = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0].plot_kind_choice_model
            self.assertEqual("spline", plot_kind_choice_model.items[plot_kind_choice_model.index])

    def test_choosing_a_plot_kind_drops_the_unknown_one(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8,))))
            display_item = document_model.display_items[0]
            display_layer = display_item.display_layers[0]
            display_layer.plot_kind = "spline"
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            plot_kind_choice_model = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0].plot_kind_choice_model
            plot_kind_choice_model.index = 1
            self.assertEqual("line", display_layer.plot_kind)
            self.assertNotIn("spline", plot_kind_choice_model.items)

    def test_clearing_display_layer_marker_size_in_inspector_restores_the_default(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            document_model.append_data_item(DataItem.DataItem(numpy.zeros((8,))))
            display_item = document_model.display_items[0]
            display_item.display_layers[0].marker_size = 4.0
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()  # build the inspector
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            handler = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0]
            handler._line_plot_display_layer_model.marker_size_model.value = handler.marker_size_converter.convert_back(str())
            self.assertIsNone(display_item.display_layers[0].marker_size)

    def test_change_display_layer_data_command(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, )))
            data_item2 = DataItem.DataItem(numpy.zeros((8, )))
            data_item3 = DataItem.DataItem(numpy.zeros((8, )))
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2)
            document_model.append_data_item(data_item3)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.append_display_data_channel_for_data_item(data_item2)
            display_item.append_display_data_channel(DisplayItem.DisplayDataChannel(data_item3))
            self.assertEqual(3, len(display_item.display_data_channels))
            self.assertEqual(2, len(display_item.display_layers))
            self.assertEqual(display_item.display_data_channels[1], display_item.get_display_layer_display_data_channel(1))
            command = Inspector.ChangeDisplayLayerDisplayDataChannelCommand(document_model, display_item, display_item.display_layers[1], display_item.display_data_channels[2])
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual(display_item.display_data_channels[2], display_item.get_display_layer_display_data_channel(1))
            command.undo()
            self.assertEqual(display_item.display_data_channels[1], display_item.get_display_layer_display_data_channel(1))
            command.redo()
            self.assertEqual(display_item.display_data_channels[2], display_item.get_display_layer_display_data_channel(1))

    def test_setting_display_layer_to_no_display_data_channel_and_back(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            display_panel = document_controller.selected_display_panel
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8,)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_layer = typing.cast(DisplayItem.DisplayLayer, display_item.display_layers[0])
            display_layer.display_data_channel = None
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            line_plot_display_layers_section = typing.cast(Inspector.LinePlotDisplayLayersInspectorSection, inspector_panel.widget.find_widget_by_id("line_plot_display_layers_inspector_section"))
            line_plot_display_layer_model = line_plot_display_layers_section._handler._line_plot_display_layer_handlers[0]._line_plot_display_layer_model
            line_plot_display_layer_model.data_index_model.value = None
            line_plot_display_layer_model.data_index_model.value = 0
            line_plot_display_layer_model.data_index_model.value = None
            line_plot_display_layer_model.data_index_model.value = 0

    def test_graphic_property_binding_handles_removed_graphic(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((10, )))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)

            interval = Graphics.IntervalGraphic()
            display_item.add_graphic(interval)
            interval2 = Graphics.IntervalGraphic()
            display_item.add_graphic(interval2)

            data_item2 = DataItem.DataItem(numpy.zeros((10, )))
            document_model.append_data_item(data_item2)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            data_item3 = DataItem.DataItem(numpy.zeros((10, )))
            document_model.append_data_item(data_item3)
            display_item3 = document_model.get_display_item_for_data_item(data_item3)

            computation = document_model.create_computation()
            computation.create_input_item("src", Symbolic.make_item(data_item))
            computation.create_input_item("interval", Symbolic.make_item(interval))
            computation.create_input_item("interval2", Symbolic.make_item(interval2))
            computation.create_output_item("dst", Symbolic.make_item(data_item2))
            computation.create_output_item("dst2", Symbolic.make_item(data_item3))
            document_model.append_computation(computation)
            document_model.recompute_all()
            interval2.source = interval
            display_item.append_display_data_channel_for_data_item(data_item2)
            display_item.append_display_data_channel_for_data_item(data_item3)

            binding = ComputationInspector.CalibratedValueBinding(-1, display_item, ComputationInspector.ChangeGraphicPropertyBinding(document_controller, display_item, interval2, "start"))
            with contextlib.closing(binding):
                display_item.remove_graphic(interval).close()

    def test_contrast_converters(self):
        self.assertEqual("1 / 4.00", Inspector.ContrastStringConverter().convert(0.25))
        self.assertEqual("2.50", Inspector.ContrastStringConverter().convert(2.5))
        self.assertEqual(0.25, Inspector.ContrastStringConverter().convert_back("1 / 4.00"))
        self.assertEqual(2.5, Inspector.ContrastStringConverter().convert_back("2.50"))
        self.assertEqual(0, Inspector.ContrastIntegerConverter(100).convert(0.1))
        self.assertEqual(100, Inspector.ContrastIntegerConverter(100).convert(10.0))
        self.assertEqual(0.1, Inspector.ContrastIntegerConverter(100).convert_back(0))
        self.assertEqual(10.0, Inspector.ContrastIntegerConverter(100).convert_back(100))
        # test invalid value case
        self.assertEqual("0.00", Inspector.ContrastStringConverter().convert(0.0))
        self.assertEqual(0.0, Inspector.ContrastStringConverter().convert_back("0.00"))
        self.assertEqual(100, Inspector.ContrastIntegerConverter(100).convert(0.0))
        self.assertEqual(10.0, Inspector.ContrastIntegerConverter(100).convert_back(100))

    def test_gamma_converters(self):
        self.assertEqual("1 / 4.000", Inspector.GammaStringConverter().convert(0.25))
        self.assertEqual("2.50", Inspector.GammaStringConverter().convert(2.5))
        self.assertEqual(0.25, Inspector.GammaStringConverter().convert_back("1 / 4.00"))
        self.assertEqual(2.5, Inspector.GammaStringConverter().convert_back("2.50"))
        self.assertEqual(100, Inspector.GammaIntegerConverter().convert(0.1))
        self.assertEqual(0, Inspector.GammaIntegerConverter().convert(10.0))
        self.assertEqual(0.1, Inspector.GammaIntegerConverter().convert_back(100))
        self.assertEqual(10.0, Inspector.GammaIntegerConverter().convert_back(0))
        # test invalid value case
        self.assertEqual("0.00", Inspector.GammaStringConverter().convert(0.0))
        self.assertEqual(0.0, Inspector.GammaStringConverter().convert_back("0.00"))
        self.assertEqual(0, Inspector.GammaIntegerConverter().convert(0.0))
        self.assertEqual(0.1, Inspector.GammaIntegerConverter().convert_back(100))

    def test_line_plot_inspector_handles_legend_position(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.DataItem(numpy.zeros((32,)))
            data_item2 = DataItem.DataItem(numpy.zeros((32,)))
            document_model.append_data_item(data_item)
            document_model.append_data_item(data_item2, False)
            display_item = document_model.get_display_item_for_data_item(data_item)
            display_item.display_type = "line_plot"
            display_item.append_display_data_channel(DisplayItem.DisplayDataChannel(data_item=data_item2))
            display_panel.set_display_panel_display_item(display_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            document_controller.periodic()
            inspector_panel.show()
            self.assertNotEqual("outer-left", display_item.get_display_property("legend_position"))
            display_item.set_display_property("legend_position", "outer-left")
            self.assertEqual("outer-left", display_item.get_display_property("legend_position"))
            display_item.set_display_property("legend_position", "outer-right")
            self.assertEqual("outer-right", display_item.get_display_property("legend_position"))
            display_item.set_display_property("legend_position", "outer-space")  # dummy value

    def test_activating_inspector_should_not_trigger_data_item_change(self) -> None:
        # this error occurred because the inspector was setting the calibration on the wrong data item
        # when it changed.
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item1 = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(
                data=numpy.zeros((32, 32)),
                dimensional_calibrations=[Calibration.Calibration(units="x"), Calibration.Calibration()],
                intensity_calibration=Calibration.Calibration(units="u"))
            )
            data_item2 = DataItem.DataItem(numpy.zeros((32, 32)))
            document_model.append_data_item(data_item1)
            document_model.append_data_item(data_item2)
            last_modified1 = data_item1.modified
            last_modified2 = data_item2.modified
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_panel.show()
            display_panel.set_display_panel_display_item(display_item2)
            document_controller.periodic()
            display_panel.set_display_panel_display_item(display_item1)
            document_controller.periodic()
            self.assertEqual(last_modified1, data_item1.modified)
            self.assertEqual(last_modified2, data_item2.modified)
            display_panel.set_display_panel_display_item(display_item2)
            document_controller.periodic()
            self.assertEqual(last_modified1, data_item1.modified)
            self.assertEqual(last_modified2, data_item2.modified)

    def test_editing_calibrations_in_inspector_update_data_item(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            display_panel = document_controller.selected_display_panel
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(
                data=numpy.zeros((32, 32)),
                dimensional_calibrations=[Calibration.Calibration(units="x"), Calibration.Calibration()],
                intensity_calibration=Calibration.Calibration(units="u"))
            )
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            inspector_panel = document_controller.find_dock_panel("inspector-panel")
            inspector_panel.show()
            display_panel.set_display_panel_display_item(display_item)
            document_controller.periodic()
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                intensity_calibration_model = calibration_section._intensity_calibration_model
                intensity_calibration_model.units = "v"
                self.assertEqual("v", data_item.intensity_calibration.units)
                dimensional_calibration_model = calibration_section._dimensional_calibrations_model.items[1]
                dimensional_calibration_model.units = "y"
                self.assertEqual("y", data_item.dimensional_calibrations[1].units)

    def test_undo_title_of_dimensional_calibration_change_in_inspector_names_dimensional_calibrations(self) -> None:
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(
                data=numpy.zeros((32, 32)),
                dimensional_calibrations=[Calibration.Calibration(units="x"), Calibration.Calibration(units="x")],
                intensity_calibration=Calibration.Calibration(units="u"))
            )
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            calibration_section = Inspector.CalibrationsInspectorSection(document_controller, display_item.display_data_channel, display_item)
            with contextlib.closing(calibration_section):
                calibration_section._dimensional_calibrations_model.items[1].units = "y"
                self.assertEqual("Undo Change Dimensional Calibrations", document_controller.get_undo_menu_item_state().title)

    def test_session_inspector_model_closes_properly(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((32,)))
            document_model.append_data_item(data_item)
            session_inspector_model = Inspector.SessionInspectorModel(document_controller, data_item)
            self.assertFalse(hasattr(session_inspector_model, "close"))
            # session_inspector_model.close()  # failed it old style code.
            session_inspector_model = None
            # nothing should be printed when this is run, since the model has been closed and no python
            # reference to it remains. in the failing code, the close does nothing other than mark the event
            # as not accepting events anymore. the change to data below would trigger a log message if this
            # isn't working properly.
            data_item.set_intensity_calibration(Calibration.Calibration(units="miles"))

    def test_undo_graphic_label(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.random.randn(8))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            interval_graphic = Graphics.IntervalGraphic()
            display_item.add_graphic(interval_graphic)
            display_item.graphic_selection.set(0)
            self.assertEqual(1, len(display_item.graphics))
            command = DisplayPanel.ChangeGraphicsCommand(document_model, display_item, [interval_graphic])
            display_item.graphics[0].label = "abc"
            document_controller.push_undo_command(command)
            # check the undo status. use full object specifiers since objects may be replaced.
            self.assertEqual(1, len(display_item.graphics))
            self.assertEqual("abc", display_item.graphics[0].label)
            command.undo()
            self.assertFalse(display_item.graphics[0].label)
            command.redo()
            self.assertEqual("abc", display_item.graphics[0].label)

    def test_dimensional_calibration_style_model_index_updates(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.random.randn(8))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            calibration_style_model = Inspector.CalibrationStyleModel(document_controller, display_item, Inspector.DimensionalCalibrationStyleModelAdapter())
            self.assertEqual(0, calibration_style_model.index)
            calibration_style_model.index = 1
            self.assertEqual(1, calibration_style_model.index)

    def test_intensity_calibration_style_model_index_and_items(self):
        # tests that the list of calibration style model items is stable when the index changes (intensity)
        class CalibrationProvider:
            def get_calibration_descriptions(self, data_metadata: DataAndMetadata.DataMetadata, **kwargs: typing.Any) -> typing.Sequence[DisplayItem.CalibrationDescription]:
                calibration_descriptions = list()
                calibration_descriptions.append(DisplayItem.CalibrationDescription("intensity-y", "calculated", "data", Calibration.Calibration(scale=2.0, units="y"), None))
                calibration_descriptions.append(DisplayItem.CalibrationDescription("intensity-z", "calculated", "data", Calibration.Calibration(scale=2.0, units="z"), None))
                return calibration_descriptions

        calibration_provider = CalibrationProvider()
        Registry.register_component(calibration_provider, {"calibration-provider"})
        try:
            with TestContext.create_memory_context() as test_context:
                document_controller = test_context.create_document_controller()
                document_model = document_controller.document_model
                data_item = DataItem.DataItem(numpy.random.randn(8))
                data_item.intensity_calibration = Calibration.Calibration(scale=3.0, units="x")
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                calibration_style_model = Inspector.CalibrationStyleModel(document_controller, display_item, Inspector.IntensityCalibrationStyleModelAdapter())
                calibration_style_items = calibration_style_model.items
                self.assertEqual(0, calibration_style_model.index)
                calibration_style_model.index = 2
                self.assertEqual(2, calibration_style_model.index)
                self.assertEqual(calibration_style_items, calibration_style_model.items)
                calibration_style_model.index = 1
                self.assertEqual(1, calibration_style_model.index)
                self.assertEqual(calibration_style_items, calibration_style_model.items)
                calibration_style_model.index = 0
                self.assertEqual(0, calibration_style_model.index)
                self.assertEqual(calibration_style_items, calibration_style_model.items)
        finally:
            Registry.unregister_component(calibration_provider, {"calibration-provider"})


    def test_window_offers_not_mapped_by_default_and_mapped(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.zeros((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            document_model.get_hann_window_new(display_item, data_item)
            computation = document_model.computations[-1]
            variable = computation._get_variable("src")
            handler = ComputationInspector.DataSourceVariableHandler(document_controller, computation, variable, ComputationInspector.VariableValueModel(document_controller, computation, variable))
            try:
                self.assertTrue(handler.is_input_operation_visible)
                self.assertEqual(["Not mapped", "Mapped"], list(handler.input_operation_items))
                self.assertEqual(0, handler.input_operation_index)
                handler.input_operation_index = 1
                self.assertEqual(Symbolic.ComputationInputOperation.create_axis_set_operation("datum"), variable.input_operation)
            finally:
                handler.close()

    def test_undo_of_mapped_window_makes_it_not_mapped_again(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.zeros((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            window_data_item = document_model.get_hann_window_new(display_item, data_item)
            computation = document_model.computations[-1]
            variable = computation._get_variable("src")
            handler = ComputationInspector.DataSourceVariableHandler(document_controller, computation, variable, ComputationInspector.VariableValueModel(document_controller, computation, variable))
            try:
                handler.input_operation_index = 1
                document_model.recompute_all()
                self.assertEqual((4, 6, 16), window_data_item.data.shape)
                document_controller.handle_undo()
                document_model.recompute_all()
                self.assertEqual(0, handler.input_operation_index)
                self.assertEqual((4, 6), window_data_item.data.shape)
                document_controller.handle_redo()
                document_model.recompute_all()
                self.assertEqual(1, handler.input_operation_index)
                self.assertEqual((4, 6, 16), window_data_item.data.shape)
            finally:
                handler.close()

    def test_mapped_sum_offers_no_input_operation_choice(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.zeros((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            document_model.get_mapped_sum_new(display_item, data_item)
            computation = document_model.computations[-1]
            variable = computation._get_variable("src")
            handler = ComputationInspector.DataSourceVariableHandler(document_controller, computation, variable, ComputationInspector.VariableValueModel(document_controller, computation, variable))
            try:
                self.assertFalse(handler.is_input_operation_visible)
            finally:
                handler.close()

    def test_window_variant_choice_is_shown_only_with_the_computation_executors_feature(self):
        feature = Feature.FeatureManager().get_feature(Symbolic.computation_executors_feature_id)
        try:
            with TestContext.create_memory_context() as test_context:
                document_controller = test_context.create_document_controller()
                document_model = document_controller.document_model
                data_item = DataItem.DataItem(numpy.zeros((8, 10)))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_hann_window_new(display_item, data_item)
                model = ComputationInspector.ComputationInspectorModel(document_model.computations[-1], document_controller.event_loop)
                try:
                    self.assertFalse(model.is_variant_choice_visible)
                    feature.enabled = True
                    self.assertTrue(model.is_variant_choice_visible)
                finally:
                    model.close()
        finally:
            feature.enabled = False

    def test_input_operation_choice_is_shown_only_with_the_computation_executors_feature_and_not_for_scripts(self):
        # each spectrum of a spectrum image meets the 1d requirement; its 2d collection meets the 2d to 4d one of the sum.
        spectrum_requirement = Symbolic.create_computation_processor_requirement({"type": "dimensionality", "min": 1, "max": 1})
        p = Symbolic.ComputationProcessor(
            expression="target = src",
            title="Test identity",
            inputs=[Symbolic.ComputationProcessorDataInput("src", "Source", "xdata", [spectrum_requirement], list(), False)],
            attributes=dict(),
            out_regions=list(),
            outputs=[Symbolic.ComputationProcessorOutput("target", None, "xdata")]
        )
        Symbolic.ComputationProcessor.register("_test_identity", p)
        feature = Feature.FeatureManager().get_feature(Symbolic.computation_executors_feature_id)
        try:
            with TestContext.create_memory_context() as test_context:
                document_controller = test_context.create_document_controller()
                document_model = document_controller.document_model
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.zeros((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1)))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_processing_new("_test_identity", display_item, data_item)
                document_model.get_projection_new(display_item, data_item)
                handlers = list()
                for computation in document_model.computations:
                    variable = computation._get_variable("src")
                    handlers.append(ComputationInspector.DataSourceVariableHandler(document_controller, computation, variable, ComputationInspector.VariableValueModel(document_controller, computation, variable)))
                try:
                    executor_handler, script_handler = handlers
                    self.assertFalse(executor_handler.is_input_operation_visible)
                    self.assertFalse(script_handler.is_input_operation_visible)
                    feature.enabled = True
                    self.assertTrue(executor_handler.is_input_operation_visible)
                    self.assertFalse(script_handler.is_input_operation_visible)
                finally:
                    for handler in handlers:
                        handler.close()
        finally:
            feature.enabled = False
            Symbolic.ComputationProcessor.unregister("_test_identity")

    def test_variant_switch_removes_and_adds_variant_specific_parameters(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((16,)))
            document_model.append_data_item(data_item)
            computation = document_model.create_computation()
            computation.processing_id = "gaussian-window"
            computation.create_variable("sigma", value_type="real", value=0.7, value_default=0.3, value_min=0.0, value_max=1.0, label="Relative Sigma")
            document_model.set_data_item_computation(data_item, computation)

            ComputationInspector._switch_computation_variant(computation, "hamming-window")
            self.assertEqual("hamming-window", computation.processing_id)
            self.assertIsNone(computation._get_variable("sigma"))

    def test_variant_switch_restores_cached_value_when_switching_back(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((16,)))
            document_model.append_data_item(data_item)
            computation = document_model.create_computation()
            computation.processing_id = "gaussian-window"
            computation.create_variable("sigma", value_type="real", value=0.7, value_default=0.3, value_min=0.0, value_max=1.0, label="Relative Sigma")
            document_model.set_data_item_computation(data_item, computation)

            ComputationInspector._switch_computation_variant(computation, "hamming-window")
            ComputationInspector._switch_computation_variant(computation, "gaussian-window")

            self.assertEqual("gaussian-window", computation.processing_id)
            sigma_variable = computation._get_variable("sigma")
            self.assertIsNotNone(sigma_variable)
            self.assertEqual(0.7, sigma_variable.value)  # restored, not reset to the 0.3 default

    def test_variant_switch_uses_default_value_on_first_selection(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((16,)))
            document_model.append_data_item(data_item)
            computation = document_model.create_computation()
            computation.processing_id = "hamming-window"
            document_model.set_data_item_computation(data_item, computation)

            ComputationInspector._switch_computation_variant(computation, "gaussian-window")

            sigma_variable = computation._get_variable("sigma")
            self.assertIsNotNone(sigma_variable)
            self.assertEqual(0.3, sigma_variable.value)  # never selected on this computation before; uses default

    def test_change_computation_variant_command_undo_restores_previous_variant_and_value(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((16,)))
            document_model.append_data_item(data_item)
            computation = document_model.create_computation()
            computation.processing_id = "gaussian-window"
            computation.create_variable("sigma", value_type="real", value=0.7, value_default=0.3, value_min=0.0, value_max=1.0, label="Relative Sigma")
            document_model.set_data_item_computation(data_item, computation)

            command = ComputationInspector.ChangeComputationVariantCommand(document_controller, computation, "hamming-window")
            command.perform()
            document_controller.push_undo_command(command)

            self.assertEqual("hamming-window", computation.processing_id)
            self.assertIsNone(computation._get_variable("sigma"))

            document_controller.handle_undo()

            self.assertEqual("gaussian-window", computation.processing_id)
            sigma_variable = computation._get_variable("sigma")
            self.assertIsNotNone(sigma_variable)
            self.assertEqual(0.7, sigma_variable.value)

    def test_undo_of_computation_variant_change_restores_variant_after_computation_runs(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.random.randn(16, 16))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            result_data_item = document_model.get_processing_new("gaussian-window", display_item, data_item)
            document_model.recompute_all()
            computation = document_model.get_data_item_computation(result_data_item)
            # change the variant as the computation inspector's variant chooser does
            command = ComputationInspector.ChangeComputationVariantCommand(document_controller, computation, "hamming-window")
            command.perform()
            document_controller.push_undo_command(command)
            document_model.recompute_all()
            document_controller.periodic()
            self.assertTrue(document_controller.get_undo_menu_item_state().enabled)
            document_controller.handle_undo()
            self.assertEqual("gaussian-window", computation.processing_id)


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.DEBUG)
    unittest.main()


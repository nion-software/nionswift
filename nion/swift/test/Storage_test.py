# standard libraries
import asyncio
import contextlib
import copy
import datetime
import gc
import json
import logging
import os
import pathlib
import shutil
import stat
import sys
import threading
import time
import typing
import unittest
import uuid

# third party libraries
import h5py
import numpy
import numpy.typing

# local libraries
from nion.data import Calibration
from nion.data import DataAndMetadata
from nion.swift import Application
from nion.swift import ComputationPanel
from nion.swift import DisplayPanel
from nion.swift import DocumentController
from nion.swift import Facade
from nion.swift import Thumbnails
from nion.swift.model import Cache
from nion.swift.model import Connection
from nion.swift.model import DataGroup
from nion.swift.model import DataHandle
from nion.swift.model import DataItem
from nion.swift.model import DocumentModel
from nion.swift.model import DynamicString
from nion.swift.model import FileStorageSystem
from nion.swift.model import Graphics
from nion.swift.model import HDF5Handler
from nion.swift.model import ImportExportManager
from nion.swift.model import NDataHandler
from nion.swift.model import Persistence
from nion.swift.model import Profile
from nion.swift.model import Project
from nion.swift.model import StorageHandler
from nion.swift.model import Symbolic
from nion.swift.test import TestContext
from nion.ui import DrawingContext
from nion.ui import TestUI
from nion.ui import Window
from nion.utils import DateTime
from nion.utils import Geometry
from nion.utils import Registry


Facade.initialize()


def memory_usage_resource():
    import resource
    import sys
    rusage_denom = 1024.
    if sys.platform == 'darwin':
        # ... it seems that in OSX the output is different units ...
        rusage_denom = rusage_denom * rusage_denom
    mem = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / rusage_denom
    return mem


def create_temp_profile_context(no_remove: bool = False, *, large_format_size: int = FileStorageSystem.DEFAULT_LARGE_FORMAT_SIZE,
                                idle_file_delay: float = FileStorageSystem.DEFAULT_IDLE_FILE_DELAY, clock: typing.Callable[[], float] | None = None) -> TestContext.FileProfileContext:
    return TestContext.FileProfileContext(pathlib.Path.cwd(), no_remove=no_remove, large_format_size=large_format_size, idle_file_delay=idle_file_delay, clock=clock)


def create_memory_profile_context() -> TestContext.MemoryProfileContext:
    return TestContext.MemoryProfileContext()


class TestStorageClass(unittest.TestCase):

    def setUp(self):
        TestContext.begin_leaks()
        self._test_setup = TestContext.TestSetup()
        # self.__memory_start = memory_usage_resource()

    def tearDown(self):
        # gc.collect()
        # memory_usage = memory_usage_resource() - self.__memory_start
        # if memory_usage > 0.5:
        #     logging.debug("{} {}".format(self.id(), memory_usage))
        self._test_setup = typing.cast(typing.Any, None)
        TestContext.end_leaks(self)

    """
    document
        data_group
            data_item (line_graphic, rect_graphic, ellipse_graphic, gaussian, resample, invert)
            data_item2 (fft, ifft)
                data_item2a
                data_item2b
            data_item3
    """
    def save_document(self, document_controller):
        data = numpy.zeros((16, 16), numpy.uint32)
        data[:] = 50
        data[8, 8] = 2020
        data_item = DataItem.DataItem(data)
        metadata = data_item.metadata
        metadata.setdefault("test", dict())["one"] = 1
        data_item.metadata = metadata
        document_controller.document_model.append_data_item(data_item)
        display_item = document_controller.document_model.get_display_item_for_data_item(data_item)
        display_item.add_graphic(Graphics.PointGraphic())
        display_item.add_graphic(Graphics.LineGraphic())
        display_item.add_graphic(Graphics.RectangleGraphic())
        display_item.add_graphic(Graphics.EllipseGraphic())
        display_item.display_data_channels[0].display_limits = (500, 1000)
        display_item.data_item.set_intensity_calibration(Calibration.Calibration(1.0, 2.0, "three"))
        data_group = DataGroup.DataGroup()
        data_group.append_display_item(document_controller.document_model.get_display_item_for_data_item(data_item))
        document_controller.document_model.append_data_group(data_group)
        data_item2 = DataItem.DataItem(numpy.zeros((12, 12), dtype=numpy.int64))
        document_controller.document_model.append_data_item(data_item2)
        display_item2 = document_controller.document_model.get_display_item_for_data_item(data_item2)
        data_group.append_display_item(document_controller.document_model.get_display_item_for_data_item(data_item2))
        data_item3 = DataItem.DataItem(numpy.zeros((16, 16), numpy.uint32))
        document_controller.document_model.append_data_item(data_item3)
        data_group.append_display_item(document_controller.document_model.get_display_item_for_data_item(data_item3))
        data_item2a = DataItem.DataItem()
        data_item2b = DataItem.DataItem()
        document_controller.document_model.append_data_item(data_item2a)
        document_controller.document_model.append_data_item(data_item2b)
        data_group.append_display_item(document_controller.document_model.get_display_item_for_data_item(data_item2a))
        data_group.append_display_item(document_controller.document_model.get_display_item_for_data_item(data_item2b))
        display_panel = document_controller.workspace_controller.display_panels[0]
        document_controller.selected_display_panel = display_panel
        display_panel.set_display_panel_display_item(display_item)
        self.assertEqual(document_controller.selected_data_item, data_item)
        document_controller.add_line_graphic()
        document_controller.add_rectangle_graphic()
        document_controller.add_ellipse_graphic()
        document_controller.add_point_graphic()
        display_panel.set_display_panel_display_item(display_item)
        self.assertEqual(document_controller.selected_data_item, data_item)
        document_controller.perform_action("processing.gaussian_filter")
        display_panel.set_display_panel_display_item(display_item)
        document_controller.perform_action("processing.resample")
        display_panel.set_display_panel_display_item(display_item)
        document_controller.processing_invert()
        display_panel.set_display_panel_display_item(display_item)
        document_controller.perform_action("processing.crop")
        display_panel.set_display_panel_display_item(display_item2)
        self.assertEqual(document_controller.selected_data_item, data_item2)
        document_controller.perform_action("processing.fft")
        document_controller.perform_action("processing.inverse_fft")

    def test_write_read_empty_data_item(self):
        # basic test (redundant, but useful for debugging)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8)))
                document_model.append_data_item(data_item)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))

    def test_set_data_item_data(self):
        # basic test (redundant, but useful for debugging)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(data_item)
                self.assertTrue(numpy.array_equal(data_item.data, numpy.zeros((2, 2))))
                data_item.set_data(numpy.ones((2, 2)))
                self.assertTrue(numpy.array_equal(data_item.data, numpy.ones((2, 2))))

    def test_writing_project_does_not_modify_live_project_properties(self) -> None:
        # writing the project transforms the properties for backward compatibility. the transform must not modify the
        # live properties. adding items writes the project, so the live properties are checked after those writes.
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model()
            data_item = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            line_profile_data_item = document_model.get_line_profile_new(display_item, display_item.data_item)
            computation = document_model.get_data_item_computation(line_profile_data_item)
            project_storage_system = document_model._project.project_storage_system
            display_layer_properties = project_storage_system.get_item_properties(display_item)["display_layers"][0]
            self.assertEqual(str(display_item.display_data_channels[0].uuid), display_layer_properties.get("display_data_channel"))
            self.assertEqual("display_layer", display_layer_properties.get("type"))
            self.assertNotIn("data_index", display_layer_properties)
            source_specifier_properties = project_storage_system.get_item_properties(computation)["variables"][0]["specifier"]
            self.assertEqual(str(display_item.display_data_channels[0].uuid), source_specifier_properties.get("reference_uuid"))

    def test_appending_data_item_writes_its_properties_once(self) -> None:
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model()
            data_item = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item)
            project_storage_system = typing.cast(FileStorageSystem.MemoryProjectStorageSystem, document_model._project.project_storage_system)
            storage_handler = typing.cast(FileStorageSystem.MemoryStorageHandler, project_storage_system._data_properties_map[data_item.uuid].storage_handler)
            self.assertEqual(1, storage_handler._write_properties_count)

    def test_save_document(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller()
            self.save_document(document_controller)

    def test_save_load_document(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                self.save_document(document_controller)
                data_items_count = len(document_controller.document_model.data_items)
                data_items_type = type(document_controller.document_model.data_items)
            # # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                self.assertEqual(data_items_count, len(document_controller.document_model.data_items))
                self.assertEqual(data_items_type, type(document_controller.document_model.data_items))

    def test_storage_cache_validates_data_range_upon_reading(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_range = display_item.display_data_channels[0].display_values.data_range
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item = document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                self.assertEqual(read_display_item.display_data_channels[0].display_values.data_range, data_range)

    def test_thumbnail_is_shown_from_cache_file_after_reload_without_drawing(self):

        class DrawCountingUserInterface(TestUI.UserInterface):
            """A user interface which counts the thumbnails it draws."""

            def __init__(self) -> None:
                super().__init__()
                self.draw_count = 0

            def create_rgba_image(self, drawing_context: DrawingContext.DrawingContext, width: int, height: int) -> DrawingContext.RGBA32Type | None:
                self.draw_count += 1
                return numpy.full((height, width), 7, dtype=numpy.uint32)

        def wait_for_thumbnail(thumbnail_source: Thumbnails.ThumbnailSource) -> None:
            end_time = time.monotonic() + 5.0
            while (thumbnail_source.thumbnail_data is None or thumbnail_source._is_thumbnail_dirty) and time.monotonic() < end_time:
                time.sleep(0.01)

        ui = DrawCountingUserInterface()
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                thumbnail_source = Thumbnails.ThumbnailManager().thumbnail_source_for_display_item(ui, display_item)
                wait_for_thumbnail(thumbnail_source)
                thumbnail_source = None
            Thumbnails.ThumbnailManager().reset()
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_display_item = document_model.display_items[0]
                thumbnail_source = Thumbnails.ThumbnailManager().thumbnail_source_for_display_item(ui, read_display_item)
                wait_for_thumbnail(thumbnail_source)
                self.assertEqual(1, ui.draw_count)
                self.assertEqual(7, int(thumbnail_source.thumbnail_data[0, 0]))
                thumbnail_source = None

    def test_reload_data_item_initializes_display_data_range(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                self.assertIsNotNone(display_item.display_data_channels[0].display_values.data_range)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                self.assertIsNotNone(display_item.display_data_channels[0].display_values.data_range)

    def test_reload_data_item_does_not_load_actual_data(self):
        # reloading data from disk should not have to load the data, otherwise bad performance ensues
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
            # read it back
            data_read_count_ref = [0]
            def data_read(uuid):
                data_read_count_ref[0] += 1
            listener = profile_context._test_data_read_event.listen(data_read)
            with contextlib.closing(listener):
                document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                    self.assertEqual(data_read_count_ref[0], 0)

    def test_removal_waits_for_load_on_another_thread(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((8, 8))))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                load_started = threading.Event()
                # the read pauses the load on its thread, after the load has checked the data item's context, while the
                # main thread removes the data item.
                def data_read(data_item_uuid):
                    load_started.set()
                    time.sleep(0.5)
                listener = profile_context._test_data_read_event.listen(data_read)
                loaded = list()
                thread = threading.Thread(target=lambda: loaded.append(data_item.xdata))
                thread.start()
                load_started.wait(10)
                document_model.remove_data_item(data_item)
                thread.join()
                self.assertEqual(1, len(loaded))
                self.assertEqual((8, 8), loaded[0].data_shape)

    def test_close_waits_for_load_on_another_thread(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((8, 8))))
            document_model = profile_context.create_document_model(auto_close=False)
            load_started = threading.Event()
            # the read pauses the load on its thread, after the load has checked the data item's context, while the main
            # thread closes the document model.
            def data_read(data_item_uuid):
                load_started.set()
                time.sleep(0.5)
            listener = profile_context._test_data_read_event.listen(data_read)
            loaded = list()
            with document_model.ref():
                data_item = document_model.data_items[0]
                thread = threading.Thread(target=lambda: loaded.append(data_item.xdata))
                thread.start()
                load_started.wait(10)
            thread.join()
            self.assertEqual(1, len(loaded))
            self.assertEqual((8, 8), loaded[0].data_shape)

    def test_reload_data_item_initializes_display_slice(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((4, 4, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                display_data_channel = display_item.display_data_channels[0]
                display_data_channel.slice_center = 5
                display_data_channel.slice_width = 3
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                display_data_channel = display_item.display_data_channels[0]
                self.assertEqual(display_data_channel.slice_center, 5)
                self.assertEqual(display_data_channel.slice_width, 3)

    def test_reload_display_limits_which_are_not_numbers(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((4, 4))))
            # an earlier version stored the first two characters of a string, such as "abc", as the limits.
            profile_context.project_properties["display_items"][0]["display_data_channels"][0]["display_limits"] = ["a", "b"]
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                self.assertIsNone(display_item.display_data_channels[0].display_limits)

    def test_reload_data_item_validates_display_slice_and_has_valid_data_and_stats(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.zeros((4, 4, 8), numpy.uint32)
                data[..., 7] = 1
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                display_data_channel = display_item.display_data_channels[0]
                display_data_channel.slice_center = 5
                display_data_channel.slice_width = 1
                self.assertEqual(display_data_channel.display_values.data_range, (0, 0))
            # make the slice_center be out of bounds
            profile_context.project_properties["display_items"][0]["display_data_channels"][0]["slice_center"] = 20
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                display_data_channel = display_item.display_data_channels[0]
                self.assertEqual(display_data_channel.slice_center, 7)
                self.assertEqual(display_data_channel.slice_width, 1)
                self.assertTrue(document_model.data_items[0].has_data)
                self.assertEqual(display_data_channel.display_values.data_range, (1, 1))

    def test_save_load_document_to_files(self):
        with create_temp_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                self.save_document(document_controller)
                data_items_count = len(document_controller.document_model.data_items)
                data_items_type = type(document_controller.document_model.data_items)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.assertEqual(data_items_count, len(document_model.data_items))
                self.assertEqual(data_items_type, type(document_model.data_items))

    def test_db_storage(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.save_document(document_controller)
                document_model_uuid = document_controller.project.uuid
                data_items_count = len(document_controller.document_model.data_items)
                data_items_type = type(document_controller.document_model.data_items)
                data_item0 = document_controller.document_model.data_items[0]
                data_item1 = document_controller.document_model.data_items[1]
                data_item0_specifier = Persistence.PersistentObjectSpecifier(data_item0.uuid)
                data_item1_specifier = Persistence.PersistentObjectSpecifier(data_item1.uuid)
                data_item0_display_item = document_model.get_display_item_for_data_item(data_item0)
                data_item0_calibration_len = len(data_item0_display_item.data_item.dimensional_calibrations)
                data_item1_data_items_len = len(document_controller.document_model.get_dependent_data_items(data_item1))
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                new_data_item0 = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(data_item0_specifier))
                new_data_item0_display_item = document_model.get_display_item_for_data_item(new_data_item0)
                self.assertIsNotNone(new_data_item0)
                self.assertEqual(document_model_uuid, document_controller.project.uuid)
                self.assertEqual(data_items_count, len(document_controller.document_model.data_items))
                self.assertEqual(data_items_type, type(document_controller.document_model.data_items))
                self.assertIsNotNone(new_data_item0_display_item.data_item.data)
                self.assertEqual(data_item0_calibration_len, len(new_data_item0_display_item.data_item.dimensional_calibrations))
                new_data_item1 = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(data_item1_specifier))
                new_data_item1_data_items_len = len(document_controller.document_model.get_dependent_data_items(new_data_item1))
                self.assertEqual(data_item1_data_items_len, new_data_item1_data_items_len)
                # check over the data item
                self.assertEqual(new_data_item0_display_item.display_data_channels[0].display_limits, (500, 1000))
                self.assertEqual(new_data_item0_display_item.data_item.intensity_calibration.offset, 1.0)
                self.assertEqual(new_data_item0_display_item.data_item.intensity_calibration.scale, 2.0)
                self.assertEqual(new_data_item0_display_item.data_item.intensity_calibration.units, "three")
                self.assertEqual(new_data_item0.metadata.get("test")["one"], 1)

    def test_dependencies_are_correct_when_dependent_read_before_source(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                src_data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                src_data_item.category = "temporary"
                document_model.append_data_item(src_data_item)
                src_display_item = document_model.get_display_item_for_data_item(src_data_item)
                dst_data_item = document_model.get_fft_new(src_display_item, src_display_item.data_item)
                document_model.recompute_all()
                dst_data_item.created = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
                src_data_item_specifier = Persistence.PersistentObjectSpecifier(src_data_item.uuid)
                dst_data_item_specifier = Persistence.PersistentObjectSpecifier(dst_data_item.uuid)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                src_data_item = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(src_data_item_specifier))
                dst_data_item = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(dst_data_item_specifier))
                # make sure the items are loading how we expect them to load (dependent first, then source)
                self.assertEqual(document_model.data_items[0], dst_data_item)
                self.assertEqual(document_model.data_items[1], src_data_item)
                # now the check to ensure the dependency is correct
                self.assertEqual(document_model.get_dependent_data_items(src_data_item)[0], dst_data_item)

    def test_dependencies_load_correctly_when_initially_loaded(self):
        # configure list of data items so that after sorted (on creation date) they will still be listed in this order.
        # this makes one dependency (86d982d1) load before the main item (71ab9215) and one (7d3b374e) load after.
        # this tests the get_dependent_data_items after reading data.
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item1 = DataItem.DataItem(item_uuid=uuid.UUID('86d982d1-6d81-46fa-b19e-574e904902de'))
                data_item2 = DataItem.DataItem(item_uuid=uuid.UUID('71ab9215-c6ae-4c36-aaf5-92ce78db02b6'))
                data_item3 = DataItem.DataItem(item_uuid=uuid.UUID('7d3b374e-e48b-460f-91de-7ff4e1a1a63c'))
                document_model.append_data_item(data_item1)
                document_model.append_data_item(data_item2)
                document_model.append_data_item(data_item3)
                computation1 = document_model.create_computation(Symbolic.xdata_expression("xd.ifft(a.xdata)"))
                computation1.create_input_item("a", Symbolic.make_item(data_item2))
                document_model.set_data_item_computation(data_item1, computation1)
                computation2 = document_model.create_computation(Symbolic.xdata_expression("xd.fft(a.xdata)"))
                computation2.create_input_item("a", Symbolic.make_item(data_item2))
                document_model.set_data_item_computation(data_item3, computation2)
            profile_context.data_properties_map["86d982d1-6d81-46fa-b19e-574e904902de"]["created"] = "2015-01-22T17:16:12.421290"
            profile_context.data_properties_map["71ab9215-c6ae-4c36-aaf5-92ce78db02b6"]["created"] = "2015-01-22T17:16:12.219730"
            profile_context.data_properties_map["7d3b374e-e48b-460f-91de-7ff4e1a1a63c"]["created"] = "2015-01-22T17:16:12.308003"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                new_data_item1_specifier = Persistence.PersistentObjectSpecifier(uuid.UUID("71ab9215-c6ae-4c36-aaf5-92ce78db02b6"))
                new_data_item1 = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(new_data_item1_specifier))
                new_data_item1_data_items_len = len(document_model.get_dependent_data_items(new_data_item1))
                self.assertEqual(2, new_data_item1_data_items_len)

    def test_dependencies_load_correctly_for_data_item_with_multiple_displays(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_invert_new(display_item, display_item.data_item)
                document_model.get_display_item_copy_new(display_item)
                self.assertEqual(1, len(document_model.get_dependent_data_items(data_item)))
                self.assertEqual(document_model.data_items[1], document_model.get_dependent_data_items(data_item)[0])
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                self.assertEqual(1, len(document_model.get_dependent_data_items(data_item)))
                self.assertEqual(document_model.data_items[1], document_model.get_dependent_data_items(data_item)[0])

    # test whether we can update master_data and have it written to the db
    def test_db_storage_write_data(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data1 = numpy.zeros((16, 16), numpy.uint32)
                data1[0,0] = 1
                data_item = DataItem.DataItem(data1)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_group = DataGroup.DataGroup()
                data_group.append_display_item(document_model.get_display_item_for_data_item(data_item))
                document_controller.document_model.append_data_group(data_group)
                data2 = numpy.zeros((16, 16), numpy.uint32)
                data2[0,0] = 2
                display_item.data_item.set_data(data2)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = document_controller.document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual(display_item.data_item.data[0 , 0], 2)

    # test whether we can update the db from a thread
    def test_db_storage_write_on_thread(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data1 = numpy.zeros((16, 16), numpy.uint32)
                data1[0,0] = 1
                data_item = DataItem.DataItem(data1)
                document_model.append_data_item(data_item)
                data_group = DataGroup.DataGroup()
                data_group.append_display_item(document_model.get_display_item_for_data_item(data_item))
                document_controller.document_model.append_data_group(data_group)

                def update_data(event_loop, data_item):
                    display_item = document_model.get_display_item_for_data_item(data_item)
                    data2 = numpy.zeros((16, 16), numpy.uint32)
                    data2[0,0] = 2
                    def update_data_soon():
                        display_item.data_item.set_data(data2)
                    event_loop.call_soon_threadsafe(update_data_soon)

                thread = threading.Thread(target=update_data, args=[document_controller.event_loop, data_item])
                thread.start()
                thread.join()
                document_controller.periodic()
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                read_data_item = document_controller.document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                self.assertEqual(read_display_item.data_item.data[0, 0], 2)

    def test_storage_insert_items(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller()
            self.save_document(document_controller)
            # insert and append items
            data_group1 = DataGroup.DataGroup()
            data_group2 = DataGroup.DataGroup()
            data_group3 = DataGroup.DataGroup()
            document_controller.document_model.data_groups[0].append_data_group(data_group1)
            document_controller.document_model.data_groups[0].insert_data_group(0, data_group2)
            document_controller.document_model.data_groups[0].append_data_group(data_group3)
            self.assertEqual(len(profile_context.project_properties["data_groups"][0]["data_groups"]), 3)
            # delete items to generate key error unless primary keys handled carefully. need to delete an item that is at index >= 2 to test for this problem.
            data_group4 = DataGroup.DataGroup()
            data_group5 = DataGroup.DataGroup()
            document_controller.document_model.data_groups[0].insert_data_group(1, data_group4)
            document_controller.document_model.data_groups[0].insert_data_group(1, data_group5)
            document_controller.document_model.data_groups[0].remove_data_group(document_controller.document_model.data_groups[0].data_groups[2])
            # make sure indexes are in sequence still
            self.assertEqual(len(profile_context.project_properties["data_groups"][0]["data_groups"]), 4)

    def test_storage_data_group_contents_are_persistent(self):
        with create_temp_profile_context() as profile_context:
            data = numpy.random.randn(16, 16)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_group = DataGroup.DataGroup()
                document_model.append_data_group(data_group)
                data_item = DataItem.DataItem(numpy.zeros((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                data_group.append_display_item(document_model.get_display_item_for_data_item(data_item))
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item = document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                self.assertEqual(document_model.data_groups[0].display_items[0].uuid, read_display_item.uuid)

    def test_copy_data_group(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            data_group1 = DataGroup.DataGroup()
            document_controller.document_model.append_data_group(data_group1)
            data_group1a = DataGroup.DataGroup()
            data_group1.append_data_group(data_group1a)
            data_group1b = DataGroup.DataGroup()
            data_group1.append_data_group(data_group1b)
            data_group2 = DataGroup.DataGroup()
            document_controller.document_model.append_data_group(data_group2)
            data_group2a = DataGroup.DataGroup()
            data_group2.append_data_group(data_group2a)
            data_group2b = DataGroup.DataGroup()
            data_group2.append_data_group(data_group2b)
            data_group2b1 = DataGroup.DataGroup()
            data_group2b.append_data_group(data_group2b1)
            data_group2_copy = copy.deepcopy(data_group2)
            data_group2_copy.close()

    def test_adding_data_item_to_document_model_twice_raises_exception(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            self.save_document(document_controller)
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            with self.assertRaises(AssertionError):
                document_model.append_data_item(data_item)

    def test_adding_data_item_to_data_group_twice_raises_exception(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            self.save_document(document_controller)
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            document_model.data_groups[0].append_display_item(document_model.get_display_item_for_data_item(data_item))
            with self.assertRaises(AssertionError):
                document_model.data_groups[0].append_display_item(document_model.get_display_item_for_data_item(data_item))

    def test_reading_data_group_with_duplicate_data_items_discards_duplicates(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
                data_group = DataGroup.DataGroup()
                data_group.append_display_item(document_model.display_items[0])
                data_group.append_display_item(document_model.display_items[1])
                document_model.append_data_group(data_group)
            profile_context.project_properties['data_groups'][0]['display_item_references'][1] = profile_context.project_properties['data_groups'][0]['display_item_references'][0]
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(4, len(document_model.display_items))
                self.assertEqual(1, len(document_model.data_groups[0].display_items))

    def test_insert_item_with_transaction(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_group = DataGroup.DataGroup()
                document_model.append_data_group(data_group)
                data_item = DataItem.DataItem()
                data_item.title = 'title'
                with document_model.item_transaction(data_item):
                    data_item.set_data(numpy.zeros((16, 16), numpy.uint32))
                    document_model.append_data_item(data_item)
                    data_group.append_display_item(document_model.get_display_item_for_data_item(data_item))
            # make sure it reloads
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item1 = DataItem.DataItem(numpy.zeros((16, 16), numpy.uint32))
                data_item2 = DataItem.DataItem(numpy.zeros((16, 16), numpy.uint32))
                data_item3 = DataItem.DataItem(numpy.zeros((16, 16), numpy.uint32))
                document_model.append_data_item(data_item1)
                document_model.append_data_item(data_item2)
                document_model.append_data_item(data_item3)
                # interleaved transactions
                transaction1 = document_model.item_transaction(data_item1)
                transaction2 = document_model.item_transaction(data_item2)
                transaction1.close()
                transaction3 = document_model.item_transaction(data_item3)
                transaction3.close()
                transaction2.close()

    def test_data_item_modification_should_not_change_when_reading(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item._set_modified(modified)
            # make sure it reloads
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(document_model.data_items[0].modified, modified)

    def test_data_item_should_store_modifications_within_transactions(self):
        created = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                with document_model.item_transaction(data_item):
                    data_item.created = created
            # make sure it reloads
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(document_model.data_items[0].created, created)

    def test_data_writes_to_and_reloads_from_file(self):
        with create_temp_profile_context() as profile_context:
            data = numpy.random.randn(16, 16)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                data_item.created = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
                data_item.set_data(data)
                document_model.append_data_item(data_item)
                data_file_path = data_item._test_get_file_path()
                self.assertTrue(os.path.exists(data_file_path))
                self.assertTrue(os.path.isfile(data_file_path))
            # make sure the data reloads
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item = document_model.data_items[0]
                self.assertTrue(numpy.array_equal(read_data_item.data, data))
                document_model.remove_data_item(document_model.data_items[0])
            # the file of a removed data item is deleted when the project closes.
            self.assertFalse(os.path.exists(data_file_path))
            document_model = None

    def test_data_rewrites_to_same_file(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                data_item.created = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
                data_item.set_data(numpy.random.randn(16, 16))
                document_model.append_data_item(data_item)
                data_file_path = data_item._test_get_file_path()
            new_data_file_path = pathlib.Path(data_file_path).parents[4] / pathlib.Path(data_file_path).name
            shutil.move(data_file_path, new_data_file_path)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item = document_model.data_items[0]
                read_data_file_path = pathlib.Path(read_data_item._test_get_file_path())
                self.assertEqual(new_data_file_path, read_data_file_path)

    def test_delete_and_undelete_from_memory_storage_system_restores_data_item(self):
        with TestContext.create_memory_context() as test_context:
            document_model = test_context.create_document_model()
            data_item = DataItem.DataItem(numpy.ones((16, 16)))
            document_model.append_data_item(data_item)
            data_item_uuid = data_item.uuid
            document_model.remove_data_item(data_item, safe=True)
            self.assertEqual(0, len(document_model.data_items))
            document_model.restore_data_item(data_item_uuid)
            self.assertEqual(1, len(document_model.data_items))
            self.assertEqual(data_item_uuid, document_model.data_items[0].uuid)

    def test_undo_delete_restores_item_order_after_reload(self) -> None:
        # undoing a delete puts the items back in their original order, and that order is what gets saved.
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                for i in range(4):
                    data_item = DataItem.DataItem(numpy.zeros((8, 8)))
                    data_item.title = str(i)
                    document_model.append_data_item(data_item)
                data_item_uuids = [data_item.uuid for data_item in document_model.data_items]
                display_item_uuids = [display_item.uuid for display_item in document_model.display_items]
                undelete_log = document_model.remove_display_item_with_log(document_model.display_items[1])
                document_model.undelete_all(undelete_log)
                undelete_log.close()
                self.assertEqual(data_item_uuids, [data_item.uuid for data_item in document_model.data_items])
                self.assertEqual(display_item_uuids, [display_item.uuid for display_item in document_model.display_items])
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(data_item_uuids, [data_item.uuid for data_item in document_model.data_items])
                self.assertEqual(display_item_uuids, [display_item.uuid for display_item in document_model.display_items])

    def test_delete_and_undelete_from_memory_storage_system_restores_data_item_after_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16)))
                document_model.append_data_item(data_item)
                data_item_uuid = data_item.uuid
                document_model.remove_data_item(data_item, safe=True)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(0, len(document_model.data_items))
                document_model.restore_data_item(data_item_uuid)
                self.assertEqual(1, len(document_model.data_items))
                self.assertEqual(data_item_uuid, document_model.data_items[0].uuid)

    def test_delete_and_undelete_from_file_storage_system_restores_data_item(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16)))
                document_model.append_data_item(data_item)
                data_item_uuid = data_item.uuid
                document_model.remove_data_item(data_item, safe=True)
                self.assertEqual(0, len(document_model.data_items))
                document_model.restore_data_item(data_item_uuid)
                self.assertEqual(1, len(document_model.data_items))
                self.assertEqual(data_item_uuid, document_model.data_items[0].uuid)

    def test_delete_and_undelete_from_file_storage_system_restores_hdf5_data_item_with_its_data(self) -> None:
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.random.default_rng(57).random((16, 16)).astype(numpy.float32)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                data_item_uuid = data_item.uuid
                document_model.remove_data_item(data_item, safe=True)
                self.assertEqual(0, len(document_model.data_items))
                document_model.restore_data_item(data_item_uuid)
                self.assertEqual(1, len(document_model.data_items))
                self.assertTrue(numpy.array_equal(data, document_model.data_items[0].data))

    def test_open_empties_earlier_trash_folder(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((5, 7))))
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            # an earlier release moves the file of a removed data item into the trash folder of the data folder.
            trash_folder_path = project_path.with_name(project_path.stem + " Data") / "trash"
            trash_folder_path.mkdir()
            trash_file_path = trash_folder_path / "data_REMOVED.ndata"
            trash_file_path.write_bytes(bytes(8))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertFalse(trash_file_path.exists())

    def test_undo_restores_removed_file_in_place(self):
        stored = numpy.random.default_rng(64).random((5, 7))
        # a large format size of 0 stores the data in HDF5, and the default stores it in ndata.
        for large_format_size in (0, FileStorageSystem.DEFAULT_LARGE_FORMAT_SIZE):
            with self.subTest(large_format_size=large_format_size), create_temp_profile_context(large_format_size=large_format_size) as profile_context:
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    data_item = DataItem.DataItem(stored)
                    document_model.append_data_item(data_item)
                    file_path = pathlib.Path(data_item._test_get_file_path())
                    # another session, whose path differs from the file's.
                    data_item.session_id = "20000531-000000"
                    undelete_log = document_model.remove_data_item_with_log(data_item)
                    self.assertTrue(file_path.exists())
                    document_model.undelete_all(undelete_log)
                    undelete_log.close()
                    self.assertEqual(file_path, pathlib.Path(document_model.data_items[0]._test_get_file_path()))
                    project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
                    self.assertNotIn("removed_items", json.loads(project_path.read_text()))
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertTrue(numpy.array_equal(stored, document_model.data_items[0].data))

    def test_reading_open_project_keeps_removed_items(self):
        stored = numpy.random.default_rng(65).random((5, 7))
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(stored)
                document_model.append_data_item(data_item)
                data_item_uuid = str(data_item.uuid)
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
                undelete_log = document_model.remove_data_item_with_log(data_item)
                # the user chooses the open project in the Open Project dialog, which reads it through a storage of its own.
                profile_context.create_profile().open_project(project_path)
                self.assertEqual([data_item_uuid], [item["uuid"] for item in json.loads(project_path.read_text())["removed_items"]["items"]])
                document_model.undelete_all(undelete_log)
                undelete_log.close()
                self.assertTrue(numpy.array_equal(stored, document_model.data_items[0].data))

    def test_close_keeps_removed_items_of_newer_release(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((5, 7))))
                kept_data_item = DataItem.DataItem(numpy.zeros((5, 7)))
                document_model.append_data_item(kept_data_item)
                kept_data_item_uuid = str(kept_data_item.uuid)
                kept_file_path = pathlib.Path(kept_data_item._test_get_file_path())
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            with contextlib.closing(NDataHandler.NDataHandler(kept_file_path)) as ndata_handler:
                kept_modified = ndata_handler.read_properties()["modified"]
            # a later release lists a removed data item which it keeps past the close, and writes a field which this
            # release doesn't know.
            properties = json.loads(project_path.read_text())
            later_items = [{"type": "data_item", "uuid": kept_data_item_uuid, "modified": kept_modified, "until": "emptied"}]
            properties["removed_items"] = {"emptied": "2026-12-14", "items": later_items}
            project_path.write_text(json.dumps(properties))
            # a removal and the close write the removed items again.
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))
                document_model.remove_data_item(document_model.data_items[0])
            self.assertEqual({"emptied": "2026-12-14", "items": later_items}, json.loads(project_path.read_text())["removed_items"])
            self.assertTrue(kept_file_path.exists())

    def test_close_keeps_removed_items_when_data_folder_is_missing(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
                document_model.remove_data_item(data_item)
                # the data folder goes missing while the project is open, as when its drive is unplugged.
                data_folder_path = project_path.with_name(project_path.stem + " Data")
                data_folder_path.rename(data_folder_path.with_name("moved"))
            data_folder_path.with_name("moved").rename(data_folder_path)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(0, len(document_model.data_items))
            self.assertFalse(file_path.exists())

    def test_close_keeps_removed_items_of_unreadable_project(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                data_item_uuid = str(data_item.uuid)
                file_path = pathlib.Path(data_item._test_get_file_path())
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            with contextlib.closing(NDataHandler.NDataHandler(file_path)) as ndata_handler:
                modified = ndata_handler.read_properties()["modified"]
            # a release which writes a newer project version lists the data item as removed.
            properties = json.loads(project_path.read_text())
            properties["version"] = FileStorageSystem.PROJECT_VERSION + 1
            properties["removed_items"] = {"items": [{"type": "data_item", "uuid": data_item_uuid, "modified": modified, "until": "close"}]}
            project_path.write_text(json.dumps(properties))
            # the profile refuses to open the project, so read it directly.
            storage_system = FileStorageSystem.make_index_project_storage_system(project_path)
            storage_system.load_properties()
            storage_system.normalize_project_data_path()
            with contextlib.closing(Project.Project(storage_system)) as project:
                project.prepare_read_project()
                project.read_project()
            self.assertTrue(file_path.exists())
            self.assertEqual(data_item_uuid, json.loads(project_path.read_text())["removed_items"]["items"][0]["uuid"])

    def test_load_skips_duplicates_of_removed_item(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                data_item_uuid = str(data_item.uuid)
                file_path = pathlib.Path(data_item._test_get_file_path())
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            with contextlib.closing(NDataHandler.NDataHandler(file_path)) as ndata_handler:
                properties = ndata_handler.read_properties()
            # the removed data item has an older copy, which the load moves aside, and a file of a later data item
            # version.
            stale_file_path = file_path.with_name("data_STALE.ndata")
            later_file_path = file_path.with_name("data_LATER.ndata")
            for other_file_path, other_properties in ((stale_file_path, properties | {"modified": "2000-01-01T00:00:00"}), (later_file_path, properties | {"version": DataItem.DataItem.writer_version + 1})):
                shutil.copyfile(file_path, other_file_path)
                with contextlib.closing(NDataHandler.NDataHandler(other_file_path)) as ndata_handler:
                    ndata_handler.write_properties(other_properties, datetime.datetime.now())
            project_properties = json.loads(project_path.read_text())
            project_properties["removed_items"] = {"items": [{"type": "data_item", "uuid": data_item_uuid, "modified": properties["modified"], "until": "close"}]}
            project_path.write_text(json.dumps(project_properties))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(0, len(document_model.data_items))
            self.assertEqual([False, False, True], [file_path.exists(), stale_file_path.exists(), later_file_path.exists()])

    def test_close_keeps_imported_copy_of_removed_data_item(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                data_item_uuid = data_item.uuid
                export_path = profile_context.workspace_dir / "exported.ndata"
                handler = ImportExportManager.NDataImportExportHandler("ndata1-io-handler", "ndata", ["ndata"])
                handler.write_display_item(document_model.get_display_item_for_data_item(data_item), export_path, "ndata")
                document_model.remove_data_item(data_item)
                # a script imports the export, which keeps the data item's uuid.
                document_model.append_data_item(handler.read_data_items("ndata", export_path)[0])
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual([data_item_uuid], [data_item.uuid for data_item in document_model.data_items])

    def test_import_of_removed_data_item_deletes_old_file(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                # the data item is from an earlier session, so its import in this session has another path.
                document_model.session_id = "20000531-000000"
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
                export_path = profile_context.workspace_dir / "exported.ndata"
                handler = ImportExportManager.NDataImportExportHandler("ndata1-io-handler", "ndata", ["ndata"])
                handler.write_display_item(document_model.get_display_item_for_data_item(data_item), export_path, "ndata")
                document_model.start_new_session()
                document_model.remove_data_item(data_item)
                # a script imports the export, which keeps the data item's uuid.
                document_model.append_data_item(handler.read_data_items("ndata", export_path)[0])
                self.assertFalse(file_path.exists())

    def test_close_drops_item_without_associated_file(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((5, 7))))
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            # the project lists a removed data item whose file no longer exists, as after a crash between the deletes
            # and the write of the index file.
            properties = json.loads(project_path.read_text())
            properties["removed_items"] = {"items": [{"type": "data_item", "uuid": str(uuid.uuid4()), "until": "close"}]}
            project_path.write_text(json.dumps(properties))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                pass
            self.assertNotIn("removed_items", json.loads(project_path.read_text()))

    def test_close_keeps_removed_items_when_data_folder_was_missing_at_open(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            # the project lists a removed data item whose data folder is missing when the project opens, as on a drive
            # which isn't mounted, and a new data item makes the data folder again.
            listed_uuid = str(uuid.uuid4())
            properties = json.loads(project_path.read_text())
            properties["removed_items"] = {"items": [{"type": "data_item", "uuid": listed_uuid, "until": "close"}]}
            project_path.write_text(json.dumps(properties))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((5, 7))))
            self.assertEqual([listed_uuid], [item["uuid"] for item in json.loads(project_path.read_text())["removed_items"]["items"]])

    def test_close_keeps_removed_items_when_a_data_file_cannot_be_read(self):
        for extension in (".h5", ".ndata"):
            with self.subTest(extension=extension), create_temp_profile_context() as profile_context:
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    document_model.append_data_item(DataItem.DataItem(numpy.ones((5, 7))))
                    project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
                # the project lists a removed data item whose file the load can't read, as one which another program
                # holds.
                (project_path.with_name(project_path.stem + " Data") / f"data_UNREADABLE{extension}").write_bytes(bytes(8))
                listed_uuid = str(uuid.uuid4())
                properties = json.loads(project_path.read_text())
                properties["removed_items"] = {"items": [{"type": "data_item", "uuid": listed_uuid, "until": "close"}]}
                project_path.write_text(json.dumps(properties))
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    pass
                self.assertEqual([listed_uuid], [item["uuid"] for item in json.loads(project_path.read_text())["removed_items"]["items"]])

    def test_close_keeps_removed_item_of_newer_data_item_version(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                data_item_uuid = str(data_item.uuid)
                file_path = pathlib.Path(data_item._test_get_file_path())
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            # a later release lists a removed data item whose only file is of its later data item version, as after a
            # refused delete in that release.
            with contextlib.closing(NDataHandler.NDataHandler(file_path)) as ndata_handler:
                properties = ndata_handler.read_properties()
                ndata_handler.write_properties(properties | {"version": DataItem.DataItem.writer_version + 1}, datetime.datetime.now())
            project_properties = json.loads(project_path.read_text())
            project_properties["removed_items"] = {"items": [{"type": "data_item", "uuid": data_item_uuid, "modified": properties["modified"], "until": "close"}]}
            project_path.write_text(json.dumps(project_properties))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                pass
            self.assertEqual([data_item_uuid], [item["uuid"] for item in json.loads(project_path.read_text())["removed_items"]["items"]])

    def test_load_reads_file_changed_after_removal(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                data_item_uuid = str(data_item.uuid)
                file_path = pathlib.Path(data_item._test_get_file_path())
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            # an earlier release, which doesn't read the removed items, changed the data item after its removal. the
            # data item also has a file of a later data item version, so that the close keeps its item.
            later_file_path = file_path.with_name("data_LATER.ndata")
            shutil.copyfile(file_path, later_file_path)
            with contextlib.closing(NDataHandler.NDataHandler(later_file_path)) as ndata_handler:
                ndata_handler.write_properties(ndata_handler.read_properties() | {"version": DataItem.DataItem.writer_version + 1}, datetime.datetime.now())
            properties = json.loads(project_path.read_text())
            properties["removed_items"] = {"items": [{"type": "data_item", "uuid": data_item_uuid, "modified": "2000-01-01T00:00:00", "until": "close"}]}
            project_path.write_text(json.dumps(properties))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual([data_item_uuid], [str(data_item.uuid) for data_item in document_model.data_items])
            self.assertTrue(file_path.exists())
            self.assertNotIn("removed_items", json.loads(project_path.read_text()))

    def test_open_finishes_when_index_cannot_be_written(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                data_item_uuid = data_item.uuid
                project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
            # an earlier release changed the data item after its removal, and the index file can't be written when
            # the project opens. Windows refuses to replace a file which is open, and macOS and Linux refuse to make the new
            # index file in a read-only folder.
            properties = json.loads(project_path.read_text())
            properties["removed_items"] = {"items": [{"type": "data_item", "uuid": str(data_item_uuid), "modified": "2000-01-01T00:00:00", "until": "close"}]}
            project_path.write_text(json.dumps(properties))
            with contextlib.ExitStack() as exit_stack:
                if sys.platform == "win32":
                    exit_stack.enter_context(open(project_path, "rb"))
                else:
                    project_path.parent.chmod(0o555)
                    exit_stack.callback(project_path.parent.chmod, 0o755)
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual([data_item_uuid], [data_item.uuid for data_item in document_model.data_items])

    def test_removal_after_undo_stays_removed(self):
        with create_temp_profile_context() as profile_context:
            # the delete is refused when the project closes. Windows refuses to delete a file which is open, and macOS and
            # Linux refuse to delete a file in a read-only folder, but not an open one.
            with contextlib.ExitStack() as exit_stack:
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    document_model.append_data_item(DataItem.DataItem(numpy.ones((5, 7))))
                    undelete_log = document_model.remove_data_item_with_log(document_model.data_items[0])
                    document_model.undelete_all(undelete_log)
                    undelete_log.close()
                    file_path = pathlib.Path(document_model.data_items[0]._test_get_file_path())
                    if sys.platform == "win32":
                        exit_stack.enter_context(open(file_path, "rb"))
                    else:
                        file_path.parent.chmod(0o555)
                        exit_stack.callback(file_path.parent.chmod, 0o755)
                    document_model.remove_data_item(document_model.data_items[0])
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(0, len(document_model.data_items))

    def test_refused_delete_of_removed_file_is_retried_at_next_close(self):
        with create_temp_profile_context() as profile_context:
            # the delete is refused when the project closes. Windows refuses to delete a file which is open, and macOS and
            # Linux refuse to delete a file in a read-only folder, but not an open one.
            with contextlib.ExitStack() as exit_stack:
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    data_item = DataItem.DataItem(numpy.ones((5, 7)))
                    document_model.append_data_item(data_item)
                    file_path = pathlib.Path(data_item._test_get_file_path())
                    if sys.platform == "win32":
                        exit_stack.enter_context(open(file_path, "rb"))
                    else:
                        file_path.parent.chmod(0o555)
                        exit_stack.callback(file_path.parent.chmod, 0o755)
                    document_model.remove_data_item(data_item)
                self.assertTrue(file_path.exists())
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(0, len(document_model.data_items))
            self.assertFalse(file_path.exists())

    def test_close_finishes_when_index_cannot_be_written(self):
        with create_temp_profile_context() as profile_context:
            # the index file can't be written when the project closes. Windows refuses to replace a file which is open, and
            # macOS and Linux refuse to make the new index file in a read-only folder.
            with contextlib.ExitStack() as exit_stack:
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    data_item = DataItem.DataItem(numpy.ones((5, 7)))
                    document_model.append_data_item(data_item)
                    file_path = pathlib.Path(data_item._test_get_file_path())
                    project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
                    document_model.remove_data_item(data_item)
                    if sys.platform == "win32":
                        exit_stack.enter_context(open(project_path, "rb"))
                    else:
                        project_path.parent.chmod(0o555)
                        exit_stack.callback(project_path.parent.chmod, 0o755)
            self.assertFalse(file_path.exists())

    def test_load_reads_read_only_ndata_file(self) -> None:
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
            with contextlib.ExitStack() as exit_stack:
                # make the file read-only, as a user can, and restore its permissions afterwards, since Windows refuses to
                # delete a read-only file.
                file_mode = stat.S_IMODE(file_path.stat().st_mode)
                file_path.chmod(stat.S_IREAD)
                exit_stack.callback(file_path.chmod, file_mode)
                if os.access(file_path, os.W_OK):
                    self.skipTest("This process can write to a read-only file, as root can.")
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual(1, len(document_model.data_items))
                    self.assertTrue(numpy.array_equal(numpy.ones((5, 7)), document_model.data_items[0].data))

    def test_load_reads_read_only_hdf5_file(self) -> None:
        # a large format size below the data's 280 bytes stores it in an HDF5 file.
        with create_temp_profile_context(large_format_size=256) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
            with contextlib.ExitStack() as exit_stack:
                # make the file read-only, as a user can, and restore its permissions afterwards, since Windows refuses to
                # delete a read-only file.
                file_mode = stat.S_IMODE(file_path.stat().st_mode)
                file_path.chmod(stat.S_IREAD)
                exit_stack.callback(file_path.chmod, file_mode)
                if os.access(file_path, os.W_OK):
                    self.skipTest("This process can write to a read-only file, as root can.")
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual(1, len(document_model.data_items))
                    self.assertTrue(numpy.array_equal(numpy.ones((5, 7)), document_model.data_items[0].data))

    def test_file_format_adjusts_to_data_size(self):
        with create_temp_profile_context(large_format_size=256) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            data4 = numpy.random.randn(4,4)
            data16 = numpy.random.randn(16, 16)
            with document_model.ref():
                xdata = DataAndMetadata.new_data_and_metadata(data4, metadata={"a": 99})
                data_item = DataItem.new_data_item(xdata)
                document_model.append_data_item(data_item)
                ndata_file_path = pathlib.Path(data_item._test_get_file_path())
                self.assertEqual(".ndata", ndata_file_path.suffix)
                self.assertTrue(ndata_file_path.exists())
                data_item.set_data_and_metadata(DataAndMetadata.new_data_and_metadata(data16, metadata={"a": 99}))
                h5_file_path = pathlib.Path(data_item._test_get_file_path())
                self.assertEqual(".h5", h5_file_path.suffix)
                self.assertTrue(h5_file_path.exists())
                self.assertFalse(ndata_file_path.exists())
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(document_model.data_items[0].data, data16))
                self.assertEqual(99, document_model.data_items[0].metadata["a"])

    def test_file_format_adjusts_to_data_size_when_reserved(self):
        with create_temp_profile_context(large_format_size=256) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            data16 = numpy.random.randn(16, 16)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                # check intermediate state
                ndata_file_path = pathlib.Path(data_item._test_get_file_path())
                self.assertEqual(".ndata", ndata_file_path.suffix)
                self.assertTrue(ndata_file_path.exists())
                # reserve and ensure file is h5
                data_item.reserve_data(data_shape=data16.shape, data_dtype=data16.dtype, data_descriptor=DataAndMetadata.DataDescriptor(False, 0, 2))
                data_item.set_data_and_metadata_partial(data_item.xdata.data_metadata,
                                                        DataAndMetadata.new_data_and_metadata(data16),
                                                        (slice(0, 16), slice(0, 16)),
                                                        (slice(0, 16), slice(0, 16)))
                h5_file_path = pathlib.Path(data_item._test_get_file_path())
                self.assertEqual(".h5", h5_file_path.suffix)
                self.assertTrue(os.path.exists(h5_file_path))
                self.assertFalse(ndata_file_path.exists())
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(document_model.data_items[0].data, data16))

    def test_data_above_large_format_size_is_stored_in_hdf5(self):
        small_data = numpy.random.default_rng(42).random((3, 5, 7)).astype(numpy.float32)
        large_data = numpy.zeros((65, 257, 255), numpy.float32)  # above the default large format size
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                small_data_item = DataItem.DataItem(small_data)
                large_data_item = DataItem.DataItem(large_data)
                document_model.append_data_item(small_data_item)
                document_model.append_data_item(large_data_item)
                self.assertEqual(".ndata", pathlib.Path(small_data_item._test_get_file_path()).suffix)
                self.assertEqual(".h5", pathlib.Path(large_data_item._test_get_file_path()).suffix)
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                small_data_item = DataItem.DataItem(small_data)
                document_model.append_data_item(small_data_item)
                self.assertEqual(".h5", pathlib.Path(small_data_item._test_get_file_path()).suffix)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                self.assertTrue(numpy.array_equal(small_data, data_item.data))

    def test_reserve_complex_data_in_hdf5(self):
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item.reserve_data(data_shape=(8, 8), data_dtype=numpy.dtype(numpy.complex64), data_descriptor=DataAndMetadata.DataDescriptor(False, 0, 2))
                self.assertEqual(numpy.dtype(numpy.complex64), data_item.data.dtype)
                self.assertTrue(numpy.array_equal(numpy.zeros((8, 8), numpy.complex64), data_item.data))

    def test_metadata_works_in_reserved_data(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item.reserve_data(data_shape=(8, 8), data_dtype=numpy.dtype(numpy.float32), data_descriptor=DataAndMetadata.DataDescriptor(False, 0, 2))
                data_item.metadata = {"test": 99}
                self.assertTrue(numpy.array_equal(numpy.zeros((8, 8)), data_item.data))
                with data_item.data_ref() as dr:
                    dr.data = numpy.ones((8, 8))
                self.assertTrue(numpy.array_equal(numpy.ones((8, 8)), data_item.data))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                self.assertEqual(data_item.metadata, {"test": 99})

    def test_data_changes_reserves_non_large_format_file(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item.reserve_data(data_shape=(8, 8), data_dtype=numpy.dtype(numpy.float32), data_descriptor=DataAndMetadata.DataDescriptor(False, 0, 2))
                self.assertTrue(numpy.array_equal(numpy.zeros((8, 8)), data_item.data))
                with data_item.data_ref() as dr:
                    dr.data[:] = 1.0
                    dr.data_updated()
                self.assertTrue(numpy.array_equal(numpy.ones((8, 8)), data_item.data))

    def test_data_large_format_does_not_rewrite_partial_updates(self):
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            zeros = DataAndMetadata.new_data_and_metadata(numpy.zeros((6, 8), numpy.uint32))
            ones = DataAndMetadata.new_data_and_metadata(numpy.ones((6, 8), numpy.uint32))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item.set_data_and_metadata_partial(ones.data_metadata,
                                                  ones, (slice(0,6), slice(0, 8)),
                                                  (slice(0,6), slice(0, 8)))
                self.assertTrue(numpy.array_equal(ones.data, data_item.data))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                write_count = data_item._get_persistence_write_count()
                self.assertIsNotNone(write_count)  # only HDF5 storage counts its data writes
                self.assertTrue(numpy.array_equal(ones.data, data_item.data))
                data_item.set_data_and_metadata_partial(zeros.data_metadata,
                                                  zeros, (slice(0,6), slice(0, 8)),
                                                  (slice(0,6), slice(0, 8)))
                self.assertTrue(numpy.array_equal(zeros.data, data_item.data))
                # ensure no explicit writes took place. the data copy will be memory mapped.
                self.assertEqual(write_count, data_item._get_persistence_write_count())
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                self.assertTrue(numpy.array_equal(zeros.data, data_item.data))

    def test_line_plot_display_calculation_with_large_format_after_reload(self):
        # a large format size of 0 stores any data in HDF5.
        stored = numpy.linspace(-2.0, 3.0, 11)
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                document_controller.document_model.append_data_item(DataItem.DataItem(stored))
            # reload, so that the line plot computes from data read from the HDF5 file, which is how the original
            # failure occurred.
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = document_model.data_items[0]
                self.assertEqual(".h5", pathlib.Path(data_item._test_get_file_path()).suffix)
                display_panel = document_controller.workspace_controller.display_panels[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_panel.set_display_panel_display_item(display_item)
                line_plot_canvas_item = display_panel.display_canvas_item
                line_plot_canvas_item.layout_immediate(Geometry.IntSize(w=200, h=50))
                # the display data is computed on a thread here. wait for it, and pass it to the line plot as the
                # display panel does, then let the line plot compute its layers and axes from it.
                line_plot_canvas_item.update_display_info(display_item.display_info)
                line_plot_canvas_item.update_canvas_items()
                line_graph_layers_canvas_item = line_plot_canvas_item.line_graph_layers_canvas_item
                xdata = line_graph_layers_canvas_item._xdata_for_testing
                self.assertIsInstance(xdata.data, numpy.ndarray)
                self.assertTrue(numpy.array_equal(stored, xdata.data))
                axes = line_graph_layers_canvas_item._axes_for_testing
                self.assertEqual((-2.0, 3.0), (axes.uncalibrated_data_min, axes.uncalibrated_data_max))
                self.assertEqual((0, 11), (axes.drawn_left_channel, axes.drawn_right_channel))

    def test_large_format_data_item_hands_out_one_data_handle_after_reload(self):
        # a large format size of 0 stores any data in HDF5.
        stored = numpy.random.default_rng(41).random((6, 5, 7)).astype(numpy.float32)
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                facade_data_item = Facade.DataItem(data_item)
                data_handle = data_item.xdata.data
                self.assertIsInstance(data_handle, DataHandle.DataHandle)
                self.assertIs(data_handle, data_item.xdata.data)
                self.assertIs(data_handle, data_item.data)
                self.assertIs(data_handle, facade_data_item.data)
                self.assertTrue(numpy.array_equal(stored, numpy.asarray(data_item.xdata)))

    def test_large_format_data_item_write_through_data_handle_is_read_after_reload(self):
        # a large format size of 0 stores any data in HDF5.
        stored = numpy.random.default_rng(41).random((6, 5, 7)).astype(numpy.float32)
        expected = numpy.copy(stored)
        expected[1, 2:6] = 3.0
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                data_item.xdata.data[1, 2:6] = 3.0
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                self.assertTrue(numpy.array_equal(expected, data_item.data))

    def test_hdf5_data_item_whose_write_of_data_of_its_shape_fails_keeps_its_previous_properties(self):
        # data which raises when the write reads it, as a write which fails part way does.
        class FailingData:
            def __init__(self, shape: tuple[int, ...], dtype: numpy.dtype) -> None:
                self.shape = shape
                self.dtype = dtype

            def __array__(self, dtype: numpy.typing.DTypeLike = None, copy: bool | None = None) -> numpy.ndarray:
                raise OSError("The write failed.")

        stored = numpy.random.default_rng(58).random((3, 5, 7)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(stored, metadata={"generation": 1})))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                failing_data = typing.cast(numpy.typing.NDArray[typing.Any], FailingData((3, 5, 7), numpy.dtype(numpy.float32)))
                failing_xdata = DataAndMetadata.DataAndMetadata(data=failing_data, data_shape_and_dtype=((3, 5, 7), numpy.dtype(numpy.float32)), metadata={"generation": 2}, data_descriptor=DataAndMetadata.DataDescriptor(False, 1, 2))
                with self.assertRaises(OSError):
                    document_model.data_items[0].set_xdata(failing_xdata)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(stored, document_model.data_items[0].data))
                self.assertEqual({"generation": 1}, document_model.data_items[0].metadata)

    def test_large_format_data_item_set_to_its_own_data_does_not_rewrite_data(self):
        # a large format size of 0 stores any data in HDF5.
        stored = numpy.random.default_rng(41).random((6, 5, 7)).astype(numpy.float32)
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                write_count = data_item._get_persistence_write_count()
                data_item.set_xdata(data_item.xdata)
                self.assertEqual(write_count, data_item._get_persistence_write_count())
                self.assertTrue(numpy.array_equal(stored, data_item.data))

    def test_hdf5_reserve_takes_partial_updates(self):
        stored = numpy.random.default_rng(43).random((3, 5, 7)).astype(numpy.float32)
        # a reserve makes a new file, of the stored shape or of a new shape, and partial updates go into it.
        for shape in ((3, 5, 7), (4, 6, 5)):
            frame = DataAndMetadata.new_data_and_metadata(numpy.full(shape[1:], 2.0, numpy.float32))
            data_metadata = DataAndMetadata.DataMetadata(data_shape_and_dtype=(shape, numpy.dtype(numpy.float32)), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
            expected = numpy.zeros(shape, numpy.float32)
            expected[0:2] = 2.0
            # a large format size of 0 stores any data in HDF5.
            with self.subTest(shape=shape), create_temp_profile_context(large_format_size=0) as profile_context:
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    document_model.append_data_item(DataItem.DataItem(stored))
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    data_item = document_model.data_items[0]
                    # the item's data stays loaded, as it does while the item is displayed.
                    with data_item.data_ref():
                        data_item.reserve_data(data_shape=shape, data_dtype=numpy.dtype(numpy.float32), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
                        for index in range(2):
                            data_item.set_data_and_metadata_partial(data_metadata, frame, (slice(None), slice(None)), (slice(index, index + 1), slice(None), slice(None)))
                        self.assertTrue(numpy.array_equal(expected, data_item.data))
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertTrue(numpy.array_equal(expected, document_model.data_items[0].data))

    def test_delete_of_open_data_file_is_refused(self):
        with create_temp_profile_context() as profile_context:
            file_path = profile_context.workspace_dir / "data.h5"
            file = HDF5Handler.HDF5FileEntry(file_path)
            file.open()
            try:
                with self.assertRaises(PermissionError):
                    StorageHandler.delete_data_file(file_path)
                # another spelling of the open path is refused too.
                with self.assertRaises(PermissionError):
                    StorageHandler.delete_data_file(file_path.parent / ".." / file_path.parent.name / file_path.name)
                self.assertTrue(file_path.exists())
            finally:
                file.close()
            StorageHandler.delete_data_file(file_path)
            self.assertFalse(file_path.exists())

    def test_hdf5_files_close_once_idle(self):
        stored_list = [numpy.random.default_rng(46 + index).random((3, 5 + index, 7)).astype(numpy.float32) for index in range(4)]
        clock_time = [100.0]
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0, idle_file_delay=5.0, clock=lambda: clock_time[0]) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                for stored in stored_list:
                    document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                open_count = HDF5Handler.HDF5FileEntry._open_count
                for data_item, stored in zip(document_model.data_items, stored_list):
                    self.assertTrue(numpy.array_equal(stored, data_item.xdata.data))
                self.assertEqual(open_count + 4, HDF5Handler.HDF5FileEntry._open_count)
                document_model.close_released_files()
                clock_time[0] += 4.9
                document_model.close_released_files()
                self.assertEqual(open_count + 4, HDF5Handler.HDF5FileEntry._open_count)
                clock_time[0] += 0.1
                document_model.close_released_files()
                self.assertEqual(open_count, HDF5Handler.HDF5FileEntry._open_count)
                # the files open again when next read.
                for data_item, stored in zip(document_model.data_items, stored_list):
                    self.assertTrue(numpy.array_equal(stored, data_item.xdata.data))

    def test_idle_file_closes_without_a_window(self):
        stored = numpy.random.default_rng(43).random((3, 5, 7)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5; a delay of 0 closes idle files at the next close.
        with create_temp_profile_context(large_format_size=0, idle_file_delay=0.0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            open_count = HDF5Handler.HDF5FileEntry._open_count
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                self.assertTrue(numpy.array_equal(stored, data_item.xdata.data))
                self.assertEqual(open_count + 1, HDF5Handler.HDF5FileEntry._open_count)
                # run the document model's event loop until the idle file closes. the timeout only keeps a failing test
                # from running on.
                deadline = time.monotonic() + DocumentModel.CLOSE_RELEASED_FILES_INTERVAL + 5.0
                while HDF5Handler.HDF5FileEntry._open_count > open_count and time.monotonic() < deadline:
                    document_model.event_loop.run_until_complete(asyncio.sleep(0.05))
                self.assertEqual(open_count, HDF5Handler.HDF5FileEntry._open_count)

    def test_title_change_file_closes_once_idle(self):
        stored = numpy.random.default_rng(46).random((3, 5, 7)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5; a delay of 0 closes idle files at the next close.
        with create_temp_profile_context(large_format_size=0, idle_file_delay=0.0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                open_count = HDF5Handler.HDF5FileEntry._open_count
                data_item = document_model.data_items[0]
                data_item.title = "title"
                self.assertEqual(open_count + 1, HDF5Handler.HDF5FileEntry._open_count)
                document_model.close_released_files()
                self.assertEqual(open_count, HDF5Handler.HDF5FileEntry._open_count)

    def test_file_used_within_delay_stays_open(self):
        stored = numpy.random.default_rng(46).random((3, 5, 7)).astype(numpy.float32)
        clock_time = [100.0]
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0, idle_file_delay=5.0, clock=lambda: clock_time[0]) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                open_count = HDF5Handler.HDF5FileEntry._open_count
                data_item = document_model.data_items[0]
                # each read takes and drops a data handle; in all, more time passes than the delay.
                for index in range(10):
                    self.assertTrue(numpy.array_equal(stored[index % 3], data_item.xdata.data[index % 3]))
                    document_model.close_released_files()
                    self.assertEqual(open_count + 1, HDF5Handler.HDF5FileEntry._open_count)
                    clock_time[0] += 1.0
                clock_time[0] += 4.0
                document_model.close_released_files()
                self.assertEqual(open_count, HDF5Handler.HDF5FileEntry._open_count)

    def test_held_hdf5_file_stays_open_while_idle(self):
        stored = numpy.random.default_rng(46).random((3, 5, 7)).astype(numpy.float32)
        replacement = numpy.random.default_rng(48).random((5, 4, 6)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5; a delay of 0 closes idle files at the next close.
        with create_temp_profile_context(large_format_size=0, idle_file_delay=0.0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                open_count = HDF5Handler.HDF5FileEntry._open_count
                data_item = document_model.data_items[0]
                # data of a new shape goes into a new file, which is queued as idle; its data is then held, as a display
                # holds it.
                data_item.set_data(replacement)
                with data_item.data_ref():
                    document_model.close_released_files()
                    self.assertEqual(open_count + 1, HDF5Handler.HDF5FileEntry._open_count)
                    self.assertTrue(numpy.array_equal(replacement, data_item.data))
                document_model.close_released_files()
                self.assertEqual(open_count, HDF5Handler.HDF5FileEntry._open_count)

    def test_item_set_from_hdf5_item_stays_readable(self):
        stored = numpy.random.default_rng(46).random((3, 5, 7)).astype(numpy.float32)
        replacement = numpy.random.default_rng(47).random((5, 4, 6)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 3, 4), numpy.float32)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                # the target stays held, as it does while displayed.
                with target_data_item.data_ref():
                    target_data_item.set_xdata(source_data_item.xdata)
                    source_data_item.set_data(replacement)
                    self.assertTrue(numpy.array_equal(stored, target_data_item.data))
                    self.assertTrue(numpy.array_equal(replacement, source_data_item.data))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                self.assertTrue(numpy.array_equal(replacement, source_data_item.data))
                self.assertTrue(numpy.array_equal(stored, target_data_item.data))

    def test_item_set_from_hdf5_item_lets_its_file_close(self):
        stored = numpy.random.default_rng(46).random((3, 5, 7)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5; a delay of 0 closes idle files at the next close.
        with create_temp_profile_context(large_format_size=0, idle_file_delay=0.0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 3, 4), numpy.float32)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                open_count = HDF5Handler.HDF5FileEntry._open_count
                source_data_item, target_data_item = document_model.data_items
                # the target stays held, as it does while displayed.
                with target_data_item.data_ref():
                    target_data_item.set_xdata(source_data_item.xdata)
                    document_model.close_released_files()
                    self.assertEqual(open_count, HDF5Handler.HDF5FileEntry._open_count)

    def test_item_set_from_hdf5_view_stays_readable(self):
        stored = numpy.random.default_rng(46).random((3, 5, 7)).astype(numpy.float32)
        replacement = numpy.random.default_rng(47).random((5, 4, 6)).astype(numpy.float32)
        # a large format size of 256 stores the float32 source in HDF5 and its float16 view, of 210 bytes, in ndata.
        with create_temp_profile_context(large_format_size=256) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((2, 3, 4), numpy.float16)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                # the target stays loaded, as it does while displayed.
                with target_data_item.data_ref():
                    target_data_item.set_xdata(DataAndMetadata.new_data_and_metadata(source_data_item.data.astype(numpy.float16)))
                    self.assertTrue(target_data_item._test_get_file_path().endswith(".ndata"))
                    source_data_item.set_data(replacement)
                    self.assertTrue(numpy.array_equal(stored.astype(numpy.float16), target_data_item.data))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(stored.astype(numpy.float16), document_model.data_items[1].data))

    def test_set_in_transaction_copies_other_items_data(self):
        stored = numpy.random.default_rng(69).random((3, 5, 7)).astype(numpy.float32)
        replacement = numpy.full((3, 5, 7), 2.0, numpy.float32)
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((3, 5, 7), numpy.float32)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                # a target which kept the other item's data handle until the transaction ended would take the other item's
                # change.
                with document_model.item_transaction(target_data_item):
                    target_data_item.set_xdata(source_data_item.xdata)
                    source_data_item.set_data(replacement)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                self.assertTrue(numpy.array_equal(replacement, numpy.asarray(source_data_item.data)))
                self.assertTrue(numpy.array_equal(stored, numpy.asarray(target_data_item.data)))

    def test_partial_update_does_not_change_other_item(self):
        stored = numpy.random.default_rng(65).random((3, 5, 7)).astype(numpy.float32)
        frame = DataAndMetadata.new_data_and_metadata(numpy.full((5, 7), 9.0, numpy.float32))
        data_metadata = DataAndMetadata.DataMetadata(data_shape_and_dtype=((3, 5, 7), numpy.dtype(numpy.float32)), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
        expected = numpy.copy(stored)
        expected[0] = 9.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
                document_model.append_data_item(DataItem.DataItem(numpy.zeros((3, 5, 7), numpy.float32)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                # a partial update into the other item's data handle would change the other item's file.
                with document_model.item_transaction(target_data_item):
                    target_data_item.set_xdata(source_data_item.xdata)
                    target_data_item.set_data_and_metadata_partial(data_metadata, frame, (slice(None), slice(None)), (slice(0, 1), slice(None), slice(None)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                source_data_item, target_data_item = document_model.data_items
                self.assertTrue(numpy.array_equal(stored, numpy.asarray(source_data_item.data)))
                self.assertTrue(numpy.array_equal(expected, numpy.asarray(target_data_item.data)))

    def test_partial_update_from_view_of_own_data(self):
        stored = numpy.random.default_rng(67).random((3, 5, 7))
        frame = DataAndMetadata.new_data_and_metadata(numpy.full((5, 7), 9.0, numpy.float32))
        data_metadata = DataAndMetadata.DataMetadata(data_shape_and_dtype=((3, 5, 7), numpy.dtype(numpy.float32)), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
        expected = stored.astype(numpy.float32)
        expected[0] = 9.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(stored))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                with document_model.item_transaction(data_item):
                    # a set from a view of the item's own data, in another dtype, replaces the item's file while the view reads
                    # the old one, and a view takes no partial update.
                    data_item.set_data(data_item.data.astype(numpy.float32))
                    data_item.set_data_and_metadata_partial(data_metadata, frame, (slice(None), slice(None)), (slice(0, 1), slice(None), slice(None)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(expected, numpy.asarray(document_model.data_items[0].data)))

    def test_data_files_log_is_off_by_default_and_records_a_data_file_created_and_deleted_once_on(self):
        logger = logging.getLogger("nion.swift.data_files")
        # a large format size of 256 stores (2, 3) float32 data in ndata and (3, 5, 7) float32 data in HDF5.
        with create_temp_profile_context(large_format_size=256) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                # off by default.
                self.assertFalse(logger.isEnabledFor(logging.DEBUG))
                # once on, creating an ndata file and deleting it as the data moves to HDF5 are recorded. assertLogs puts
                # the logger at DEBUG and restores its level afterwards.
                with self.assertLogs(logger, logging.DEBUG) as captured:
                    data_item = DataItem.DataItem(numpy.zeros((2, 3), numpy.float32))
                    document_model.append_data_item(data_item)
                    ndata_file_path = data_item._test_get_file_path()
                    data_item.set_data(numpy.ones((3, 5, 7), numpy.float32))
                self.assertTrue(any("data file created" in message and ndata_file_path in message for message in captured.output))
                self.assertTrue(any("data file deleted" in message and ndata_file_path in message for message in captured.output))

    def test_writing_empty_data_item_returns_expected_values(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                reference = data_item._test_get_file_path()
                self.assertFalse(display_item.data_item.has_data)
                self.assertIsNone(display_item.data_item.data_shape)
                self.assertIsNone(display_item.data_item.data_dtype)
                self.assertIsNotNone(reference)
            document_model = None

    def test_writing_data_item_with_no_data_sources_returns_expected_values(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=True)
            data_item = DataItem.DataItem()
            document_model.append_data_item(data_item)
            reference = data_item._test_get_file_path()
            self.assertIsNotNone(reference)

    def test_data_writes_to_file_after_transaction(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                # write data with transaction
                data_file_path = data_item._test_get_file_path()
                with document_model.item_transaction(data_item):
                    display_item.data_item.set_data(numpy.zeros((16, 16), numpy.uint32))
                    # make sure data does NOT exist during the transaction
                    self.assertIsNone(data_item.read_external_data("data"))
                # make sure it DOES exist after the transaction
                self.assertTrue(os.path.exists(data_file_path))
                self.assertTrue(os.path.isfile(data_file_path))
                self.assertIsNotNone(data_item.read_external_data("data"))
            document_model = None

    def test_begin_end_transaction_with_no_change_should_not_write(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                # force a write and verify
                with document_model.item_transaction(data_item):
                    pass
                self.assertEqual(len(profile_context.data_properties_map.keys()), 1)
                # continue with test
                data_item._set_modified(modified)
                self.assertEqual(document_model.data_items[0].modified, modified)
                # now clear the memory_persistent_storage_system and see if it gets written again
                profile_context.data_properties_map.clear()
                with document_model.item_transaction(data_item):
                    pass
                self.assertEqual(document_model.data_items[0].modified, modified)
                # properties should still be empty, unless it was written again
                self.assertEqual(profile_context.data_properties_map, dict())

    def test_begin_end_transaction_with_change_should_write(self):
        # converse of previous test
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                data_item._set_modified(modified)
                self.assertEqual(document_model.data_items[0].modified, modified)
                # now clear the memory_persistent_storage_system and see if it gets written again
                profile_context.data_properties_map.clear()
                with document_model.item_transaction(data_item):
                    data_item.category = "category"
                self.assertNotEqual(document_model.data_items[0].modified, modified)
                # properties should still be empty, unless it was written again
                self.assertNotEqual(profile_context.data_properties_map, dict())

    def test_begin_end_transaction_with_non_data_change_should_not_write_data(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                # now clear the memory_persistent_storage_system and see if it gets written again
                profile_context.data_map.clear()
                with document_model.item_transaction(data_item):
                    data_item.caption = "caption"
                self.assertEqual(profile_context.data_map, dict())

    def test_begin_end_transaction_with_data_change_should_write_data(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                # now clear the memory_persistent_storage_system and see if it gets written again
                profile_context.data_map.clear()
                with document_model.item_transaction(data_item):
                    data_item.set_data(numpy.zeros((17, 17), numpy.uint32))
                self.assertEqual(profile_context.data_map[str(data_item.uuid)].shape, (17, 17))

    def test_begin_end_transaction_with_data_change_should_write_display_item(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                graphic = Graphics.PointGraphic()
                display_item.add_graphic(graphic)
                # now clear the memory_persistent_storage_system and see if it gets written again
                profile_context.project_properties["display_items"][0]["graphics"][0].clear()
                self.assertFalse(profile_context.project_properties["display_items"][0]["graphics"][0])
                with document_model.item_transaction(display_item):
                    graphic.label = "Fred"
                    self.assertFalse(profile_context.project_properties["display_items"][0]["graphics"][0])
                self.assertEqual("Fred", profile_context.project_properties["display_items"][0]["graphics"][0]["label"])
                graphic.label = "Grumble"
                self.assertEqual("Grumble", profile_context.project_properties["display_items"][0]["graphics"][0]["label"])

    def test_data_removes_file_after_original_date_and_session_change(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                data_item.created = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
                data_item.set_data(numpy.zeros((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                data_file_path = data_item._test_get_file_path()
                # make sure it get written to disk
                self.assertTrue(os.path.exists(data_file_path))
                self.assertTrue(os.path.isfile(data_file_path))
                # change the original date
                data_item.created = DateTime.utcnow()
                data_item.session_id = "20000531-000000"
                document_model.remove_data_item(data_item)
            # the file of a removed data item is deleted when the project closes.
            self.assertFalse(os.path.exists(data_file_path))
            document_model = None

    def test_reloading_data_item_with_display_builds_graphics_properly(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.save_document(document_controller)
                read_data_item = document_model.data_items[0]
                read_data_item_specifier = Persistence.PersistentObjectSpecifier(read_data_item.uuid)
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                self.assertEqual(len(read_display_item.graphics), 9)  # verify assumptions
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                read_data_item = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(read_data_item_specifier))
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                # verify graphics reload
                self.assertEqual(len(read_display_item.graphics), 9)

    def test_writing_empty_data_item_followed_by_writing_data_adds_correct_calibrations(self):
        # this failed due to a key aliasing issue.
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                # create empty data item
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                with document_model.item_transaction(data_item):
                    display_item.data_item.set_data(numpy.zeros((16, 16), numpy.uint32))
                self.assertEqual(len(display_item.data_item.dimensional_calibrations), 2)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                read_data_item = document_controller.document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                # verify calibrations
                self.assertEqual(len(read_display_item.data_item.dimensional_calibrations), 2)

    def test_reloading_data_item_establishes_display_connection_to_storage(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                pass

    def test_reloaded_line_profile_operation_binds_to_roi(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_line_profile_new(display_item, display_item.data_item)
                display_item.graphics[0].vector = (0.1, 0.2), (0.3, 0.4)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                data_item2 = document_model.data_items[1]
                display_item = document_model.get_display_item_for_data_item(data_item)
                # verify that properties read it correctly
                self.assertEqual(display_item.graphics[0].start, (0.1, 0.2))
                self.assertEqual(display_item.graphics[0].end, (0.3, 0.4))
                display_item.graphics[0].start = 0.11, 0.22
                vector = document_model.get_data_item_computation(data_item2).get_input("line_region").vector
                self.assertEqual(vector[0], (0.11, 0.22))
                self.assertEqual(vector[1], (0.3, 0.4))

    def test_reloaded_line_plot_has_valid_calibration_style(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, ), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual("calibrated", display_item.calibration_style_id)
                self.assertEqual("calibrated", display_item.display_info.display_calibration_info.calibration_style_id)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual("calibrated", display_item.calibration_style_id)
                self.assertEqual("calibrated", display_item.display_info.display_calibration_info.calibration_style_id)

    def test_reloaded_graphics_load_properly(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                rect_graphic = Graphics.RectangleGraphic()
                rect_graphic.bounds = ((0.25, 0.25), (0.5, 0.5))
                display_item.add_graphic(rect_graphic)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                read_data_item = document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                # verify
                self.assertEqual(len(read_display_item.graphics), 1)

    def test_unknown_graphics_load_properly(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                rect_graphic = Graphics.RectangleGraphic()
                rect_graphic.bounds = ((0.25, 0.25), (0.5, 0.5))
                display_item.add_graphic(rect_graphic)
            profile_context.project_properties["display_items"][0]["graphics"][0]["type"] = "magical-graphic"
            # read it back
            with profile_context.create_document_model(auto_close=False).ref():
                pass

    def test_reloaded_regions_load_properly(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                point_region = Graphics.PointGraphic()
                point_region.position = (0.6, 0.4)
                point_region_uuid = point_region.uuid
                document_model.get_display_item_for_data_item(data_item).add_graphic(point_region)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                read_data_item = document_controller.document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                # verify
                self.assertEqual(read_display_item.graphics[0].type, "point-graphic")
                self.assertEqual(read_display_item.graphics[0].uuid, point_region_uuid)
                self.assertEqual(read_display_item.graphics[0].position, (0.6, 0.4))

    def test_reloaded_empty_data_groups_load_properly(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_group = DataGroup.DataGroup()
                document_model.append_data_group(data_group)
            # read it back
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                pass

    def test_new_data_item_stores_uuid_and_data_info_in_properties_immediately(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            document_model.append_data_item(data_item)
            data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
            self.assertTrue("data_shape" in data_item_properties)
            self.assertTrue("data_dtype" in data_item_properties)
            self.assertTrue("uuid" in data_item_properties)
            self.assertTrue("version" in data_item_properties)

    def test_deleting_dependent_after_deleting_source_succeeds(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_item.set_data(numpy.zeros((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_item2 = document_model.get_invert_new(display_item, display_item.data_item)
                data_file_path = data_item._test_get_file_path()
                data2_file_path = data_item2._test_get_file_path()
                # make sure assumptions are correct
                self.assertTrue(os.path.exists(data_file_path))
                self.assertTrue(os.path.isfile(data_file_path))
                self.assertTrue(os.path.exists(data2_file_path))
                self.assertTrue(os.path.isfile(data2_file_path))
            document_model = None
            # delete the original file
            os.remove(data_file_path)
            # read it back the library
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.data_items), 1)
                self.assertTrue(os.path.isfile(data2_file_path))
                # make sure dependent gets deleted
                document_model.remove_data_item(document_model.data_items[0])
            # the file of a removed data item is deleted when the project closes.
            self.assertFalse(os.path.exists(data2_file_path))
            document_model = None

    def test_properties_are_able_to_be_cleared_and_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8)))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_item.display_type = "image"
                display_item.display_type = None
            # make sure it reloads without changing modification
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                self.assertIsNone(display_item.display_type)

    def test_properties_with_no_data_reloads(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item.title = "TitleX"
            # read it back the library
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.data_items), 1)
                self.assertEqual(document_model.data_items[0].title, "TitleX")

    def test_resized_data_reloads(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(data=numpy.zeros((16, 16)))
                document_model.append_data_item(data_item)
                data_item.set_data(numpy.zeros((32, 32)))
            # read it back the library
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.data_items), 1)
                self.assertEqual(document_model.data_items[0].data.shape, (32, 32))

    def test_resized_data_reclaims_space(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(data=numpy.zeros((32, 32)))
                document_model.append_data_item(data_item)
                data_file_path = data_item._test_get_file_path()
                file_size = os.path.getsize(data_file_path)
                data_item.set_data(numpy.zeros((16, 16)))
                self.assertLess(os.path.getsize(data_file_path), file_size)

    def test_data_items_written_with_newer_version_get_ignored(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                # increment the version on the data item
                list(profile_context.data_properties_map.values())[0]["version"] = DataItem.DataItem.writer_version + 1
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                # check it
                self.assertEqual(len(document_model.data_items), 0)

    def test_reloading_composite_operation_reconnects_when_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                crop_region = Graphics.RectangleGraphic()
                crop_region.bounds = ((0.25, 0.25), (0.5, 0.5))
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_item.add_graphic(crop_region)
                display_panel = document_controller.selected_display_panel
                display_panel.set_display_panel_display_item(display_item)
                new_data_item = document_model.get_invert_new(display_item, display_item.data_item, crop_region)
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                read_data_item = document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                computation_bounds = document_model.get_data_item_computation(document_model.data_items[1]).get_input_graphic("src").bounds
                self.assertEqual(read_display_item.graphics[0].bounds, computation_bounds)
                read_display_item.graphics[0].bounds = ((0.3, 0.4), (0.5, 0.6))
                computation_bounds = document_model.get_data_item_computation(document_model.data_items[1]).get_input_graphic("src").bounds
                self.assertEqual(read_display_item.graphics[0].bounds, computation_bounds)

    def test_inverted_data_item_does_not_need_recompute_when_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_invert_new(display_item, display_item.data_item)
                document_model.recompute_all()
            # reload and check inverted data item does not need recompute
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item2 = document_model.data_items[1]
                read_display_item2 = document_model.get_display_item_for_data_item(read_data_item2)
                self.assertFalse(document_model.get_data_item_computation(read_display_item2.data_item).needs_update)

    def test_data_item_with_persistent_r_value_does_not_need_recompute_when_reloaded(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_invert_new(display_item, display_item.data_item)
                document_model.recompute_all()
                document_model.assign_variable_to_display_item(display_item)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item2 = document_model.data_items[1]
                read_display_item2 = document_model.get_display_item_for_data_item(read_data_item2)
                self.assertFalse(document_model.get_data_item_computation(read_display_item2.data_item).needs_update)

    def test_computations_with_id_update_to_latest_version_when_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            modifieds = dict()
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                crop_region = Graphics.RectangleGraphic()
                display_item.add_graphic(crop_region)
                inverted_data_item = document_model.get_invert_new(display_item, display_item.data_item)
                cropped_inverted_data_item = document_model.get_invert_new(display_item, display_item.data_item, crop_region)
                document_model.recompute_all()
                modifieds[str(inverted_data_item.uuid)] = inverted_data_item.modified
                modifieds[str(cropped_inverted_data_item.uuid)] = cropped_inverted_data_item.modified
            # modify original expression to be something else
            original_expressions = dict()
            for data_item_uuid in profile_context.data_properties_map.keys():
                computation_dict = profile_context.data_properties_map[data_item_uuid].get("computation", dict())
                original_expression = computation_dict.get("original_expression")
                if original_expression:
                    computation_dict["original_expression"] = "incorrect"
                    original_expressions[data_item_uuid] = original_expression
            # reload and check inverted data item has updated original expression, does not need recompute, and has not been modified
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                for data_item_uuid in original_expressions.keys():
                    data_item_specifier = Persistence.PersistentObjectSpecifier(uuid.UUID(data_item_uuid))
                    data_item = typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(data_item_specifier))
                    self.assertEqual(document_model.get_data_item_computation(data_item).original_expression, original_expressions[data_item_uuid])
                    self.assertFalse(document_model.get_data_item_computation(data_item).needs_update)
                    self.assertEqual(data_item.modified, modifieds[data_item_uuid])

    def test_line_profile_with_intervals_does_not_recompute_when_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                line_profile_data_item = document_model.get_line_profile_new(display_item, display_item.data_item)
                line_profile_display_item = document_model.get_display_item_for_data_item(line_profile_data_item)
                line_profile_display_item.add_graphic(Graphics.IntervalGraphic())
                document_model.recompute_all()
                self.assertFalse(document_model.get_data_item_computation(document_model.data_items[1]).needs_update)
            # reload and check data item does not need recompute
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertFalse(document_model.get_data_item_computation(document_model.data_items[1]).needs_update)

    def test_cropped_data_item_with_region_does_not_need_recompute_when_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                crop_region = Graphics.RectangleGraphic()
                display_item.add_graphic(crop_region)
                document_model.get_crop_new(display_item, display_item.data_item, crop_region)
                document_model.recompute_all()
                read_data_item2 = document_model.data_items[1]
                read_display_item2 = document_model.get_display_item_for_data_item(read_data_item2)
                self.assertFalse(document_model.get_data_item_computation(read_display_item2.data_item).needs_update)
            # reload and check inverted data item does not need recompute
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertFalse(document_model.get_data_item_computation(document_model.data_items[1]).needs_update)

    def test_cropped_data_item_with_region_still_updates_when_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((8, 8), float))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                crop_region = Graphics.RectangleGraphic()
                crop_region.bounds = (0.25, 0.25), (0.5, 0.5)
                display_item.add_graphic(crop_region)
                document_model.get_crop_new(display_item, display_item.data_item, crop_region)
                document_model.recompute_all()
                read_data_item2 = document_model.data_items[1]
                read_display_item2 = document_model.get_display_item_for_data_item(read_data_item2)
                self.assertFalse(document_model.get_data_item_computation(read_display_item2.data_item).needs_update)
                self.assertEqual(read_display_item2.data_item.data_shape, (4, 4))
            # reload and check inverted data item does not need recompute
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.recompute_all()  # shouldn't be necessary unless other tests fail
                read_data_item = document_model.data_items[0]
                read_display_item = document_model.get_display_item_for_data_item(read_data_item)
                read_data_item2 = document_model.data_items[1]
                read_display_item2 = document_model.get_display_item_for_data_item(read_data_item2)
                read_display_item.graphics[0].bounds = (0.25, 0.25), (0.75, 0.75)
                document_model.recompute_all()
                self.assertEqual(read_display_item2.data_item.data_shape, (6, 6))

    def test_data_items_v1_migration(self):
        # construct v1 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["spatial_calibrations"] = [{ "origin": 1.0, "scale": 2.0, "units": "mm" }, { "origin": 1.0, "scale": 2.0, "units": "mm" }]
            data_item_dict["intensity_calibration"] = { "origin": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_source_uuid"] = str(uuid.uuid4())
            data_item_dict["properties"] = { "voltage": 200.0, "session_uuid": str(uuid.uuid4()) }
            data_item_dict["version"] = 1
            profile_context.data_map["A"] = numpy.zeros((8, 8), numpy.uint32)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check it
                self.assertEqual(len(document_model.data_items), 1)
                data_item = document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)
                self.assertEqual(len(display_item.data_item.dimensional_calibrations), 2)
                self.assertEqual(display_item.data_item.dimensional_calibrations[0], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.dimensional_calibrations[1], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.intensity_calibration, Calibration.Calibration(offset=0.1, scale=0.2, units="l"))
                self.assertEqual(data_item.metadata.get("hardware_source")["voltage"], 200.0)
                self.assertFalse("session_uuid" in data_item.metadata.get("hardware_source"))
                self.assertIsNone(data_item.session_id)  # v1 is not allowed to set session_id
                self.assertEqual(display_item.data_item.data_dtype, numpy.uint32)
                self.assertEqual(display_item.data_item.data_shape, (8, 8))

    def test_data_items_v2_migration(self):
        # construct v2 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["displays"] = [{"graphics": [{"type": "rect-graphic"}]}]
            data_item_dict["operations"] = [{"operation_id": "invert-operation"}]
            data_item_dict["master_data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_item_dict["master_data_shape"] = (8, 8)
            data_item_dict["version"] = 2
            profile_context.data_map["A"] = numpy.zeros((8, 8), numpy.uint32)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check it
                self.assertEqual(len(document_model.data_items), 1)
                data_item = document_model.data_items[0]
                display_item = document_model.display_items[0]
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)
                display_item_properties = display_item.persistent_storage.get_item_properties(display_item)
                self.assertTrue("uuid" in display_item_properties)
                self.assertTrue("uuid" in display_item_properties["graphics"][0])

    def test_data_items_v3_migration(self):
        # construct v3 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_item_dict["intrinsic_spatial_calibrations"] = [{ "origin": 1.0, "scale": 2.0, "units": "mm" }, { "origin": 1.0, "scale": 2.0, "units": "mm" }]
            data_item_dict["intrinsic_intensity_calibration"] = { "origin": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["master_data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_item_dict["master_data_shape"] = (8, 8)
            data_item_dict["version"] = 3
            profile_context.data_map["A"] = numpy.zeros((8, 8), numpy.uint32)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check it
                self.assertEqual(len(document_model.data_items), 1)
                data_item = document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)
                self.assertEqual(len(display_item.data_item.dimensional_calibrations), 2)
                self.assertEqual(display_item.data_item.dimensional_calibrations[0], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.dimensional_calibrations[1], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.intensity_calibration, Calibration.Calibration(offset=0.1, scale=0.2, units="l"))

    def test_data_items_v4_migration(self):
        # construct v4 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            region_uuid_str = str(uuid.uuid4())
            data_item_dict["regions"] = [{"type": "rectangle-region", "uuid": region_uuid_str}]
            data_item_dict["operations"] = [{"operation_id": "crop-operation", "region_uuid": region_uuid_str}]
            data_item_dict["master_data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_item_dict["master_data_shape"] = (8, 8)
            data_item_dict["version"] = 4
            profile_context.data_map["A"] = numpy.zeros((8, 8), numpy.uint32)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check it
                self.assertEqual(len(document_model.data_items), 1)
                data_item = document_model.data_items[0]
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)
                self.assertIsNotNone(document_model.get_data_item_computation(data_item))
                # not really checking beyond this; the program has changed enough to make the region connection not work without a data source

    def test_data_items_v5_migration(self):
        # construct v5 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_item_dict["master_data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_item_dict["master_data_shape"] = (8, 8)
            data_item_dict["intrinsic_spatial_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_item_dict["intrinsic_intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["datetime_original"] = {'dst': '+60', 'tz': '-0800', 'local_datetime': '2000-06-30T15:01:00.000000'}
            data_item_dict["version"] = 5
            profile_context.data_map["A"] = numpy.zeros((8, 8), numpy.uint32)
            data_item2_dict = profile_context.data_properties_map.setdefault("B", dict())
            data_item2_dict["uuid"] = str(uuid.uuid4())
            data_item2_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_item2_dict["operations"] = [{"operation_id": "invert-operation"}]
            data_item2_dict["data_sources"] = [data_item_dict["uuid"]]
            data_item2_dict["datetime_original"] = {'dst': '+60', 'tz': '-0800', 'local_datetime': '2000-06-30T15:02:00.000000'}
            data_item2_dict["version"] = 5
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check it
                self.assertEqual(len(document_model.data_items), 2)
                self.assertEqual(str(document_model.data_items[0].uuid), data_item_dict["uuid"])
                self.assertEqual(str(document_model.data_items[1].uuid), data_item2_dict["uuid"])
                data_item = document_model.data_items[1]
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)
                self.assertIsNotNone(document_model.get_data_item_computation(data_item))
                self.assertEqual(len(document_model.get_data_item_computation(data_item).variables), 1)
                self.assertEqual(document_model.get_data_item_computation(data_item).get_input_data_item("src"), document_model.data_items[0])
                # calibration renaming
                data_item = document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual(len(display_item.data_item.dimensional_calibrations), 2)
                self.assertEqual(display_item.data_item.dimensional_calibrations[0], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.dimensional_calibrations[1], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.intensity_calibration, Calibration.Calibration(offset=0.1, scale=0.2, units="l"))

    def test_data_items_v6_migration(self):
        # construct v6 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_item_dict["master_data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_item_dict["master_data_shape"] = (8, 8)
            data_item_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_item_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["datetime_original"] = {'dst': '+60', 'tz': '-0800', 'local_datetime': '2000-06-30T15:01:00.000000'}
            data_item_dict["version"] = 6
            profile_context.data_map["A"] = numpy.zeros((8, 8), numpy.uint32)
            data_item2_dict = profile_context.data_properties_map.setdefault("B", dict())
            data_item2_dict["uuid"] = str(uuid.uuid4())
            data_item2_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_item2_dict["operation"] = {"type": "operation", "operation_id": "invert-operation", "data_sources": [{"type": "data-item-data-source", "data_item_uuid": data_item_dict["uuid"]}]}
            data_item2_dict["version"] = 6
            data_item3_dict = profile_context.data_properties_map.setdefault("C", dict())
            data_item3_dict["uuid"] = str(uuid.uuid4())
            data_item3_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_item3_dict["master_data_dtype"] = None
            data_item3_dict["master_data_shape"] = None
            data_item3_dict["dimensional_calibrations"] = []
            data_item3_dict["intensity_calibration"] = {}
            data_item2_dict["datetime_original"] = {'dst': '+60', 'tz': '-0800', 'local_datetime': '2000-06-30T15:02:00.000000'}
            data_item3_dict["version"] = 6
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check it
                self.assertEqual(len(document_model.data_items), 3)
                self.assertEqual(str(document_model.data_items[0].uuid), data_item_dict["uuid"])
                self.assertEqual(str(document_model.data_items[1].uuid), data_item2_dict["uuid"])
                self.assertEqual(str(document_model.data_items[2].uuid), data_item3_dict["uuid"])
                data_item = document_model.data_items[1]
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)
                self.assertIsNotNone(document_model.get_data_item_computation(data_item))
                self.assertEqual(len(document_model.get_data_item_computation(data_item).variables), 1)
                self.assertEqual(document_model.get_data_item_computation(data_item).get_input_data_item("src"), document_model.data_items[0])
                # calibration renaming
                data_item = document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual(len(display_item.data_item.dimensional_calibrations), 2)
                self.assertEqual(display_item.data_item.dimensional_calibrations[0], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.dimensional_calibrations[1], Calibration.Calibration(offset=1.0, scale=2.0, units="mm"))
                self.assertEqual(display_item.data_item.intensity_calibration, Calibration.Calibration(offset=0.1, scale=0.2, units="l"))

    def test_data_items_v7_migration(self):
        # construct v7 data item
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["version"] = 7
            caption, title = "caption", "title"
            data_item_dict["caption"] = caption
            data_item_dict["title"] = title
            reference_date = {'dst': '+60', 'tz': '-0800', 'local_datetime': '2000-06-30T15:02:00.000000'}
            data_item_dict["datetime_original"] = reference_date
            data_source_dict = dict()
            data_source_dict["uuid"] = str(uuid.uuid4())
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            metadata = {"instrument": "a big screwdriver", "extra_high_tension": 42}
            new_metadata = {"instrument": "a big screwdriver", "autostem": { "high_tension_v": 42}, "extra_high_tension": 42 }
            data_item_dict["hardware_source"] = metadata
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 1)
                self.assertEqual(document_model.data_items[0].metadata.get("hardware_source"), new_metadata)
                self.assertEqual(document_model.data_items[0].caption, caption)
                self.assertEqual(document_model.data_items[0].title, title)
                self.assertEqual(document_model.data_items[0].created, datetime.datetime.strptime("2000-06-30T22:02:00.000000", "%Y-%m-%dT%H:%M:%S.%f"))
                self.assertEqual(document_model.data_items[0].modified, document_model.data_items[0].created)
                self.assertEqual(document_model.data_items[0].metadata.get("hardware_source").get("autostem").get("high_tension_v"), 42)

    def test_data_items_v8_to_v9_fft_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}  # TODO: make one with values
            dst_reference["region_connections"] = {}  # TODO: make one with region connections
            dst_reference["operation_id"] = "fft-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "fft")
                self.assertEqual(len(computation.variables), 1)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertIsNone(computation._get_variable("src").input_operation.operation_id)
                self.assertEqual(computation.get_output("target"), document_model.data_items[1])
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_cross_correlate_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]

            src2_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            src2_data_item_dict["uuid"] = str(uuid.uuid4())
            src2_data_item_dict["version"] = 8
            src2_data_source_dict = dict()
            src2_uuid_str = str(uuid.uuid4())
            src2_data_source_dict["uuid"] = src2_uuid_str
            src2_data_source_dict["type"] = "buffered-data-source"
            src2_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src2_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src2_data_source_dict["data_shape"] = (8, 8)
            src2_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src2_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src2_data_item_dict["data_sources"] = [src2_data_source_dict]

            dst_data_item_dict = profile_context.data_properties_map.setdefault("C", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}  # TODO: make one with values
            dst_reference["region_connections"] = {}  # TODO: make one with region connections
            dst_reference["operation_id"] = "cross-correlate-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}, {"buffered_data_source_uuid": src2_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 3)
                computation = document_model.get_data_item_computation(document_model.data_items[2])
                self.assertEqual(computation.processing_id, "cross-correlate")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.crosscorrelate(src1.cropped_display_xdata, src2.cropped_display_xdata)"))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src1"), document_model.data_items[0])
                self.assertEqual(computation.get_input_data_item("src2"), document_model.data_items[1])
                data1 = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data1)
                data2 = numpy.arange(64).reshape((8, 8))
                document_model.data_items[1].set_data(data2)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_gaussian_blur_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["regions"] = [{"type": "rectangle-region", "uuid": crop_uuid_str, "size": (0.4, 0.5), "center": (0.4, 0.55)}]
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            crop_data_source_dict = dict()
            crop_data_source_dict["uuid"] = str(uuid.uuid4())
            crop_data_source_dict["type"] = "buffered-data-source"
            crop_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            crop_data_source_dict["dimensional_calibrations"] = []
            crop_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            crop_reference = dict()
            crop_reference["uuid"] = str(uuid.uuid4())
            crop_reference["type"] = "operation"
            crop_reference["values"] = {"value": {"bounds": ((0.2, 0.3), (0.4, 0.5))}}
            crop_reference["region_connections"] = {"crop": crop_uuid_str}
            crop_reference["operation_id"] = "crop-operation"
            crop_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {"sigma": 1.7}
            dst_reference["region_connections"] = {}
            dst_reference["operation_id"] = "gaussian-blur-operation"
            dst_reference["data_sources"] = [crop_reference]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "gaussian-blur")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.gaussian_blur(src.cropped_display_xdata, sigma)"))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src"), document_model.display_items[0].graphics[0])
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[0][0], 0.2)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[0][1], 0.3)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[1][0], 0.4)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[1][1], 0.5)
                self.assertAlmostEqual(1.7, computation.get_input_value("sigma"))
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_median_filter_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {"size": 5}
            dst_reference["region_connections"] = {}
            dst_reference["operation_id"] = "median-filter-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "median-filter")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.median_filter(src.cropped_display_xdata, filter_size)"))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertAlmostEqual(5, computation.get_input_value("filter_size"))
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_slice_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {"slice_center": 3, "slice_width": 2}
            dst_reference["region_connections"] = {}
            dst_reference["operation_id"] = "slice-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "slice")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.slice_sum(src.cropped_xdata, center, width)"))
                self.assertEqual(len(computation.variables), 3)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertAlmostEqual(3, computation.get_input_value("center"))
                self.assertAlmostEqual(2, computation.get_input_value("width"))
                data = numpy.arange(512).reshape((8, 8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_crop_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["regions"] = [{"type": "rectangle-region", "uuid": crop_uuid_str, "size": (0.4, 0.5), "center": (0.4, 0.55)}]
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}
            dst_reference["region_connections"] = {"crop": crop_uuid_str}
            dst_reference["operation_id"] = "crop-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "crop")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("src.cropped_display_xdata"))
                self.assertEqual(len(computation.variables), 1)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src"), document_model.display_items[0].graphics[0])
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_projection_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["regions"] = [{"type": "rectangle-region", "uuid": crop_uuid_str, "size": (0.4, 0.5), "center": (0.4, 0.55)}]
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            crop_data_source_dict = dict()
            crop_data_source_dict["uuid"] = str(uuid.uuid4())
            crop_data_source_dict["type"] = "buffered-data-source"
            crop_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            crop_data_source_dict["dimensional_calibrations"] = []
            crop_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            crop_reference = dict()
            crop_reference["uuid"] = str(uuid.uuid4())
            crop_reference["type"] = "operation"
            crop_reference["values"] = {"value": {"bounds": ((0.2, 0.3), (0.4, 0.5))}}
            crop_reference["region_connections"] = {"crop": crop_uuid_str}
            crop_reference["operation_id"] = "crop-operation"
            crop_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}
            dst_reference["region_connections"] = {}
            dst_reference["operation_id"] = "projection-operation"
            dst_reference["data_sources"] = [crop_reference]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "sum")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.sum(src.cropped_xdata, src.cropped_xdata.datum_dimension_indexes[0])"))
                self.assertEqual(len(computation.variables), 1)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src"), document_model.display_items[0].graphics[0])
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[0][0], 0.2)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[0][1], 0.3)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[1][0], 0.4)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[1][1], 0.5)
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_convert_to_scalar_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["regions"] = [{"type": "rectangle-region", "uuid": crop_uuid_str, "size": (0.4, 0.5), "center": (0.4, 0.55)}]
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            crop_data_source_dict = dict()
            crop_data_source_dict["uuid"] = str(uuid.uuid4())
            crop_data_source_dict["type"] = "buffered-data-source"
            crop_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            crop_data_source_dict["dimensional_calibrations"] = []
            crop_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            crop_reference = dict()
            crop_reference["uuid"] = str(uuid.uuid4())
            crop_reference["type"] = "operation"
            crop_reference["values"] = {"value": {"bounds": ((0.2, 0.3), (0.4, 0.5))}}
            crop_reference["region_connections"] = {"crop": crop_uuid_str}
            crop_reference["operation_id"] = "crop-operation"
            crop_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}
            dst_reference["region_connections"] = {}
            dst_reference["operation_id"] = "convert-to-scalar-operation"
            dst_reference["data_sources"] = [crop_reference]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "convert-to-scalar")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("src.cropped_display_xdata"))
                self.assertEqual(len(computation.variables), 1)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src"), document_model.display_items[0].graphics[0])
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[0][0], 0.2)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[0][1], 0.3)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[1][0], 0.4)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].bounds[1][1], 0.5)
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_resample_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {"width": 200}  # height intentionally missing
            dst_reference["region_connections"] = {}
            dst_reference["operation_id"] = "resample-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "resample")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.resample_image(src.cropped_display_xdata, (height, width))"))
                self.assertEqual(len(computation.variables), 3)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertAlmostEqual(200, computation.get_input_value("width"))
                self.assertAlmostEqual(256, computation.get_input_value("height"))
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_pick_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            point_uuid_str = str(uuid.uuid4())
            src_data_source_dict["regions"] = [{"type": "point-region", "uuid": point_uuid_str, "position": (0.4, 0.5)}]
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}
            dst_reference["region_connections"] = {"pick": point_uuid_str}
            dst_reference["operation_id"] = "pick-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "pick-point")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.pick(src.xdata, pick_region.position)"))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input("pick_region"), document_model.display_items[0].graphics[0])
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].position[0], 0.4)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].position[1], 0.5)
                data = numpy.arange(512).reshape((8, 8, 8))
                document_model.data_items[0].set_data(data)
                data0 = DocumentModel.evaluate_data(computation).data
                self.assertIsNone(computation.error_text)
                document_model.display_items[0].graphics[0].position = 0.0, 0.0
                data1 = DocumentModel.evaluate_data(computation).data
                self.assertIsNone(computation.error_text)
                self.assertFalse(numpy.array_equal(data0, data1))
                self.assertTrue(numpy.array_equal(data1, data[0, 0, :]))
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_line_profile_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            line_uuid_str = str(uuid.uuid4())
            src_data_source_dict["regions"] = [{"type": "line-region", "uuid": line_uuid_str, "width": 1.3, "start": (0.2, 0.3), "end": (0.4, 0.5)}]
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}
            dst_reference["region_connections"] = {"line": line_uuid_str}
            dst_reference["operation_id"] = "line-profile-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "line-profile")
                self.assertEqual(computation.expression, Symbolic.xdata_expression(DocumentModel.DocumentModel._builtin_processors["line-profile"].expression.replace("{src}", "src")))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input("line_region"), document_model.display_items[0].graphics[0])
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].start[0], 0.2)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].start[1], 0.3)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].end[0], 0.4)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].end[1], 0.5)
                self.assertAlmostEqual(document_model.display_items[0].graphics[0].width, 1.3)
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v8_to_v9_unknown_migration(self):
        # construct v8 data items
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_data_item_dict["uuid"] = str(uuid.uuid4())
            src_data_item_dict["version"] = 8
            src_data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            src_data_source_dict["uuid"] = src_uuid_str
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]
            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 8
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            dst_reference = dict()
            dst_reference["uuid"] = str(uuid.uuid4())
            dst_reference["type"] = "operation"
            dst_reference["values"] = {}  # TODO: make one with values
            dst_reference["region_connections"] = {}  # TODO: make one with region connections
            dst_reference["operation_id"] = "unknown-bad-operation"
            dst_reference["data_sources"] = [{"buffered_data_source_uuid": src_uuid_str, "type": "data-item-data-source", "uuid": str(uuid.uuid4())}]
            dst_data_source_dict["data_source"] = dst_reference
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                self.assertIsNone(document_model.get_data_item_computation(document_model.data_items[1]))
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v9_to_v10_migration(self):
        # construct v9 data items with regions, make sure they get translated to graphics
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()
            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["version"] = 9
            data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            data_source_dict["uuid"] = src_uuid_str
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            point_uuid_str = str(uuid.uuid4())
            line_uuid_str = str(uuid.uuid4())
            rect_uuid_str = str(uuid.uuid4())
            ellipse_uuid_str = str(uuid.uuid4())
            interval_uuid_str = str(uuid.uuid4())
            data_source_dict["regions"] = [
                {"type": "point-region", "uuid": point_uuid_str, "region_id": "point", "label": "PointR", "position": (0.4, 0.5)},
                {"type": "line-region", "uuid": line_uuid_str, "region_id": "line", "label": "LineR", "width": 1.3, "start": (0.2, 0.3), "end": (0.4, 0.5)},
                {"type": "rectangle-region", "uuid": rect_uuid_str, "region_id": "rect", "label": "RectR", "center": (0.4, 0.3), "size": (0.44, 0.33)},
                {"type": "ellipse-region", "uuid": ellipse_uuid_str, "region_id": "ellipse", "label": "EllipseR", "center": (0.4, 0.3), "size": (0.44, 0.33)},
                {"type": "interval-region", "uuid": interval_uuid_str, "region_id": "interval", "label": "IntervalR", "start": 0.2, "end": 0.3},
                # NOTE: channel-region was introduced after 10
            ]
            data_item_dict["data_sources"] = [data_source_dict]
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 1)
                display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                graphics = display_item.graphics
                self.assertEqual(len(graphics), 5)
                self.assertIsInstance(graphics[0], Graphics.PointGraphic)
                self.assertEqual(str(graphics[0].uuid), point_uuid_str)
                self.assertEqual(graphics[0].graphic_id, "point")
                self.assertAlmostEqual(graphics[0].position[0], 0.4)
                self.assertAlmostEqual(graphics[0].position[1], 0.5)
                self.assertIsInstance(graphics[1], Graphics.LineProfileGraphic)
                self.assertEqual(str(graphics[1].uuid), line_uuid_str)
                self.assertEqual(graphics[1].graphic_id, "line")
                self.assertAlmostEqual(graphics[1].width, 1.3)
                self.assertAlmostEqual(graphics[1].start[0], 0.2)
                self.assertAlmostEqual(graphics[1].start[1], 0.3)
                self.assertAlmostEqual(graphics[1].end[0], 0.4)
                self.assertAlmostEqual(graphics[1].end[1], 0.5)
                self.assertIsInstance(graphics[2], Graphics.RectangleGraphic)
                self.assertEqual(str(graphics[2].uuid), rect_uuid_str)
                self.assertEqual(graphics[2].graphic_id, "rect")
                self.assertAlmostEqual(graphics[2].bounds[0][0], 0.4 - 0.44/2)
                self.assertAlmostEqual(graphics[2].bounds[0][1], 0.3 - 0.33/2)
                self.assertAlmostEqual(graphics[2].bounds[1][0], 0.44)
                self.assertAlmostEqual(graphics[2].bounds[1][1], 0.33)
                self.assertIsInstance(graphics[3], Graphics.EllipseGraphic)
                self.assertEqual(str(graphics[3].uuid), ellipse_uuid_str)
                self.assertEqual(graphics[3].graphic_id, "ellipse")
                self.assertAlmostEqual(graphics[3].bounds[0][0], 0.4 - 0.44/2)
                self.assertAlmostEqual(graphics[3].bounds[0][1], 0.3 - 0.33/2)
                self.assertAlmostEqual(graphics[3].bounds[1][0], 0.44)
                self.assertAlmostEqual(graphics[3].bounds[1][1], 0.33)
                self.assertIsInstance(graphics[4], Graphics.IntervalGraphic)
                self.assertEqual(str(graphics[4].uuid), interval_uuid_str)
                self.assertEqual(graphics[4].graphic_id, "interval")
                self.assertAlmostEqual(graphics[4].start, 0.2)
                self.assertAlmostEqual(graphics[4].end, 0.3)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v9_to_v10_line_profile_migration(self):
        # construct v9 data items with regions, make sure they get translated to graphics
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            data_item_uuid = str(uuid.uuid4())
            data_item_dict["uuid"] = data_item_uuid
            data_item_dict["version"] = 9
            data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            data_source_dict["uuid"] = src_uuid_str
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            line_uuid_str = str(uuid.uuid4())
            data_source_dict["regions"] = [
                {"type": "line-region", "uuid": line_uuid_str, "region_id": "line", "label": "LineR", "width": 1.3, "start": (0.2, 0.3), "end": (0.4, 0.5)},
            ]
            data_item_dict["data_sources"] = [data_source_dict]

            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_uuid = str(uuid.uuid4())
            dst_data_item_dict["uuid"] = dst_data_item_uuid
            dst_data_item_dict["version"] = 9
            dst_data_source_dict = dict()
            dst_data_source_uuid = str(uuid.uuid4())
            dst_data_source_dict["uuid"] = dst_data_source_uuid
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            computation_dict = {"type": "computation", "processing_id": "line-profile", "uuid": str(uuid.uuid4())}
            computation_dict["original_expression"] = "line_profile(src.display_data, line_region.vector, line_region.width)"
            variables = list()
            computation_dict["variables"] = variables
            variables.append({"name": "src", "specifier": {"type": "data_item", "uuid": data_item_uuid, "version": 1}, "type": "variable", "uuid": str(uuid.uuid4())})
            variables.append({"name": "line_region", "specifier": {"type": "region", "uuid": line_uuid_str, "version": 1}, "type": "variable", "uuid": str(uuid.uuid4())})
            dst_data_source_dict["computation"] = computation_dict
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]
            dst_data_item_dict["connections"] = [{"source_uuid": dst_data_source_uuid, "target_uuid": line_uuid_str, "type": "interval-list-connection", "uuid": str(uuid.uuid4())}]

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                src_display_item = document_model.get_display_item_for_data_item(document_model.data_items[0])
                dst_display_item = document_model.get_display_item_for_data_item(document_model.data_items[1])
                self.assertEqual(src_display_item.graphics[0], document_model.get_data_item_computation(dst_display_item.data_item).get_input("line_region"))
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v10_to_v11_created_date_migration(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 10
            created_str = "2015-01-22T17:16:12.421290"
            modified_str = "2015-01-22T17:16:12.421291"
            src_data_item_dict["created"] = created_str
            src_data_item_dict["modified"] = modified_str
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(document_model.data_items[0].created.date(), DataItem.DatetimeToStringConverter().convert_back(created_str).date())
                self.assertEqual(document_model.data_items[0].modified.date(), DataItem.DatetimeToStringConverter().convert_back(modified_str).date())

    def test_data_items_v10_to_v11_crop_migration(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 10
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4()), "graphics": [{"type": "rect-graphic", "uuid": crop_uuid_str, "bounds": ((0.6, 0.4), (0.5, 0.5))}]}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]

            dst_data_item_dict = profile_context.data_properties_map.setdefault("C", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 10
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            computation_dict = dict()
            computation_dict["processing_id"] = "crop"
            computation_dict["uuid"] = str(uuid.uuid4())
            variables_list = computation_dict.setdefault("variables", list())
            variables_list.append({"name": "src", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src_uuid_str}})
            variables_list.append({"name": "crop_region", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": crop_uuid_str}})
            dst_data_source_dict["computation"] = computation_dict
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "crop")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("src.cropped_display_xdata"))
                self.assertEqual(len(computation.variables), 1)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src"), document_model.display_items[0].graphics[0])
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v10_to_v11_gaussian_migration(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 10
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4()), "graphics": [{"type": "rect-graphic", "uuid": crop_uuid_str, "bounds": ((0.6, 0.4), (0.5, 0.5))}]}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]

            dst_data_item_dict = profile_context.data_properties_map.setdefault("C", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 10
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            computation_dict = dict()
            computation_dict["processing_id"] = "gaussian-blur"
            computation_dict["uuid"] = str(uuid.uuid4())
            variables_list = computation_dict.setdefault("variables", list())
            variables_list.append({"name": "src", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src_uuid_str}})
            variables_list.append({"name": "crop_region", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": crop_uuid_str}})
            variables_list.append({"name": "sigma", "type": "variable", "uuid": str(uuid.uuid4()), "value": 3.0, "value_type": "real"})
            dst_data_source_dict["computation"] = computation_dict
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 2)
                computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(computation.processing_id, "gaussian-blur")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.gaussian_blur(src.cropped_display_xdata, sigma)"))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src"), document_model.display_items[0].graphics[0])
                data = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v10_to_v11_cross_correlate_migration(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 10
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            crop_uuid_str = str(uuid.uuid4())
            src_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4()), "graphics": [{"type": "rect-graphic", "uuid": crop_uuid_str, "bounds": ((0.6, 0.4), (0.5, 0.5))}]}]
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src_data_item_dict["data_sources"] = [src_data_source_dict]

            src2_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            src2_uuid_str = str(uuid.uuid4())
            src2_data_item_dict["uuid"] = src2_uuid_str
            src2_data_item_dict["version"] = 10
            src2_data_source_dict = dict()
            src2_data_source_dict["uuid"] = str(uuid.uuid4())
            src2_data_source_dict["type"] = "buffered-data-source"
            crop2_uuid_str = str(uuid.uuid4())
            src2_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4()), "graphics": [{"type": "rect-graphic", "uuid": crop2_uuid_str, "bounds": ((0.6, 0.4), (0.5, 0.5))}]}]
            src2_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src2_data_source_dict["data_shape"] = (8, 8)
            src2_data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            src2_data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            src2_data_item_dict["data_sources"] = [src2_data_source_dict]

            dst_data_item_dict = profile_context.data_properties_map.setdefault("C", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 10
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            dst_data_source_dict["dimensional_calibrations"] = []
            dst_data_source_dict["intensity_calibration"] = { "offset": 0.0, "scale": 1.0, "units": "" }
            computation_dict = dict()
            computation_dict["processing_id"] = "cross-correlate"
            computation_dict["uuid"] = str(uuid.uuid4())
            variables_list = computation_dict.setdefault("variables", list())
            variables_list.append({"name": "src1", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src_uuid_str}})
            variables_list.append({"name": "src2", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src2_uuid_str}})
            variables_list.append({"name": "crop_region0", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": crop_uuid_str}})
            variables_list.append({"name": "crop_region1", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": crop2_uuid_str}})
            dst_data_source_dict["computation"] = computation_dict
            dst_data_item_dict["data_sources"] = [dst_data_source_dict]

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(len(document_model.data_items), 3)
                computation = document_model.get_data_item_computation(document_model.data_items[2])
                self.assertEqual(computation.processing_id, "cross-correlate")
                self.assertEqual(computation.expression, Symbolic.xdata_expression("xd.crosscorrelate(src1.cropped_display_xdata, src2.cropped_display_xdata)"))
                self.assertEqual(len(computation.variables), 2)
                self.assertEqual(computation.get_input_data_item("src1"), document_model.data_items[0])
                self.assertEqual(computation.get_input_graphic("src1"), document_model.display_items[0].graphics[0])
                self.assertEqual(computation.get_input_data_item("src2"), document_model.data_items[1])
                self.assertEqual(computation.get_input_graphic("src2"), document_model.display_items[1].graphics[0])
                self.assertEqual(len(computation.variables), 2)
                data1 = numpy.arange(64).reshape((8, 8))
                document_model.data_items[0].set_data(data1)
                data2 = numpy.arange(64).reshape((8, 8))
                document_model.data_items[1].set_data(data2)
                self.assertIsNotNone(DocumentModel.evaluate_data(computation).data)
                self.assertIsNone(computation.error_text)
                for data_item in document_model.data_items:
                    data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                    self.assertEqual(data_item_properties["version"], DataItem.DataItem.writer_version)

    def test_data_items_v11_to_v12_line_profile_migration(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 11
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            graphic_uuid_str = str(uuid.uuid4())
            src_data_item_dict["displays"] = [{"uuid": str(uuid.uuid4()), "graphics": [{"type": "line-profile-graphic", "uuid": graphic_uuid_str, "start": (0, 0), "end": (1, 1)}]}]
            src_data_item_dict["data_source"] = src_data_source_dict

            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 11
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            display_uuid_str = str(uuid.uuid4())
            dst_data_item_dict["displays"] = [{"uuid": display_uuid_str}]
            computation_dict = dict()
            computation_dict["processing_id"] = "line-profile"
            computation_dict["uuid"] = str(uuid.uuid4())
            variables_list = computation_dict.setdefault("variables", list())
            variables_list.append({"name": "src", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src_uuid_str}})
            variables_list.append({"name": "line_region", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": graphic_uuid_str}})
            dst_data_item_dict["computation"] = computation_dict
            connection_dict = {"type": "interval-list-connection", "source_uuid": display_uuid_str, "target_uuid": graphic_uuid_str, "uuid": str(uuid.uuid4())}
            dst_data_item_dict["connections"] = [connection_dict]
            dst_data_item_dict["data_source"] = dst_data_source_dict

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(2, len(document_model.data_items))
                self.assertEqual(1, len(document_model.computations))
                self.assertEqual(1, len(document_model.connections))
                # ensure dependencies are correct
                self.assertEqual(1, len(document_model.get_dependent_data_items(document_model.data_items[0])))
                self.assertEqual(document_model.get_dependent_data_items(document_model.data_items[0])[0], document_model.data_items[1])
                # finally cascade delete
                document_model.remove_data_item(document_model.data_items[0])
                self.assertEqual(0, len(document_model.data_items))
                self.assertEqual(0, len(document_model.computations))
                self.assertEqual(0, len(document_model.connections))

    def test_data_items_v11_to_v12_pick_migration(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 11
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8, 8)
            point_graphic_uuid_str = str(uuid.uuid4())
            src_display_uuid_str = str(uuid.uuid4())
            src_data_item_dict["displays"] = [{"uuid": src_display_uuid_str, "graphics": [{"type": "point-graphic", "uuid": point_graphic_uuid_str, "start": (0, 0), "end": (1, 1)}]}]
            src_data_item_dict["data_source"] = src_data_source_dict

            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 11
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            dst_display_uuid_str = str(uuid.uuid4())
            interval_graphic_uuid_str = str(uuid.uuid4())
            dst_data_item_dict["displays"] = [{"uuid": dst_display_uuid_str, "graphics": [{"type": "interval-graphic", "uuid": interval_graphic_uuid_str, "start": 0, "end": 1}]}]
            computation_dict = dict()
            computation_dict["processing_id"] = "pick-point"
            computation_dict["uuid"] = str(uuid.uuid4())
            variables_list = computation_dict.setdefault("variables", list())
            variables_list.append({"name": "src", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src_uuid_str}})
            variables_list.append({"name": "pick_region", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": point_graphic_uuid_str}})
            dst_data_item_dict["computation"] = computation_dict
            connection_dict = {"type": "property-connection",
                               "source_uuid": src_display_uuid_str, "source_property": "slice_interval",
                               "target_uuid": interval_graphic_uuid_str, "target_property": "interval",
                               "uuid": str(uuid.uuid4())}
            dst_data_item_dict["connections"] = [connection_dict]
            dst_data_item_dict["data_source"] = dst_data_source_dict

            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                # check metadata transferred to data source
                self.assertEqual(2, len(document_model.data_items))
                self.assertEqual(1, len(document_model.computations))
                self.assertEqual(1, len(document_model.connections))
                # ensure dependencies are correct
                self.assertEqual(1, len(document_model.get_dependent_data_items(document_model.data_items[0])))
                self.assertEqual(document_model.get_dependent_data_items(document_model.data_items[0])[0], document_model.data_items[1])
                # finally cascade delete
                document_model.remove_data_item(document_model.data_items[0])
                self.assertEqual(0, len(document_model.data_items))
                self.assertEqual(0, len(document_model.computations))
                self.assertEqual(0, len(document_model.connections))

    def test_data_items_v11_to_v12_computation_reloads_without_duplicating_computation(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 11
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            graphic_uuid_str = str(uuid.uuid4())
            src_data_item_dict["displays"] = [{"uuid": str(uuid.uuid4()), "graphics": [{"type": "line-profile-graphic", "uuid": graphic_uuid_str, "start": (0, 0), "end": (1, 1)}]}]
            src_data_item_dict["data_source"] = src_data_source_dict

            dst_data_item_dict = profile_context.data_properties_map.setdefault("B", dict())
            dst_data_item_dict["uuid"] = str(uuid.uuid4())
            dst_data_item_dict["version"] = 11
            dst_data_source_dict = dict()
            dst_data_source_dict["uuid"] = str(uuid.uuid4())
            dst_data_source_dict["type"] = "buffered-data-source"
            display_uuid_str = str(uuid.uuid4())
            dst_data_item_dict["displays"] = [{"uuid": display_uuid_str}]
            computation_dict = dict()
            computation_dict["processing_id"] = "line-profile"
            computation_dict["uuid"] = str(uuid.uuid4())
            variables_list = computation_dict.setdefault("variables", list())
            variables_list.append({"name": "src", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "data_item", "version": 1, "uuid": src_uuid_str}})
            variables_list.append({"name": "line_region", "type": "variable", "uuid": str(uuid.uuid4()), "specifier": {"type": "region", "version": 1, "uuid": graphic_uuid_str}})
            dst_data_item_dict["computation"] = computation_dict
            connection_dict = {"type": "interval-list-connection", "source_uuid": display_uuid_str, "target_uuid": graphic_uuid_str, "uuid": str(uuid.uuid4())}
            dst_data_item_dict["connections"] = [connection_dict]
            dst_data_item_dict["data_source"] = dst_data_source_dict

            # make sure it reloads twice
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(1, len(document_model.computations))

    def test_data_items_v12_to_v13(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_legacy_project()

            src_data_item_dict = profile_context.data_properties_map.setdefault("A", dict())
            src_uuid_str = str(uuid.uuid4())
            src_data_item_dict["uuid"] = src_uuid_str
            src_data_item_dict["version"] = 12
            src_data_source_dict = dict()
            src_data_source_dict["uuid"] = str(uuid.uuid4())
            src_data_source_dict["type"] = "buffered-data-source"
            src_data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            src_data_source_dict["data_shape"] = (8, 8)
            src_data_source_dict["metadata"] = {"a": "AAA", "description": {"timezone": "America/Los_Angeles"}}
            graphic_uuid_str = str(uuid.uuid4())
            src_data_item_dict["displays"] = [{"uuid": str(uuid.uuid4()), "dimensional_calibration_style": "pixels-center", "display_calibrated_values": True, "y_style": "log", "graphics": [{"type": "line-graphic", "uuid": graphic_uuid_str, "start": (0, 0), "end": (1, 1)}]}]
            src_data_item_dict["data_source"] = src_data_source_dict
            src_data_item_dict.setdefault("description", dict())["title"] = "title"
            src_data_item_dict.setdefault("description", dict())["caption"] = "caption"
            src_data_item_dict["session_id"] = "20170101-120000"
            src_data_item_dict["category"] = "temporary"
            src_data_item_dict["timezone"] = "Europe/Athens"
            src_data_item_dict["timezone_offset"] = "+0300"
            src_data_item_dict["session_metadata"] = {"instrument": "a big screwdriver"}
            src_data_item_dict["data_item_uuids"] = []
            src_data_item_dict["connections"] = []

            # make sure it reloads twice
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                data_item = document_model.data_items[0]
                display_item = document_model.display_items[0]
                data_item_properties = data_item.persistent_storage.get_item_properties(data_item)
                self.assertEqual("title", data_item.title)
                self.assertEqual("caption", data_item.caption)
                self.assertEqual("20170101-120000", data_item.session_id)
                self.assertEqual("temporary", data_item.category)
                self.assertEqual("a big screwdriver", data_item.session_data["instrument"])
                self.assertEqual("a big screwdriver", data_item.session_metadata["instrument"])
                self.assertEqual({"a": "AAA"}, data_item.metadata)
                self.assertNotIn("description", data_item_properties)
                self.assertNotIn("session_metadata", data_item_properties)
                self.assertEqual("Europe/Athens", data_item_properties["timezone"])
                self.assertEqual("+0300", data_item_properties["timezone_offset"])
                self.assertEqual("20170101-120000", data_item_properties["session_id"])
                self.assertEqual("temporary", data_item_properties["category"])
                self.assertNotIn("data_item_uuids", data_item_properties)
                self.assertNotIn("connections", data_item_properties)
                self.assertEqual(document_model.get_display_items_for_data_item(data_item), {display_item})
                self.assertEqual(display_item.data_item, data_item)
                self.assertEqual(display_item.session_id, data_item.session_id)
                self.assertEqual(display_item.calibration_style_id, "pixels-center")
                self.assertEqual(display_item.get_display_property("y_style"), "log")

    def test_migrate_overwrites_old_data(self):
        with create_temp_profile_context() as profile_context:
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            data_item_dict = dict()
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["version"] = 9
            data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            data_source_dict["uuid"] = src_uuid_str
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            file_path = pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension())
            handler = file_handler_factory.make(file_path)
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # read workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                file_path = pathlib.Path(document_model.data_items[0]._test_get_file_path())
            # verify
            handler = profile_context._file_handler_factories[0].make(file_path)
            with contextlib.closing(handler):
                new_data_item_dict = handler.read_properties()
                self.assertEqual(new_data_item_dict["uuid"], data_item_dict["uuid"])
                self.assertEqual(new_data_item_dict["version"], DataItem.DataItem.storage_version)

    # should be separately testing a migration of profile and project
    # @unittest.expectedFailure
    def future_test_migrate_update_library_version(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Data.nsproj"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # read workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
            # verify
            with library_path.open("r") as fp:
                library_properties = json.load(fp)
                self.assertEqual(library_properties["version"], FileStorageSystem.PROJECT_VERSION)

    def test_ignore_migrate_does_not_overwrite_old_data(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            data_item_dict = dict()
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["version"] = 9
            data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            data_source_dict["uuid"] = src_uuid_str
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            file_path = pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension())
            handler = file_handler_factory.make(file_path)
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # read workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
            # verify
            handler = profile_context._file_handler_factories[0].make(file_path)
            with contextlib.closing(handler):
                new_data_item_dict = handler.read_properties()
                self.assertEqual(new_data_item_dict["uuid"], data_item_dict["uuid"])
                self.assertEqual(new_data_item_dict["version"], data_item_dict["version"])

    def test_auto_migrate_copies_old_data_to_new_library(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            data_item_dict = dict()
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["version"] = 9
            data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            data_source_dict["uuid"] = src_uuid_str
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # auto migrate workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 1)
                self.assertEqual(document_model.data_items[0].uuid, uuid.UUID(data_item_dict["uuid"]))
                # double check correct persistent storage context
                document_model.remove_data_item(document_model.data_items[0])

    def test_auto_migrate_only_copies_old_data_to_new_library_once_per_uuid(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            data_item_dict = dict()
            data_item_dict["uuid"] = str(uuid.uuid4())
            data_item_dict["version"] = 9
            data_source_dict = dict()
            src_uuid_str = str(uuid.uuid4())
            data_source_dict["uuid"] = src_uuid_str
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # auto migrate workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 1)
                self.assertEqual(document_model.data_items[0].uuid, uuid.UUID(data_item_dict["uuid"]))

    def test_auto_migrate_migrates_new_data_items(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            src_uuid_str = str(uuid.uuid4())
            data_item_dict = dict()
            data_item_dict["uuid"] = src_uuid_str
            data_item_dict["version"] = 9
            data_source_dict = dict()
            data_source_dict["uuid"] = str(uuid.uuid4())
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # make new library
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                new_data_item_specifier = Persistence.PersistentObjectSpecifier(data_item.uuid)
            # auto migrate workspace
            document_model = profile_context.create_document_model(auto_close=False)
            # this migrate is not allowed since it is already migrated.
            # in the future, maybe there will be a "migrate_data_items" but it doesn't exist yet. it's currently all or nothing.
            # document_model._project.migrate_to_latest()
            with document_model.ref():
                self.assertEqual(2, len(document_model.data_items))
                self.assertEqual(2, len(document_model.display_items))
                data_item_specifier = Persistence.PersistentObjectSpecifier(uuid.UUID(src_uuid_str))
                self.assertIsNotNone(typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(data_item_specifier)))
                self.assertIsNotNone(typing.cast(DataItem.DataItem, document_model.resolve_item_specifier(new_data_item_specifier)))

    def test_auto_migrate_skips_migrated_and_deleted_data_items(self):
        with create_temp_profile_context() as profile_context:
            src_uuid_str = str(uuid.uuid4())
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({"data_item_deletions": [src_uuid_str, str(uuid.uuid4())]}, fp)
            # construct older data
            data_item_dict = dict()
            data_item_dict["uuid"] = src_uuid_str
            data_item_dict["version"] = 9
            data_source_dict = dict()
            data_source_dict["uuid"] = str(uuid.uuid4())
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # auto migrate workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 0)
                self.assertEqual(len(document_model._project.project_storage_system.find_data_items()), 0)

    def test_auto_migrate_does_not_overwrite_newer_items(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            src_uuid_str = str(uuid.uuid4())
            data_item_dict = dict()
            data_item_dict["uuid"] = src_uuid_str
            data_item_dict["version"] = 9
            data_source_dict = dict()
            data_source_dict["uuid"] = str(uuid.uuid4())
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["title"] = "Title9"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # write a newer item with same uuid
            data_item = DataItem.DataItem(numpy.zeros((8,8)), item_uuid=uuid.UUID(src_uuid_str))
            with contextlib.closing(data_item):
                data_item.title = "Title"
                profile = profile_context.create_profile()
                profile.read_profile()
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    storage_handler_attributes = FileStorageSystem.make_storage_handler_attributes(data_item)
                    with contextlib.closing(document_model._project.project_storage_system._make_storage_handler(storage_handler_attributes)) as handler:
                        handler.write_properties(data_item.write_to_dict(), DateTime.utcnow())
                        handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # read the document and migrate
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 1)
                data_items = document_model._project.project_storage_system.find_data_items()
                self.assertEqual(len(data_items), 1)
                for data_item in data_items:
                    data_item.close()
                self.assertEqual("Title", document_model.data_items[0].title)

    # there is no defined migration for data item references
    # @unittest.expectedFailure
    def future_test_auto_migrate_connects_data_references_in_migrated_data(self):
        with create_temp_profile_context() as profile_context:
            src_uuid_str = str(uuid.uuid4())
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({"data_item_references": {"key": src_uuid_str}}, fp)
            # construct older data
            data_item_dict = dict()
            data_item_dict["uuid"] = src_uuid_str
            data_item_dict["version"] = 9
            data_source_dict = dict()
            data_source_dict["uuid"] = str(uuid.uuid4())
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # auto migrate workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 1)
                self.assertEqual(document_model.get_data_item_reference("key").data_item, document_model.data_items[0])

    def test_data_reference_is_reloaded(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.assertEqual(len(document_model.data_items), 0)
                data_item = DataItem.DataItem(numpy.zeros((256, 256)))
                document_model.append_data_item(data_item)
                document_model.setup_channel("key", data_item)
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.assertEqual(document_model.data_items[0], document_model.get_data_item_reference('key').data_item)

    def test_data_item_with_connected_crop_region_should_not_update_modification_when_loading(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                crop_region = Graphics.RectangleGraphic()
                display_item.add_graphic(crop_region)
                data_item_cropped = document_model.get_crop_new(display_item, display_item.data_item, crop_region)
                document_model.recompute_all()
                data_item._set_modified(modified)
                data_item_cropped._set_modified(modified)
                self.assertEqual(document_model.data_items[0].modified, modified)
                self.assertEqual(document_model.data_items[1].modified, modified)
            # make sure it reloads without changing modification
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(document_model.data_items[0].modified, modified)
                self.assertEqual(document_model.data_items[1].modified, modified)
                document_model.recompute_all()  # try recomputing too
                self.assertEqual(document_model.data_items[0].modified, modified)
                self.assertEqual(document_model.data_items[1].modified, modified)

    def test_data_modified_property_is_persistent(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                data_item.data_modified = modified
                document_model.append_data_item(data_item)
            # make sure it reloads without changing modification
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(modified, document_model.data_items[0].data_modified)

    def test_copy_retains_data_modified_property(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                data_item.data_modified = modified
                document_model.append_data_item(data_item)
                data_item_copy = document_model.copy_data_item(data_item)
                self.assertEqual(modified, data_item_copy.data_modified)

    def test_snapshot_retains_data_modified_property(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                data_item.data_modified = modified
                document_model.append_data_item(data_item)
                data_item_copy = document_model.get_display_item_snapshot_new(document_model.get_display_item_for_data_item(data_item)).data_item
                self.assertEqual(modified, data_item_copy.data_modified)

    def test_data_modified_and_modified_are_updated_when_modifying_data(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                data_item.created = modified
                data_item.data_modified = modified
                data_item._set_modified(modified)
                document_model.append_data_item(data_item)
                data_item.set_data(numpy.zeros((16, 16)))
                self.assertEqual(modified, data_item.created)
                self.assertLess(modified, data_item.modified)
                self.assertLess(modified, data_item.data_modified)

    def test_only_modified_are_updated_when_modifying_metadata(self):
        modified = datetime.datetime(year=2000, month=6, day=30, hour=15, minute=2)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                data_item.created = modified
                data_item.data_modified = modified
                data_item._set_modified(modified)
                document_model.append_data_item(data_item)
                data_item.title = "BBB"
                data_item.metadata = {"A": "B"}
                self.assertEqual(modified, data_item.created)
                self.assertLess(modified, data_item.modified)
                self.assertEqual(modified, data_item.data_modified)

    def test_auto_migrate_handles_secondary_storage_types(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({}, fp)
            # construct older data
            src_uuid_str = str(uuid.uuid4())
            data_item_dict = dict()
            data_item_dict["uuid"] = src_uuid_str
            data_item_dict["version"] = 9
            data_source_dict = dict()
            data_source_dict["uuid"] = str(uuid.uuid4())
            data_source_dict["type"] = "buffered-data-source"
            data_source_dict["displays"] = [{"uuid": str(uuid.uuid4())}]
            data_source_dict["data_dtype"] = str(numpy.dtype(numpy.uint32))
            data_source_dict["data_shape"] = (8, 8)
            data_source_dict["dimensional_calibrations"] = [{ "offset": 1.0, "scale": 2.0, "units": "mm" }, { "offset": 1.0, "scale": 2.0, "units": "mm" }]
            data_source_dict["intensity_calibration"] = { "offset": 0.1, "scale": 0.2, "units": "l" }
            data_item_dict["data_sources"] = [data_source_dict]
            file_handler_factory = profile_context._file_handler_factories[-1]  # HDF5
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8,8)), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            # auto migrate workspace
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 1)
            # ensure it imports twice
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model._project.migrate_to_latest()
                self.assertEqual(len(document_model.data_items), 1)

    def test_migrate_using_upgrade_works(self):
        with create_temp_profile_context() as profile_context:
            # construct workspace with old file
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            with library_path.open("w") as fp:
                json.dump({"uuid": str(uuid.uuid4()), "version": 0}, fp)
            profile = profile_context.create_profile()
            project_reference = profile.add_project_folder(profile_context.projects_dir)
            new_project_reference = profile.upgrade(project_reference)
            profile.read_project(new_project_reference)
            self.assertEqual("loaded", new_project_reference.project_state)

    def test_upgrade_keeps_data_items(self) -> None:
        with create_temp_profile_context() as profile_context:
            # construct a library of an earlier release with one data item.
            library_path = profile_context.projects_dir / "Nion Swift Workspace.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data"
            library_path.write_text(json.dumps({"uuid": str(uuid.uuid4()), "version": 0}), "utf-8")
            data_source_dict = {"uuid": str(uuid.uuid4()), "type": "buffered-data-source", "displays": [{"uuid": str(uuid.uuid4())}],
                                "data_dtype": str(numpy.dtype(numpy.uint32)), "data_shape": (8, 8)}
            data_item_dict = {"uuid": str(uuid.uuid4()), "version": 9, "data_sources": [data_source_dict]}
            file_handler_factory = profile_context._file_handler_factories[0]
            handler = file_handler_factory.make(pathlib.Path(data_path, "File").with_suffix(file_handler_factory.get_extension()))
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8, 8), numpy.uint32), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            profile = profile_context.create_profile()
            project_reference = profile.add_project_folder(profile_context.projects_dir)
            new_project_reference = profile.upgrade(project_reference)
            profile.read_project(new_project_reference)
            self.assertEqual(1, len(new_project_reference.document_model.data_items))

    def test_adding_legacy_library_keeps_its_data_files(self) -> None:
        with create_temp_profile_context() as profile_context:
            # construct a library of an earlier release whose data folder holds a data file and a copy of it.
            library_path = profile_context.projects_dir / "Nion Swift Library 13.nslib"
            data_path = profile_context.projects_dir / "Nion Swift Data 13"
            library_path.write_text(json.dumps({"uuid": str(uuid.uuid4()), "version": FileStorageSystem.PROJECT_VERSION_0_14}), "utf-8")
            data_item_dict = {"type": "data-item", "uuid": str(uuid.uuid4()), "version": DataItem.DataItem.writer_version}
            file_handler_factory = profile_context._file_handler_factories[0]
            file_path = (data_path / "File").with_suffix(file_handler_factory.get_extension())
            handler = file_handler_factory.make(file_path)
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8, 8), numpy.uint32), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            copy_file_path = file_path.with_name(file_path.stem + " copy" + file_path.suffix)
            shutil.copyfile(file_path, copy_file_path)
            profile = profile_context.create_profile()
            profile.add_project_folder(profile_context.projects_dir)
            self.assertTrue(file_path.exists())
            self.assertTrue(copy_file_path.exists())

    def test_opening_project_needing_upgrade_keeps_its_data_files(self) -> None:
        with create_temp_profile_context() as profile_context:
            # construct a project of an earlier release whose data folder holds a data file and a copy of it.
            project_path = profile_context.projects_dir / "Earlier.nsproj"
            data_path = profile_context.projects_dir / "Earlier Data"
            project_path.write_text(json.dumps({"uuid": str(uuid.uuid4()), "version": FileStorageSystem.PROJECT_VERSION_0_14}), "utf-8")
            data_item_dict = {"type": "data-item", "uuid": str(uuid.uuid4()), "version": DataItem.DataItem.writer_version}
            file_handler_factory = profile_context._file_handler_factories[0]
            file_path = (data_path / "File").with_suffix(file_handler_factory.get_extension())
            handler = file_handler_factory.make(file_path)
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8, 8), numpy.uint32), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            copy_file_path = file_path.with_name(file_path.stem + " copy" + file_path.suffix)
            shutil.copyfile(file_path, copy_file_path)
            profile = profile_context.create_profile()
            profile.open_project(project_path)
            self.assertTrue(file_path.exists())
            self.assertTrue(copy_file_path.exists())

    def test_loading_project_needing_upgrade_keeps_its_data_files(self) -> None:
        with create_temp_profile_context() as profile_context:
            # construct a project of an earlier release whose data folder holds a data file and a copy of it.
            project_path = profile_context.projects_dir / "Earlier.nsproj"
            data_path = profile_context.projects_dir / "Earlier Data"
            project_path.write_text(json.dumps({"uuid": str(uuid.uuid4()), "version": FileStorageSystem.PROJECT_VERSION_0_14}), "utf-8")
            data_item_dict = {"type": "data-item", "uuid": str(uuid.uuid4()), "version": DataItem.DataItem.writer_version}
            file_handler_factory = profile_context._file_handler_factories[0]
            file_path = (data_path / "File").with_suffix(file_handler_factory.get_extension())
            handler = file_handler_factory.make(file_path)
            with contextlib.closing(handler):
                handler.write_properties(data_item_dict, DateTime.utcnow())
                handler.write_data(numpy.zeros((8, 8), numpy.uint32), DataAndMetadata.DataDescriptor(False, 0, 2), DateTime.utcnow())
            copy_file_path = file_path.with_name(file_path.stem + " copy" + file_path.suffix)
            shutil.copyfile(file_path, copy_file_path)
            # load the project, as the application does at startup when it is the last project.
            profile = profile_context.create_profile()
            project_reference = profile.open_project(project_path)
            profile.read_project(project_reference)
            self.assertTrue(file_path.exists())
            self.assertTrue(copy_file_path.exists())

    def test_writing_properties_with_numpy_float32_succeeds(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_item.display_data_channels[0].display_limits = (numpy.float32(1.0), numpy.float32(1.0))

    def test_data_structure_reloads_basic_value_types(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_structure = document_model.create_data_structure(structure_type="nada")
                data_structure.set_property_value("title", "Title")
                data_structure.set_property_value("width", 8.5)
                document_model.append_data_structure(data_structure)
                data_structure.set_property_value("interval", (0.5, 0.2))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.data_structures), 1)
                self.assertEqual(document_model.data_structures[0].get_property_value("title"), "Title")
                self.assertEqual(document_model.data_structures[0].get_property_value("width"), 8.5)
                self.assertEqual(document_model.data_structures[0].get_property_value("interval"), (0.5, 0.2))
                self.assertEqual(document_model.data_structures[0].structure_type, "nada")

    def test_attached_data_structure_reconnects_after_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((2, 2)))
                document_model.append_data_item(data_item)
                data_structure = document_model.create_data_structure()
                data_structure.set_property_value("title", "Title")
                document_model.append_data_structure(data_structure)
                document_model.attach_data_structure(data_structure, data_item)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.data_structures), 1)
                self.assertEqual(document_model.data_structures[0].source, document_model.data_items[0])
                document_model.remove_data_item(document_model.data_items[0])
                self.assertEqual(len(document_model.data_structures), 0)

    def test_connected_data_structure_reconnects_after_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(data_item)
                data_struct1 = document_model.create_data_structure()
                data_struct2 = document_model.create_data_structure()
                data_struct1.set_property_value("title", "t1")
                data_struct2.set_property_value("title", "t2")
                document_model.append_data_structure(data_struct1)
                document_model.append_data_structure(data_struct2)
                connection = Connection.PropertyConnection(data_struct1, "title", data_struct2, "title", parent=data_item)
                document_model.append_connection(connection)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_struct1 = document_model.data_structures[0]
                data_struct2 = document_model.data_structures[1]
                data_struct1.set_property_value("title", "T1")
                self.assertEqual("T1", data_struct1.get_property_value("title"))
                self.assertEqual("T1", data_struct2.get_property_value("title"))
                data_struct2.set_property_value("title", "T2")
                self.assertEqual("T2", data_struct1.get_property_value("title"))
                self.assertEqual("T2", data_struct2.get_property_value("title"))

    def test_data_structure_references_reconnect_after_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(data_item)
                data_struct = document_model.create_data_structure()
                data_struct.set_referenced_object("master", data_item)
                document_model.append_data_structure(data_struct)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(document_model.data_items[0], document_model.data_structures[0].get_referenced_object("master"))

    def test_data_structure_reloads_after_computation(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(data_item)
                data_struct = document_model.create_data_structure()
                data_struct.set_referenced_object("master", data_item)
                document_model.append_data_structure(data_struct)
                computation = document_model.create_computation(Symbolic.xdata_expression("-a.xdata"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                computed_data_item = DataItem.DataItem()
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(2, len(document_model.data_items))
                self.assertEqual(1, len(document_model.data_structures))
                self.assertEqual(1, len(document_model.computations))

    def test_data_item_sources_reconnect_after_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item1 = DataItem.DataItem(numpy.zeros((2, 2)))
                data_item2 = DataItem.DataItem(numpy.zeros((2, 2)))
                data_item3 = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(data_item1)
                document_model.append_data_item(data_item2)
                document_model.append_data_item(data_item3)
                data_item1.source = data_item2
                data_item3.source = data_item2
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(3, len(document_model.data_items))
                document_model.remove_data_item(document_model.data_items[1])
                self.assertEqual(0, len(document_model.data_items))

    def test_computation_reconnects_after_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((2, 2), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                computation = document_model.create_computation(Symbolic.xdata_expression("-a.xdata"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                computed_data_item = DataItem.DataItem(data.copy())
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
                document_model.recompute_all()
                assert numpy.array_equal(-document_model.data_items[0].data, document_model.data_items[1].data)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertIsNotNone(read_computation)
                with document_model.data_items[0].data_ref() as data_ref:
                    data_ref.data += 1.5
                document_model.recompute_all()
                assert numpy.array_equal(-document_model.data_items[0].data, document_model.data_items[1].data)

    def test_computation_does_not_recompute_on_reload(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((2, 2), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                computation = document_model.create_computation(Symbolic.xdata_expression("-a.xdata"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                computed_data_item = DataItem.DataItem(data.copy())
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
                document_model.recompute_all()
                assert numpy.array_equal(-document_model.data_items[0].data, document_model.data_items[1].data)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                changed_ref = [False]
                def changed():
                    changed_ref[0] = True
                changed_event_listener = document_model.data_items[1].data_item_changed_event.listen(changed)
                with contextlib.closing(changed_event_listener):
                    document_model.recompute_all()
                    assert numpy.array_equal(-document_model.data_items[0].data, document_model.data_items[1].data)
                    self.assertFalse(changed_ref[0])

    def test_computation_with_optional_none_parameters_reloads(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((2, 2), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                computation = document_model.create_computation(Symbolic.xdata_expression("xd.column(a.xdata.data_shape)"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                computed_data_item = DataItem.DataItem(data.copy())
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
                document_model.recompute_all()
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_computation = document_model.get_data_item_computation(document_model.data_items[1])
                with document_model.data_items[0].data_ref() as data_ref:
                    data_ref.data += 1.5
                document_model.recompute_all()

    def test_computation_slice_reloads(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((8, 4, 4), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                computation = document_model.create_computation(Symbolic.xdata_expression("a.xdata[2:4, :, :] + a.xdata[5]"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                computed_data_item = DataItem.DataItem(data.copy())
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
                document_model.recompute_all()
                data_shape = computed_data_item.data_shape
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                computed_data_item = document_model.data_items[1]
                with document_model.data_items[0].data_ref() as data_ref:
                    data_ref.data += 1.5
                document_model.recompute_all()
                self.assertEqual(data_shape, computed_data_item.data_shape)

    def test_computation_pick_and_display_interval_reloads(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((8, 4, 100), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_pick_new(display_item, display_item.data_item)
                document_model.recompute_all()
                # check assumptions
                self.assertEqual((0.05, 0.15), document_model.get_display_item_for_data_item(document_model.data_items[0]).display_data_channels[0].slice_interval)
                self.assertEqual((0.05, 0.15), document_model.get_display_item_for_data_item(document_model.data_items[1]).graphics[0].interval)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                # check initial assumptions
                self.assertEqual(len(document_model.data_items), 2)
                self.assertEqual((0.05, 0.15), document_model.get_display_item_for_data_item(document_model.data_items[0]).display_data_channels[0].slice_interval)
                self.assertEqual((0.05, 0.15), document_model.get_display_item_for_data_item(document_model.data_items[1]).graphics[0].interval)
                # check still connected
                document_model.get_display_item_for_data_item(document_model.data_items[0]).display_data_channels[0].slice_interval = (0.3, 0.5)
                self.assertEqual((0.3, 0.5), document_model.get_display_item_for_data_item(document_model.data_items[0]).display_data_channels[0].slice_interval)
                self.assertEqual((0.3, 0.5), document_model.get_display_item_for_data_item(document_model.data_items[1]).graphics[0].interval)
                # check still connected, both directions
                document_model.get_display_item_for_data_item(document_model.data_items[1]).graphics[0].interval = (0.4, 0.6)
                self.assertEqual((0.4, 0.6), document_model.get_display_item_for_data_item(document_model.data_items[0]).display_data_channels[0].slice_interval)
                self.assertEqual((0.4, 0.6), document_model.get_display_item_for_data_item(document_model.data_items[1]).graphics[0].interval)

    def test_computation_corrupt_variable_reloads(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((8, 4, 4), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                computation = document_model.create_computation(Symbolic.xdata_expression("a.xdata"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                x = computation.create_variable("x")  # value is intentionally None
                computed_data_item = DataItem.DataItem(data.copy())
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
                x.value_type = Symbolic.ComputationVariableType.INTEGRAL
                x.value = 6
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_computation = document_model.get_data_item_computation(document_model.data_items[1])
                self.assertEqual(read_computation.variables[1].name, "x")
                self.assertEqual(read_computation.variables[1].value, 6)

    def test_computation_missing_variable_reloads(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data = numpy.ones((8, 4, 4), numpy.double)
                data_item = DataItem.DataItem(data)
                document_model.append_data_item(data_item)
                computation = document_model.create_computation(Symbolic.xdata_expression("a.xdata + x + y"))
                computation.create_input_item("a", Symbolic.make_item(data_item))
                computation.create_variable("x", value_type="integral", value=3)
                computation.create_variable("y", value_type="integral", value=4)
                computed_data_item = DataItem.DataItem(data.copy())
                document_model.append_data_item(computed_data_item)
                document_model.set_data_item_computation(computed_data_item, computation)
            del profile_context.project_properties["computations"][0]["variables"][0]
            profile_context.project_properties["computations"][0]["variables"][0]["uuid"] = str(uuid.uuid4())
            with profile_context.create_document_model(auto_close=False).ref():
                pass

    computation1_eval_count = 0

    class Computation1:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src, **kwargs):
            TestStorageClass.computation1_eval_count += 1
            self.__xdata = -src.xdata

        def commit(self):
            dst = self.computation.get_result("dst")
            dst.xdata = self.__xdata

    def test_library_computation_reconnects_after_reload(self):
        TestStorageClass.computation1_eval_count = 0
        Symbolic.register_computation_type("computation1", self.Computation1)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((2, 2)))
                document_model.append_data_item(data_item)
                dst_data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(dst_data_item)
                computation = document_model.create_computation()
                computation.processing_id = "computation1"
                computation.create_input_item("src", Symbolic.make_item(data_item))
                computation.create_output_item("dst", Symbolic.make_item(dst_data_item))
                document_model.append_computation(computation)
                document_model.recompute_all()
                assert numpy.array_equal(-document_model.data_items[0].data, document_model.data_items[1].data)
                self.assertEqual(len(document_model.computations), 1)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.computations), 1)
                document_model.data_items[0].set_data(numpy.random.randn(3, 3))
                document_model.recompute_all()
                self.assertEqual(document_model.data_items[0].data.shape, (3, 3))
                self.assertTrue(numpy.array_equal(-document_model.data_items[0].data, document_model.data_items[1].data))

    def test_library_computation_listens_to_changes_after_reload(self):
        TestStorageClass.computation1_eval_count = 0
        Symbolic.register_computation_type("computation1", self.Computation1)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((2, 2)))
                document_model.append_data_item(data_item)
                dst_data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(dst_data_item)
                computation = document_model.create_computation()
                computation.processing_id = "computation1"
                computation.create_input_item("src", Symbolic.make_item(data_item))
                computation.create_output_item("dst", Symbolic.make_item(dst_data_item))
                document_model.append_computation(computation)
                document_model.recompute_all()
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                dst_data_item = document_model.data_items[1]
                self.assertEqual(len(document_model.data_items), 2)
                self.assertEqual(document_model.get_dependent_data_items(data_item)[0], dst_data_item)
                new_data_item = DataItem.DataItem(numpy.ones((2, 2)))
                document_model.append_data_item(new_data_item)
                document_model.computations[0].set_input_item("src", Symbolic.make_item(new_data_item))
                self.assertEqual(document_model.get_dependent_data_items(new_data_item)[0], dst_data_item)

    def test_library_computation_does_not_evaluate_with_missing_inputs(self):
        TestStorageClass.computation1_eval_count = 0
        Symbolic.register_computation_type("computation1", self.Computation1)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((2, 2)))
                document_model.append_data_item(data_item)
                dst_data_item = DataItem.DataItem(numpy.zeros((2, 2)))
                document_model.append_data_item(dst_data_item)
                computation = document_model.create_computation()
                computation.processing_id = "computation1"
                computation.create_input_item("src", Symbolic.make_item(data_item))
                computation.create_output_item("dst", Symbolic.make_item(dst_data_item))
                document_model.append_computation(computation)
                document_model.recompute_all()
            profile_context.project_properties["computations"][0]["variables"][0]["specifier"]["uuid"] = str(uuid.uuid4())
            self.computation1_eval_count = 0
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.data_items[0].set_data(numpy.random.randn(3, 3))
                document_model.recompute_all()
                self.assertEqual(self.computation1_eval_count, 0)

    class AddN:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src_list, **kwargs):
            if len(set(src.display_xdata.data_shape for src in src_list)) == 1:
                self.__new_data = numpy.sum([src.display_xdata.data for src in src_list], axis=0)
            else:
                self.__new_data = None

        def commit(self):
            if self.__new_data is not None:
                self.computation.set_referenced_data("dst", self.__new_data)
            else:
                self.computation.clear_referenced_data("dst")

    def test_library_computation_with_list_input_reloads(self):
        Symbolic.register_computation_type("add_n", self.AddN)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self._test_setup.app._set_document_model(document_model)  # required to allow API to find document model
                data_item1 = DataItem.DataItem(numpy.full((2, 2), 1))
                document_model.append_data_item(data_item1)
                display_item1 = document_model.get_display_item_for_data_item(data_item1)
                data_item2 = DataItem.DataItem(numpy.full((2, 2), 2))
                document_model.append_data_item(data_item2)
                display_item2 = document_model.get_display_item_for_data_item(data_item2)
                computation = document_model.create_computation()
                items = Symbolic.make_item_list([display_item1.display_data_channel, display_item2.display_data_channel], type="display_xdata")
                computation.create_input_item("src_list", items)
                computation.processing_id = "add_n"
                document_model.append_computation(computation)
                document_model.recompute_all()
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.data_items[0].set_data(numpy.full((2, 2), 3))
                document_model.recompute_all()
                self.assertTrue(numpy.array_equal(document_model.data_items[2].data, numpy.full((2, 2), 5)))

    class NGraphics:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src, value, **kwargs):
            self.__value = value

        def commit(self):
            graphics = self.computation.get_result("graphics")
            src = self.computation.get_input("src")
            while len(graphics) < self.__value:
                graphic = src.add_point_region(0.5, 0.5)
                graphics.append(graphic)
            while len(graphics) > self.__value:
                src.remove_region(graphics.pop())
            self.computation.set_result("graphics", graphics)

    def test_new_computation_with_list_result_reloads(self):
        Symbolic.register_computation_type("n_graphics", self.NGraphics)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((2, 2), int))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                computation = document_model.create_computation()
                computation.create_input_item("src", Symbolic.make_item(data_item))
                value = computation.create_variable("value", "integral", 3)
                computation.create_output_item("graphics", Symbolic.make_item_list([]))
                computation.processing_id = "n_graphics"
                document_model.append_computation(computation)
                document_model.recompute_all()
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.recompute_all()


    def test_library_computation_with_list_input_with_missing_reloads_and_library_remove_data_item_still_functions(self):
        Symbolic.register_computation_type("add_n", self.AddN)
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self._test_setup.app._set_document_model(document_model)  # required to allow API to find document model
                data_item1 = DataItem.DataItem(numpy.full((2, 2), 1))
                document_model.append_data_item(data_item1)
                display_item1 = document_model.get_display_item_for_data_item(data_item1)
                data_item2 = DataItem.DataItem(numpy.full((2, 2), 2))
                document_model.append_data_item(data_item2)
                display_item2 = document_model.get_display_item_for_data_item(data_item2)
                computation = document_model.create_computation()
                items = Symbolic.make_item_list([display_item1.display_data_channel, display_item2.display_data_channel], type="display_xdata")
                computation.create_input_item("src_list", items)
                computation.processing_id = "add_n"
                document_model.append_computation(computation)
                document_model.recompute_all()
            profile_context.project_properties["computations"][0]["variables"][0]["object_specifiers"][0]["uuid"] = str(uuid.uuid4())
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.remove_data_item(document_model.data_items[0])

    def test_data_item_with_corrupt_created_still_loads(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                src_data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(src_data_item)
            profile_context.data_properties_map[str(src_data_item.uuid)]["created"] = "todaytodaytodaytodaytoday0"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                # for corrupt/missing created dates, a new one matching todays date should be assigned
                self.assertIsNotNone(document_model.data_items[0].created)
                self.assertEqual(document_model.data_items[0].created.date(), DateTime.utcnow().date())

    def test_loading_library_with_two_copies_of_same_uuid_ignores_second_copy(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                file_path = data_item._test_get_file_path()
            file_path_base, file_path_ext = os.path.splitext(file_path)
            shutil.copyfile(file_path, file_path_base + "_" + file_path_ext)
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(len(document_model.data_items), 1)

    def test_loading_duplicate_hdf5_files_keeps_one_whose_move_is_refused(self):
        item_data = numpy.random.default_rng(56).random((5, 6, 7)).astype(numpy.float32)
        copy_data = item_data + 100.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(item_data, metadata={"source": "item"}))
                document_model.append_data_item(data_item)
                data_item.title = "item"
                item_file_path = pathlib.Path(data_item._test_get_file_path())
            # make an older copy of the item's file holding other properties and data.
            copy_file_path = item_file_path.with_name(item_file_path.stem + " copy.h5")
            shutil.copyfile(item_file_path, copy_file_path)
            with h5py.File(copy_file_path, "r+") as f:
                dataset = f["data"]
                dataset[...] = copy_data
                properties = json.loads(dataset.attrs["properties"])
                properties["title"] = "copy"
                properties["metadata"] = {"source": "copy"}
                properties["modified"] = (datetime.datetime.fromisoformat(properties["modified"]) - datetime.timedelta(days=1)).isoformat()
                dataset.attrs["properties"] = json.dumps(properties)
            # the load's move of the older copy is refused. Windows refuses to move a file which is open, and macOS and
            # Linux refuse to move a file out of a read-only folder, but not an open one.
            with contextlib.ExitStack() as exit_stack:
                if sys.platform == "win32":
                    exit_stack.enter_context(open(copy_file_path, "rb"))
                else:
                    item_file_path.parent.chmod(0o555)
                    exit_stack.callback(item_file_path.parent.chmod, 0o755)
                for _ in range(2):
                    document_model = profile_context.create_document_model(auto_close=False)
                    with document_model.ref():
                        self.assertEqual(1, len(document_model.data_items))
                        data_item = document_model.data_items[0]
                        self.assertEqual("item", data_item.title)
                        self.assertEqual({"source": "item"}, data_item.metadata)
                        self.assertTrue(numpy.array_equal(item_data, data_item.data))
                        self.assertEqual(item_file_path, pathlib.Path(data_item._test_get_file_path()))
                        data_file_paths = {file_path for file_path in data_folder.rglob("*") if file_path.is_file()}
                        self.assertEqual({item_file_path, copy_file_path}, data_file_paths)

    def test_loading_duplicate_data_file_moves_it_beside_data_folder(self) -> None:
        with create_temp_profile_context() as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((8, 8), numpy.uint32)))
                item_file_path = pathlib.Path(document_model.data_items[0]._test_get_file_path())
            # copy the item's file in the data folder, as a user might in a file manager.
            copy_file_path = item_file_path.with_name(item_file_path.stem + " copy" + item_file_path.suffix)
            shutil.copyfile(item_file_path, copy_file_path)
            copy_bytes = copy_file_path.read_bytes()
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))
            moved_file_path = profile_context.projects_dir / "Project Data Duplicates" / copy_file_path.relative_to(data_folder)
            self.assertFalse(copy_file_path.exists())
            self.assertEqual(copy_bytes, moved_file_path.read_bytes())

    def test_loading_second_duplicate_of_same_name_keeps_both(self) -> None:
        with create_temp_profile_context() as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((8, 8), numpy.uint32)))
                item_file_path = pathlib.Path(document_model.data_items[0]._test_get_file_path())
            # copy the item's file twice under the same name, with a load after each copy.
            copy_file_path = item_file_path.with_name(item_file_path.stem + " copy" + item_file_path.suffix)
            for _ in range(2):
                shutil.copyfile(item_file_path, copy_file_path)
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual(1, len(document_model.data_items))
            moved_file_path = profile_context.projects_dir / "Project Data Duplicates" / copy_file_path.relative_to(data_folder)
            second_moved_file_path = moved_file_path.with_name(copy_file_path.stem + " 2" + copy_file_path.suffix)
            self.assertEqual({moved_file_path, second_moved_file_path}, {file_path for file_path in moved_file_path.parent.iterdir()})

    def test_loading_two_hdf5_files_for_one_data_item_takes_properties_and_data_from_newer_copy(self):
        item_data = numpy.random.default_rng(51).random((5, 6, 7)).astype(numpy.float32)
        copy_data = item_data + 100.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(item_data, metadata={"source": "item"}))
                document_model.append_data_item(data_item)
                data_item.title = "item"
                item_file_path = pathlib.Path(data_item._test_get_file_path())
            # make a newer copy of the item's file holding other properties and data.
            copy_file_path = item_file_path.with_name(item_file_path.stem + " copy.h5")
            shutil.copyfile(item_file_path, copy_file_path)
            with h5py.File(copy_file_path, "r+") as f:
                dataset = f["data"]
                dataset[...] = copy_data
                properties = json.loads(dataset.attrs["properties"])
                properties["title"] = "copy"
                properties["metadata"] = {"source": "copy"}
                properties["modified"] = (datetime.datetime.fromisoformat(properties["modified"]) + datetime.timedelta(days=1)).isoformat()
                dataset.attrs["properties"] = json.dumps(properties)
            for _ in range(2):
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual(1, len(document_model.data_items))
                    data_item = document_model.data_items[0]
                    self.assertEqual("copy", data_item.title)
                    self.assertEqual({"source": "copy"}, data_item.metadata)
                    self.assertTrue(numpy.array_equal(copy_data, data_item.data))
                    self.assertEqual(copy_file_path, pathlib.Path(data_item._test_get_file_path()))
                    data_file_paths = {file_path for file_path in data_folder.rglob("*") if file_path.is_file()}
                    self.assertEqual({copy_file_path}, data_file_paths)

    def test_loading_ndata_and_hdf5_files_for_one_data_item_takes_properties_and_data_from_newer_hdf5_file(self):
        small_data = numpy.random.default_rng(52).random((3, 5)).astype(numpy.float32)
        large_data = numpy.random.default_rng(53).random((6, 5, 7)).astype(numpy.float32)
        # the small data is stored in ndata and the large data in HDF5.
        with create_temp_profile_context(large_format_size=256) as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(small_data, metadata={"source": "ndata"}))
                document_model.append_data_item(data_item)
                data_item.title = "ndata"
                ndata_file_path = pathlib.Path(data_item._test_get_file_path())
                self.assertEqual(".ndata", ndata_file_path.suffix)
            # keep the ndata file, then grow the item into an HDF5 file and put the ndata file back beside it.
            saved_ndata_file_path = profile_context.workspace_dir / "saved.ndata"
            shutil.copyfile(ndata_file_path, saved_ndata_file_path)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                data_item.set_data_and_metadata(DataAndMetadata.new_data_and_metadata(large_data, metadata={"source": "h5"}))
                data_item.title = "h5"
                h5_file_path = pathlib.Path(data_item._test_get_file_path())
                self.assertEqual(".h5", h5_file_path.suffix)
            self.assertFalse(ndata_file_path.exists())
            shutil.copyfile(saved_ndata_file_path, ndata_file_path)
            for _ in range(2):
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual(1, len(document_model.data_items))
                    data_item = document_model.data_items[0]
                    self.assertEqual("h5", data_item.title)
                    self.assertEqual({"source": "h5"}, data_item.metadata)
                    self.assertEqual(large_data.shape, data_item.dimensional_shape)
                    self.assertTrue(numpy.array_equal(large_data, data_item.data))
                    data_file_paths = {file_path for file_path in data_folder.rglob("*") if file_path.is_file()}
                    self.assertEqual({h5_file_path}, data_file_paths)

    def test_loading_identical_copy_of_data_item_file_keeps_file_named_for_data_item(self):
        item_data = numpy.random.default_rng(54).random((5, 6, 7)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(item_data, metadata={"source": "item"}))
                document_model.append_data_item(data_item)
                data_item.title = "item"
                item_file_path = pathlib.Path(data_item._test_get_file_path())
            # the copy's path sorts before the item's file path, so only the name decides between them.
            copy_file_path = item_file_path.with_name(item_file_path.stem + " copy.h5")
            self.assertLess(str(copy_file_path), str(item_file_path))
            shutil.copyfile(item_file_path, copy_file_path)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))
                data_item = document_model.data_items[0]
                self.assertEqual("item", data_item.title)
                self.assertTrue(numpy.array_equal(item_data, data_item.data))
                self.assertEqual(item_file_path, pathlib.Path(data_item._test_get_file_path()))
                data_file_paths = {file_path for file_path in data_folder.rglob("*") if file_path.is_file()}
                self.assertEqual({item_file_path}, data_file_paths)

    def test_load_prefers_file_of_higher_generation(self):
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
            # a second file of the data item, of generation 1.
            replacement_file_path = file_path.with_name(file_path.stem + "-1.h5")
            shutil.copyfile(file_path, replacement_file_path)
            with contextlib.closing(HDF5Handler.HDF5Handler(replacement_file_path, HDF5Handler.HDF5HandlerFactory())) as handler:
                properties = handler.read_properties()
                handler.write_data(numpy.zeros((5, 7)), DataAndMetadata.DataDescriptor(False, 0, 2), datetime.datetime.now())
                handler.write_properties(properties | {"generation": 1}, datetime.datetime.now())
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(numpy.zeros((5, 7)), document_model.data_items[0].data))
            self.assertFalse(file_path.exists())

    def test_load_deletes_file_of_interrupted_write(self):
        # a file of the other type which an interrupted write left marked incomplete. a large format size of 0 stores
        # the data in HDF5, and one of 1000 bytes stores it in ndata.
        leftover_factories: tuple[tuple[int, StorageHandler.StorageHandlerFactoryLike], ...] = ((0, NDataHandler.NDataHandlerFactory()), (1000, HDF5Handler.HDF5HandlerFactory()))
        for large_format_size, leftover_factory in leftover_factories:
            with self.subTest(extension=leftover_factory.get_extension()):
                with create_temp_profile_context(large_format_size=large_format_size) as profile_context:
                    document_model = profile_context.create_document_model(auto_close=False)
                    with document_model.ref():
                        data_item = DataItem.DataItem(numpy.ones((5, 7)))
                        document_model.append_data_item(data_item)
                        file_path = pathlib.Path(data_item._test_get_file_path())
                    leftover_file_path = file_path.with_suffix(leftover_factory.get_extension())
                    with contextlib.closing(leftover_factory.make(leftover_file_path)) as leftover_handler:
                        leftover_handler.write_data(numpy.zeros((5, 7)), DataAndMetadata.DataDescriptor(False, 0, 2), datetime.datetime.now())
                    document_model = profile_context.create_document_model(auto_close=False)
                    with document_model.ref():
                        self.assertTrue(numpy.array_equal(numpy.ones((5, 7)), document_model.data_items[0].data))
                    self.assertFalse(leftover_file_path.exists())

    def test_load_keeps_hdf5_file_of_another_program(self):
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((5, 7)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
            # an HDF5 file which another program wrote into the data folder.
            other_file_path = file_path.with_name("other.h5")
            with h5py.File(other_file_path, "w") as f:
                f.create_dataset("values", data=numpy.zeros((3,)))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))
            self.assertTrue(other_file_path.exists())

    def test_close_retries_refused_delete(self):
        large_data = numpy.random.default_rng(56).random((20, 20))
        # a large format size of 1000 bytes stores the 4x4 data in ndata and the 20x20 data in HDF5.
        with create_temp_profile_context(large_format_size=1000) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                ndata_file_path = pathlib.Path(data_item._test_get_file_path())
                # another reader in this process holds the ndata file, so its delete is refused and retried later.
                StorageHandler.note_data_file_opened(ndata_file_path)
                try:
                    data_item.set_data(large_data)
                finally:
                    StorageHandler.note_data_file_closed(ndata_file_path)
                hdf5_file_path = pathlib.Path(data_item._test_get_file_path())
            self.assertEqual({hdf5_file_path}, set(ndata_file_path.parent.iterdir()))

    def test_failed_type_change_keeps_old_file(self):
        # data whose read fails, as data on a drive which goes away does.
        class FailingData:
            shape = (20, 20)
            dtype = numpy.dtype(numpy.float64)
            ndim = 2

            def __array__(self, dtype: numpy.typing.DTypeLike | None = None, copy: bool | None = None) -> numpy.typing.NDArray[typing.Any]:
                raise OSError("read failed")

        # a large format size of 1000 bytes stores the 4x4 data in ndata and the 20x20 data in HDF5.
        with create_temp_profile_context(large_format_size=1000) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
                with self.assertRaises(OSError):
                    data_item.set_data(typing.cast(numpy.typing.NDArray[typing.Any], FailingData()))
                self.assertEqual([file_path], list(file_path.parent.iterdir()))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(numpy.ones((4, 4)), document_model.data_items[0].data))

    def test_storage_type_change_beside_held_file(self):
        rng = numpy.random.default_rng(57)
        first_large_data = rng.random((20, 20))
        second_large_data = rng.random((20, 20))
        # a large format size of 1000 bytes stores the 4x4 data in ndata and the 20x20 data in HDF5.
        with create_temp_profile_context(large_format_size=1000) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                data_item.set_data(first_large_data)
                hdf5_file_path = pathlib.Path(data_item._test_get_file_path())
                # another reader in this process holds the first HDF5 file, so it stays while the data goes back to
                # ndata and then to HDF5 again.
                StorageHandler.note_data_file_opened(hdf5_file_path)
                try:
                    data_item.set_data(numpy.ones((4, 4)))
                    data_item.set_data(second_large_data)
                finally:
                    StorageHandler.note_data_file_closed(hdf5_file_path)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(second_large_data, document_model.data_items[0].data))

    def test_generation_increases_after_reload(self):
        large_data = numpy.random.default_rng(60).random((20, 20))
        # a large format size of 1000 bytes stores the 4x4 data in ndata and the 20x20 data in HDF5.
        with create_temp_profile_context(large_format_size=1000) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                data_item.set_data(large_data)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                data_item.set_data(numpy.ones((4, 4)))
                file_path = pathlib.Path(data_item._test_get_file_path())
            with contextlib.closing(NDataHandler.NDataHandler(file_path)) as handler:
                self.assertEqual(2, handler.read_properties()["generation"])

    def test_undo_remove_keeps_generation(self):
        large_data = numpy.random.default_rng(61).random((20, 20))
        # a large format size of 1000 bytes stores the 4x4 data in ndata and the 20x20 data in HDF5.
        with create_temp_profile_context(large_format_size=1000) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                data_item.set_data(large_data)
                undelete_log = document_model.remove_data_item_with_log(data_item)
                document_model.undelete_all(undelete_log)
                undelete_log.close()
                data_item = document_model.data_items[0]
                data_item.set_data(numpy.ones((4, 4)))
                file_path = pathlib.Path(data_item._test_get_file_path())
            with contextlib.closing(NDataHandler.NDataHandler(file_path)) as handler:
                self.assertEqual(2, handler.read_properties()["generation"])

    def test_reshape_from_own_hdf5_data(self):
        item_data = numpy.random.default_rng(58).random((5, 7))
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(item_data))
            # after a reload, the data item reads its data from its file.
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = document_model.data_items[0]
                data_item.set_data(data_item.data.astype(numpy.float32))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(item_data.astype(numpy.float32), document_model.data_items[0].data))

    def test_failed_reshape_keeps_old_file(self):
        # data whose read fails, as data on a drive which goes away does.
        class FailingData:
            shape = (6, 9)
            dtype = numpy.dtype(numpy.float64)
            ndim = 2

            def __array__(self, dtype: numpy.typing.DTypeLike | None = None, copy: bool | None = None) -> numpy.typing.NDArray[typing.Any]:
                raise OSError("read failed")

        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
                with self.assertRaises(OSError):
                    data_item.set_data(typing.cast(numpy.typing.NDArray[typing.Any], FailingData()))
                self.assertEqual([file_path], list(file_path.parent.iterdir()))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(numpy.ones((4, 4)), document_model.data_items[0].data))

    def test_reserve_beside_held_file(self):
        stored = numpy.random.default_rng(62).random((3, 5, 7)).astype(numpy.float32)
        frame = DataAndMetadata.new_data_and_metadata(numpy.full((5, 7), 2.0, numpy.float32))
        data_metadata = DataAndMetadata.DataMetadata(data_shape_and_dtype=((3, 5, 7), numpy.dtype(numpy.float32)), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
        expected = numpy.zeros((3, 5, 7), numpy.float32)
        expected[0] = 2.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(stored)
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
                # another reader in this process holds the file, as a read on another thread does when an acquisition starts.
                StorageHandler.note_data_file_opened(file_path)
                try:
                    data_item.reserve_data(data_shape=(3, 5, 7), data_dtype=numpy.dtype(numpy.float32), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
                    data_item.set_data_and_metadata_partial(data_metadata, frame, (slice(None), slice(None)), (slice(0, 1), slice(None), slice(None)))
                finally:
                    StorageHandler.note_data_file_closed(file_path)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertTrue(numpy.array_equal(expected, document_model.data_items[0].data))

    def test_close_released_files_retries_delete(self):
        large_data = numpy.random.default_rng(59).random((20, 20))
        # a large format size of 1000 bytes stores the 4x4 data in ndata and the 20x20 data in HDF5.
        with create_temp_profile_context(large_format_size=1000) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((4, 4)))
                document_model.append_data_item(data_item)
                file_path = pathlib.Path(data_item._test_get_file_path())
                # another reader in this process holds the file, so its delete is refused, and so is the first retry.
                StorageHandler.note_data_file_opened(file_path)
                try:
                    data_item.set_data(large_data)
                    document_model.close_released_files()
                finally:
                    StorageHandler.note_data_file_closed(file_path)
                document_model.close_released_files()
                self.assertFalse(file_path.exists())

    def test_restoring_data_item_after_loading_two_files_for_it_does_not_restore_other_file(self):
        item_data = numpy.random.default_rng(55).random((5, 6, 7)).astype(numpy.float32)
        copy_data = item_data + 100.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(item_data, metadata={"source": "item"}))
                document_model.append_data_item(data_item)
                data_item.title = "item"
                data_item_uuid = data_item.uuid
                item_file_path = pathlib.Path(data_item._test_get_file_path())
            # make an older copy of the item's file holding other properties and data.
            copy_file_path = item_file_path.with_name(item_file_path.stem + " copy.h5")
            shutil.copyfile(item_file_path, copy_file_path)
            with h5py.File(copy_file_path, "r+") as f:
                dataset = f["data"]
                dataset[...] = copy_data
                properties = json.loads(dataset.attrs["properties"])
                properties["title"] = "copy"
                properties["metadata"] = {"source": "copy"}
                properties["modified"] = (datetime.datetime.fromisoformat(properties["modified"]) - datetime.timedelta(days=1)).isoformat()
                dataset.attrs["properties"] = json.dumps(properties)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.remove_data_item(document_model.data_items[0], safe=True)
                self.assertEqual(0, len(document_model.data_items))
                document_model.restore_data_item(data_item_uuid)
                self.assertEqual(1, len(document_model.data_items))
                data_item = document_model.data_items[0]
                self.assertEqual("item", data_item.title)
                self.assertEqual({"source": "item"}, data_item.metadata)
                self.assertTrue(numpy.array_equal(item_data, data_item.data))
                data_file_paths = {file_path for file_path in data_folder.rglob("*") if file_path.is_file()}
                self.assertEqual({item_file_path}, data_file_paths)

    def test_loading_data_item_file_beside_newer_file_of_another_version_takes_the_file_of_this_version_and_keeps_the_other(self):
        item_data = numpy.random.default_rng(60).random((5, 6, 7)).astype(numpy.float32)
        other_data = item_data + 100.0
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            data_folder = profile_context.projects_dir / "Project Data"
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(item_data, metadata={"source": "item"}))
                document_model.append_data_item(data_item)
                data_item.title = "item"
                item_file_path = pathlib.Path(data_item._test_get_file_path())
            # make a newer copy of the item's file, as another version writes it, holding other properties and data.
            other_file_path = item_file_path.with_name(item_file_path.stem + " other.h5")
            shutil.copyfile(item_file_path, other_file_path)
            with h5py.File(other_file_path, "r+") as f:
                dataset = f["data"]
                dataset[...] = other_data
                properties = json.loads(dataset.attrs["properties"])
                properties["version"] = DataItem.DataItem.writer_version + 1
                properties["title"] = "other"
                properties["metadata"] = {"source": "other"}
                properties["modified"] = (datetime.datetime.fromisoformat(properties["modified"]) + datetime.timedelta(days=1)).isoformat()
                dataset.attrs["properties"] = json.dumps(properties)
            for _ in range(2):
                document_model = profile_context.create_document_model(auto_close=False)
                with document_model.ref():
                    self.assertEqual(1, len(document_model.data_items))
                    data_item = document_model.data_items[0]
                    self.assertEqual("item", data_item.title)
                    self.assertEqual({"source": "item"}, data_item.metadata)
                    self.assertTrue(numpy.array_equal(item_data, data_item.data))
                    self.assertEqual(item_file_path, pathlib.Path(data_item._test_get_file_path()))
                    data_file_paths = {file_path for file_path in data_folder.rglob("*") if file_path.is_file()}
                    self.assertEqual({item_file_path, other_file_path}, data_file_paths)

    def test_loading_data_item_file_beside_file_with_malformed_uuid_loads_the_data_item_and_reports_the_other_file(self):
        item_data = numpy.random.default_rng(61).random((5, 6, 7)).astype(numpy.float32)
        # a large format size of 0 stores any data in HDF5.
        with create_temp_profile_context(large_format_size=0) as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(item_data))
                document_model.append_data_item(data_item)
                data_item_uuid = data_item.uuid
                item_file_path = pathlib.Path(data_item._test_get_file_path())
            # make a copy of the item's file whose uuid is malformed.
            malformed_file_path = item_file_path.with_name(item_file_path.stem + " malformed.h5")
            shutil.copyfile(item_file_path, malformed_file_path)
            with h5py.File(malformed_file_path, "r+") as f:
                dataset = f["data"]
                properties = json.loads(dataset.attrs["properties"])
                properties["uuid"] = "not a uuid"
                dataset.attrs["properties"] = json.dumps(properties)
            storage_system = FileStorageSystem.make_index_project_storage_system(profile_context.projects_dir / "Project.nsproj", settings=FileStorageSystem.ProjectStorageSettings(large_format_size=0))
            with contextlib.closing(storage_system):
                storage_system.load_properties()
                storage_system.normalize_project_data_path()
                properties, reader_errors = storage_system.get_combined_properties()
                self.assertEqual([str(data_item_uuid)], [data_item_properties["uuid"] for data_item_properties in properties.get("data_items", list())])
                self.assertEqual([str(malformed_file_path)], [reader_error.identifier for reader_error in reader_errors])
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual([data_item_uuid], [data_item.uuid for data_item in document_model.data_items])
                self.assertTrue(numpy.array_equal(item_data, document_model.data_items[0].data))

    def test_pending_data_on_new_data_item_updates_properly(self):
        with create_temp_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem()
            with document_model.item_transaction(data_item):
                document_model.append_data_item(data_item)
                data_item.set_data(numpy.ones((2, 2)))
                # simulate situation in the histogram panel where xdata is stored and used later
                has_data = data_item.has_data  # this xdata contains ability to reload from data item
                data_item.set_data(numpy.ones((2, 2)))  # but it is overwritten here and may be unloaded
                self.assertIsNotNone(has_data)  # ensure that it isn't actually unloaded

    def test_partial_data_on_new_data_item_writes(self):
        with create_temp_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                document_model = document_controller.document_model
                data_item = DataItem.DataItem()
                document_model.append_data_item(data_item)
                data_item.reserve_data(data_shape=(4, 4), data_dtype=float, data_descriptor=DataAndMetadata.DataDescriptor(False, 0, 2))
                # this next statement would clear the change data flag and prevent writing
                with data_item.data_source_changes():
                    pass
                # set up the transaction
                data_item.increment_data_ref_count()
                data_item_transaction = document_model.item_transaction(data_item)
                document_model.begin_data_item_live(data_item)
                # update
                data_and_metadata = DataAndMetadata.new_data_and_metadata(numpy.ones((1, 4)), metadata={"abc": 44})
                data_metadata = copy.deepcopy(data_item.data_metadata)
                metadata_copy = dict(data_metadata.metadata)
                metadata_copy["abc"] = "ABC"
                data_metadata._set_metadata(metadata_copy)
                document_model.update_data_item_partial(data_item, data_metadata, data_and_metadata, [slice(0, 1), slice(None)], [slice(0, 1), slice(None)])
                document_model.update_data_item_partial(data_item, data_metadata, data_and_metadata, [slice(0, 1), slice(None)], [slice(1, 2), slice(None)])
                document_model.perform_data_item_updates()
                self.assertGreater(numpy.sum(data_item.data), 0)  # ensure we wrote some data
                reference_data = numpy.copy(data_item.data)
                # close
                data_item_transaction.close()
                document_model.end_data_item_live(data_item)
                data_item.decrement_data_ref_count()
            document_controller = profile_context.create_document_controller(auto_close=False)
            with contextlib.closing(document_controller):
                document_model = document_controller.document_model
                self.assertTrue(numpy.array_equal(reference_data, document_model.data_items[0].data))
                # confirm metadata gets written
                self.assertEqual("ABC", document_model.data_items[0].metadata["abc"])

    def test_undo_redo_is_written_to_storage(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
            command = DocumentController.DocumentController.InsertDataItemsCommand(document_controller, [data_item], 0)
            command.perform()
            document_controller.push_undo_command(command)
            self.assertEqual(1, len(profile_context.data_properties_map.keys()))
            document_controller.handle_undo()
            self.assertEqual(0, len(profile_context.data_properties_map.keys()))
            document_controller.handle_redo()
            self.assertEqual(1, len(profile_context.data_properties_map.keys()))

    def test_undo_graphic_move_is_written_to_storage(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                crop_region = Graphics.RectangleGraphic()
                display_item.add_graphic(crop_region)
                command = DisplayPanel.ChangeGraphicsCommand(document_model, display_item, [crop_region], command_id="nudge", is_mergeable=True)
                old_bounds = crop_region.bounds
                new_bounds = ((0.1, 0.1), (0.2, 0.2))
                crop_region.bounds = new_bounds
                document_controller.push_undo_command(command)
                self.assertEqual(new_bounds, crop_region.bounds)
                document_controller.handle_undo()
                self.assertEqual(old_bounds, crop_region.bounds)
            # make sure it reloads with the OLD bounds
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.assertEqual(old_bounds, document_model.display_items[0].graphics[0].bounds)

    def test_undo_computation_edit_is_written_to_storage(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                document_model.append_data_item(data_item)
                computation = document_model.create_computation()
                computation.label = "DEF"
                document_model.append_computation(computation)
                command = ComputationPanel.ChangeComputationCommand(document_model, computation, command_id="computation_change_label", is_mergeable=True, label="ABC")
                command.perform()
                document_controller.push_undo_command(command)
                self.assertEqual("ABC", document_model.computations[0].label)
                document_controller.handle_undo()
                self.assertEqual("DEF", document_model.computations[0].label)
            # make sure it reloads with the OLD bounds
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.assertEqual("DEF", document_model.computations[0].label)

    def test_undo_display_item_is_written_to_storage(self):
        # this bug was caused because restoring data items didn't remove the data item from data item deletions.
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((2, )))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                # check assumptions
                self.assertEqual(1, len(document_model.display_items[0].data_items))
                self.assertEqual(document_model.data_items[0], document_model.display_items[0].data_items[0])
                # remove display
                command = DocumentController.DocumentController.RemoveDisplayItemCommand(document_controller, display_item)
                command.perform()
                document_controller.push_undo_command(command)
                document_controller.handle_undo()
                # check assumptions
                self.assertEqual(1, len(document_model.display_items[0].data_items))
                self.assertEqual(document_model.data_items[0], document_model.display_items[0].data_items[0])
            # make sure it reloads with the OLD bounds
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                self.assertEqual(1, len(document_model.display_items[0].data_items))
                self.assertEqual(document_model.data_items[0], document_model.display_items[0].data_items[0])

    def test_display_item_display_layers_reload_with_same_data_indexes(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item1 = DataItem.DataItem(numpy.zeros((8,), numpy.uint32))
                document_model.append_data_item(data_item1)
                data_item2 = DataItem.DataItem(numpy.zeros((8,), numpy.uint32))
                document_model.append_data_item(data_item2)
                display_item = document_model.get_display_item_for_data_item(data_item1)
                display_item.append_display_data_channel_for_data_item(data_item2)
                display_item._set_display_layer_property(0, "ref", "A")
                display_item._set_display_layer_property(1, "ref", "B")
                self.assertEqual(2, len(display_item.display_data_channels))
                self.assertEqual(display_item.display_data_channels[0], display_item.get_display_layer_display_data_channel(0))
                self.assertEqual(display_item.display_data_channels[1], display_item.get_display_layer_display_data_channel(1))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.display_items[0]
                self.assertEqual(2, len(display_item.display_data_channels))
                self.assertEqual(display_item.display_data_channels[0], display_item.get_display_layer_display_data_channel(0))
                self.assertEqual(display_item.display_data_channels[1], display_item.get_display_layer_display_data_channel(1))

    def test_display_layers_are_modifiable_after_reload(self):
        # this tests that the 'modified' property of display layers is set properly.
        # this showed up in the UI, but I could not reliably reproduce it in the UI.
        # here it was easily reproduced (and fixed).
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.zeros((8,)))
                document_model.append_data_item(data_item)
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                display_item = document_model.display_items[0]
                display_item._set_display_layer_property(0, "stroke_color", "red")

    def test_data_item_variable_reloads(self):
        with create_memory_profile_context() as profile_context:
            self.assertEqual(0, len(DocumentModel.MappedItemManager().item_map.keys()))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                item_uuid = uuid.uuid4()
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32), item_uuid=item_uuid)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                r_var = document_model.assign_variable_to_display_item(display_item)
                self.assertEqual(r_var, DocumentModel.MappedItemManager().get_item_r_var(display_item))
            self.assertEqual(0, len(DocumentModel.MappedItemManager().item_map.keys()))
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertIsNotNone(DocumentModel.MappedItemManager().get_item_r_var(document_model.display_items[0]))
            self.assertEqual(0, len(DocumentModel.MappedItemManager().item_map.keys()))

    def test_reloading_project_does_not_write_to_document_file(self):
        # add a line profile, it failed at one time
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8, 8), numpy.uint32))
                data_item.category = "temporary"
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                line_profile_data_item = document_model.get_line_profile_new(display_item, display_item.data_item)
                line_profile_display_item = document_model.get_display_item_for_data_item(line_profile_data_item)
                interval_graphic = Graphics.IntervalGraphic()
                interval_graphic.interval = (0.2, 0.3)
                line_profile_display_item.add_graphic(interval_graphic)
                document_model.recompute_all()
                document_controller.periodic()
            profile_context.reload()  # reloading converts tuples to lists, like how json loads
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                document_controller.periodic()
                project_storage_system = typing.cast(FileStorageSystem.MemoryProjectStorageSystem, document_model._project.project_storage_system)
                self.assertEqual(0, project_storage_system._write_count)

    def test_reloading_display_item_with_updated_dynamic_title_updates_title_but_does_not_write_to_document_file(self):
        # requirement: dynamic_titles
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8,)))
                data_item.dynamic_title = DynamicString._TestDynamicString()
                document_model.append_data_item(data_item)
                self.assertEqual("green", data_item.title)
            DynamicString._TestDynamicString.value = "red"
            try:
                profile_context.reload()
                document_controller = profile_context.create_document_controller(auto_close=False)
                document_model = document_controller.document_model
                with contextlib.closing(document_controller):
                    data_item = document_model.data_items[0]
                    self.assertEqual("red", data_item.title)
                    project_storage_system = typing.cast(FileStorageSystem.MemoryProjectStorageSystem, document_model._project.project_storage_system)
                    self.assertEqual(0, project_storage_system._write_count)
            finally:
                DynamicString._TestDynamicString.value = "green"

    def test_reloading_display_item_with_updated_dynamic_title_only_updates_if_enabled(self):
        # requirement: dynamic_titles
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8,)))
                data_item.dynamic_title = DynamicString._TestDynamicString()
                data_item.dynamic_title_enabled = False
                document_model.append_data_item(data_item)
                self.assertEqual("green", data_item.title)
            DynamicString._TestDynamicString.value = "red"
            try:
                profile_context.reload()
                document_controller = profile_context.create_document_controller(auto_close=False)
                document_model = document_controller.document_model
                with contextlib.closing(document_controller):
                    data_item = document_model.data_items[0]
                    self.assertEqual("green", data_item.title)
                    project_storage_system = typing.cast(FileStorageSystem.MemoryProjectStorageSystem, document_model._project.project_storage_system)
                    self.assertEqual(0, project_storage_system._write_count)
            finally:
                DynamicString._TestDynamicString.value = "green"

    def test_reloading_display_item_with_missing_dynamic_title_factory_has_uses_last_title(self):
        # requirement: dynamic_titles
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = DataItem.DataItem(numpy.zeros((8,)))
                data_item.dynamic_title = DynamicString._TestDynamicString()
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual("green", data_item.title)
                self.assertEqual("green", display_item.displayed_title)
            # now block the dynamic string from loading and try again, make sure it reloads sensibly
            DynamicString._blocked_dynamic_string_factory = "_test"
            try:
                profile_context.reload()
                document_controller = profile_context.create_document_controller(auto_close=False)
                document_model = document_controller.document_model
                with contextlib.closing(document_controller):
                    data_item = document_model.data_items[0]
                    display_item = document_model.get_display_item_for_data_item(data_item)
                    self.assertEqual("green", data_item.title)
                    self.assertEqual("green", display_item.displayed_title)
            finally:
                DynamicString._blocked_dynamic_string_factory = None
            # now unblocked, try again
            profile_context.reload()
            document_controller = profile_context.create_document_controller(auto_close=False)
            document_model = document_controller.document_model
            with contextlib.closing(document_controller):
                data_item = document_model.data_items[0]
                display_item = document_model.get_display_item_for_data_item(data_item)
                self.assertEqual("green", data_item.title)
                self.assertEqual("green", display_item.displayed_title)

    def test_renamed_project_index_and_data_folder_loads(self) -> None:
        # create a project, rename it, add a new project reference, reload, ensure data items loaded.
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(project_name="P", project_data_name="P Data", auto_close=False)
            profile = typing.cast(Profile.Profile, document_model._profile_for_test)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                self.assertEqual(1, len(document_model.data_items))
            target_project_path = profile_context.projects_dir / "P2.nsproj"
            (profile_context.projects_dir / "P.nsproj").rename(target_project_path)
            (profile_context.projects_dir / "P Data").rename(profile_context.projects_dir / "P2 Data")
            project_reference = Profile.IndexProjectReference()
            project_reference.project_path = target_project_path
            project_reference.project_uuid = uuid.uuid4()
            profile.add_project_reference(project_reference)
            document_model = project_reference.document_model
            document_model._profile_for_test = profile
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))

    def test_copied_and_renamed_project_index_and_data_folder_loads(self) -> None:
        # create a project, rename it, add a new project reference, reload, ensure data items loaded.
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(project_name="P", project_data_name="P Data", auto_close=False)
            profile = typing.cast(Profile.Profile, document_model._profile_for_test)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                self.assertEqual(1, len(document_model.data_items))
            target_project_path = profile_context.projects_dir / "P2.nsproj"
            shutil.copy(profile_context.projects_dir / "P.nsproj", target_project_path)
            shutil.copytree(profile_context.projects_dir / "P Data", profile_context.projects_dir / "P2 Data")
            project_reference = Profile.IndexProjectReference()
            project_reference.project_path = target_project_path
            project_reference.project_uuid = uuid.uuid4()
            profile.add_project_reference(project_reference)
            document_model = project_reference.document_model
            document_model._profile_for_test = profile
            with document_model.ref():
                self.assertEqual(1, len(document_model.data_items))
                self.assertIn("P2", document_model.data_items[0]._test_get_file_path())

    def test_copied_and_renamed_project_index_and_data_folder_with_same_uuid_opens(self) -> None:
        # create a project, rename it, add a new project reference, reload, ensure data items loaded.
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(project_name="P", project_data_name="P Data", auto_close=False)
            profile = typing.cast(Profile.Profile, document_model._profile_for_test)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                self.assertEqual(1, len(document_model.data_items))
            target_project_path = profile_context.projects_dir / "P2.nsproj"
            shutil.copy(profile_context.projects_dir / "P.nsproj", target_project_path)
            shutil.copytree(profile_context.projects_dir / "P Data", profile_context.projects_dir / "P2 Data")
            project_reference = profile.open_project(target_project_path)
            profile.read_project(project_reference)
            # self._test_setup.app.open_project_reference(project_reference)
            document_model = project_reference.document_model
            self.assertEqual(1, len(document_model.data_items))
            self.assertIn("P2", document_model.data_items[0]._test_get_file_path())

    def test_project_without_its_data_folder_does_not_load(self) -> None:
        # give the copy and its data folder the names a file manager gives copies, without the original data folder.
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(project_name="P", project_data_name="P Data", auto_close=False)
            profile = typing.cast(Profile.Profile, document_model._profile_for_test)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((16, 16), numpy.uint32)))
            projects_dir = profile_context.projects_dir
            copy_project_path = projects_dir / "P - Copy.nsproj"
            shutil.copy(projects_dir / "P.nsproj", copy_project_path)
            shutil.move(projects_dir / "P Data", projects_dir / "P Data - Copy")
            project_reference = profile.open_project(copy_project_path)
            with self.assertRaises(FileStorageSystem.ProjectDataMissingError) as context:
                profile.read_project(project_reference)
            self.assertEqual(projects_dir / "P - Copy Data", context.exception.project_data_path)
            self.assertIsNone(project_reference.document_model)

    def test_project_loads_after_its_data_folder_is_restored(self) -> None:
        # a project which failed to load for lack of its data folder loads once the user renames the folder.
        with create_temp_profile_context() as profile_context:
            document_model = profile_context.create_document_model(project_name="P", project_data_name="P Data", auto_close=False)
            profile = typing.cast(Profile.Profile, document_model._profile_for_test)
            with document_model.ref():
                document_model.append_data_item(DataItem.DataItem(numpy.ones((16, 16), numpy.uint32)))
            projects_dir = profile_context.projects_dir
            copy_project_path = projects_dir / "P - Copy.nsproj"
            shutil.copy(projects_dir / "P.nsproj", copy_project_path)
            shutil.move(projects_dir / "P Data", projects_dir / "P Data - Copy")
            project_reference = profile.open_project(copy_project_path)
            with self.assertRaises(FileStorageSystem.ProjectDataMissingError):
                profile.read_project(project_reference)
            (projects_dir / "P Data - Copy").rename(projects_dir / "P - Copy Data")
            profile.read_project(project_reference)
            self.assertEqual(1, len(project_reference.document_model.data_items))

    def test_legacy_library_loads_as_needing_upgrade(self) -> None:
        # a script loads a library of an earlier release, whose data folder has another name and whose display items reference data items.
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile()
            display_data_channel = {"type": "display_data_channel", "uuid": str(uuid.uuid4()), "data_item_reference": str(uuid.uuid4())}
            display_item = {"type": "display_item", "uuid": str(uuid.uuid4()), "display_data_channels": [display_data_channel]}
            library_properties = {"uuid": str(uuid.uuid4()), "version": FileStorageSystem.PROJECT_VERSION_0_14, "display_items": [display_item]}
            (profile_context.projects_dir / "Nion Swift Library 13.nslib").write_text(json.dumps(library_properties), "utf-8")
            (profile_context.projects_dir / "Nion Swift Data 13").mkdir()
            project_reference = profile.add_project_folder(profile_context.projects_dir)
            self.assertEqual("needs_upgrade", project_reference.project_state)

    def test_reloading_orphaned_computations_removes_them(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16), numpy.uint32))
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                fft_data_item = document_model.get_fft_new(display_item, display_item.data_item)
                fft2_data_item = document_model.get_fft_new(display_item, display_item.data_item)
                self.assertEqual(fft_data_item, document_model.computations[0].output_items[0])
                self.assertEqual(fft2_data_item, document_model.computations[1].output_items[0])
                # orphan the 2nd computation
                document_model.computations[1]._get_output("target").specifier = Symbolic.DataItemSpecifier(version=1)
                # confirm the 2nd computation is orphaned, but the first one is still valid.
                self.assertEqual(fft_data_item, document_model.computations[0].output_items[0])
                self.assertEqual(0, len(document_model.computations[1].output_items))
                # remove the unused 2nd computated data item.
                document_model.remove_data_item(fft2_data_item)
                # double checks. we've removed the unused 2nd computed data item, but the orphaned computation
                # should still exist until we reload.
                self.assertEqual(2, len(document_model.data_items))
                self.assertEqual(2, len(document_model.computations))
            # read it back
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                read_data_item = document_model.data_items[0]
                # confirm the orphaned computation is gone, but the other one is still there and valid
                self.assertEqual(2, len(document_model.data_items))
                self.assertEqual(1, len(document_model.computations))
                # make sure the remaining computation is still valid
                self.assertEqual(document_model.data_items[1], document_model.computations[0].output_items[0])

    def test_migrate_window_functions(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16)))
                document_model.append_data_item(data_item)
                document_model.get_hamming_window_new(document_model.get_display_item_for_data_item(data_item), data_item)
                document_model.get_hamming_window_new(document_model.get_display_item_for_data_item(data_item), data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_item._set_persistent_property_value("title", "ABC")
            # read it back
            # write both computations in the form of an earlier version: variables src and mapping.
            for computation_d, mapping in zip(profile_context.project_properties["computations"], ("mapped", "none")):
                computation_d["processing_id"] = "hamming_window"
                computation_d["variables"] = [variable_d for variable_d in computation_d["variables"] if variable_d["name"] != "mapping"]
                computation_d["variables"].append({"type": "variable", "uuid": "b4629983-e972-42cd-9fb7-1d0b455fbc2c", "name": "mapping", "value_type": "string", "value": mapping})
            profile_context.project_properties = None  # ensure the project properties are reloaded from project reference
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual("hamming-window", document_model.computations[0].processing_id)
                self.assertEqual(1, len(document_model.computations[0].variables))
                self.assertEqual(1, len(document_model.computations[1].variables))
                self.assertEqual(Symbolic.ComputationInputOperation.create_axis_set_operation("datum"), document_model.computations[0].variables[0].input_operation)
                self.assertEqual(Symbolic.ComputationInputOperation.create_display_operation(), document_model.computations[1].variables[0].input_operation)
            computation_d = profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"][0]
            self.assertEqual(2, len(computation_d["variables"]))
            self.assertEqual("mapping", computation_d["variables"][1]["name"])
            self.assertEqual("mapped", computation_d["variables"][1]["value"])
            computation_d = profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"][1]
            self.assertEqual(2, len(computation_d["variables"]))
            self.assertEqual("mapping", computation_d["variables"][1]["name"])
            self.assertEqual("none", computation_d["variables"][1]["value"])

    def test_migrate_gaussian_window_keeps_sigma(self) -> None:
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_item = DataItem.DataItem(numpy.ones((16, 16)))
                document_model.append_data_item(data_item)
                document_model.get_gaussian_window_new(document_model.get_display_item_for_data_item(data_item), data_item)
            # write the computation in the form of an earlier version: variables src, mapping and sigma.
            computation_d = profile_context.project_properties["computations"][0]
            computation_d["processing_id"] = "gaussian_window"
            computation_d["variables"] = [variable_d for variable_d in computation_d["variables"] if variable_d["name"] != "mapping"]
            computation_d["variables"].insert(1, {"type": "variable", "uuid": str(uuid.uuid4()), "name": "mapping", "value_type": "string", "value": "none"})
            profile_context.project_properties = None  # ensure the project properties are reloaded from project reference
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                computation = document_model.computations[0]
                self.assertEqual(["src", "sigma"], [variable.name for variable in computation.variables])
                self.assertEqual(Symbolic.ComputationInputOperation.create_display_operation(), computation.variables[0].input_operation)
            computation_d = profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"][0]
            variables_d = {variable_d["name"]: variable_d for variable_d in computation_d["variables"]}
            self.assertEqual({"src", "sigma", "mapping"}, set(variables_d))
            self.assertEqual("none", variables_d["mapping"]["value"])

    def test_new_window_computes_the_displayed_element_and_saves_it_as_not_mapped(self) -> None:
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_and_metadata = DataAndMetadata.new_data_and_metadata(data=numpy.ones((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1))
                data_item = DataItem.new_data_item(data_and_metadata)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                window_data_item = document_model.get_hann_window_new(display_item, data_item)
                document_model.recompute_all()
                self.assertEqual((4, 6), window_data_item.data.shape)
            variables_d = {variable_d["name"]: variable_d for variable_d in profile_context.project_properties["computations"][0]["variables"]}
            self.assertEqual("none", variables_d["mapping"]["value"])

    def test_built_in_running_as_a_script_is_saved_without_an_input_operation_also_after_reload(self) -> None:
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_and_metadata = DataAndMetadata.new_data_and_metadata(data=numpy.ones((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1))
                data_item = DataItem.new_data_item(data_and_metadata)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_invert_new(display_item, data_item)
                document_model.get_fft_new(display_item, data_item)
                document_model.recompute_all()
            for computation_d in profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"]:
                self.assertNotIn("input_operation", computation_d["variables"][0])
            profile_context.project_properties = None  # ensure the project properties are reloaded from project reference
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                for computation in document_model.computations:
                    computation.label = computation.label + " changed"  # an edit, so the computation is written again
            for computation_d in profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"]:
                self.assertNotIn("input_operation", computation_d["variables"][0])

    def test_mapped_sum_is_saved_without_a_script_also_after_reload(self) -> None:
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_and_metadata = DataAndMetadata.new_data_and_metadata(data=numpy.ones((4, 6, 16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 1))
                data_item = DataItem.new_data_item(data_and_metadata)
                document_model.append_data_item(data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                document_model.get_mapped_sum_new(display_item, data_item)
                document_model.get_mapped_average_new(display_item, data_item)
                document_model.recompute_all()
            for computation_d in profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"]:
                self.assertNotIn("original_expression", computation_d)
            profile_context.project_properties = None  # ensure the project properties are reloaded from project reference
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                document_model.computations[0].label = "Sum"  # an edit, so the computation is written again
            for computation_d in profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"]:
                self.assertNotIn("original_expression", computation_d)

    def test_migrate_scalar_functions(self):
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                data_and_metadata = DataAndMetadata.new_data_and_metadata(data=numpy.ones((4,4,16,16)), data_descriptor=DataAndMetadata.DataDescriptor(False, 2, 2))
                data_item = DataItem.new_data_item(data_and_metadata)
                document_model.append_data_item(data_item)
                document_model.get_mapped_sum_new(document_model.get_display_item_for_data_item(data_item), data_item)
                document_model.get_mapped_sum_new(document_model.get_display_item_for_data_item(data_item), data_item)
                display_item = document_model.get_display_item_for_data_item(data_item)
                display_item._set_persistent_property_value("title", "ABC")
            # read it back
            computation_d = profile_context.project_properties["computations"][0]
            computation_d["processing_id"] = "mapped_sum"
            computation_d["variables"].append({"type": "variable", "uuid": "b4629983-e972-42cd-9fb7-1d0b455fbc2c", "name": "mapping", "value_type": "string", "value": "mapped"})
            profile_context.project_properties = None  # ensure the project properties are reloaded from project reference
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                self.assertEqual("mapped-sum", document_model.computations[0].processing_id)
                self.assertEqual(1, len(document_model.computations[0].variables))
                self.assertEqual(Symbolic.ComputationInputOperation.create_axis_set_operation("datum"), document_model.computations[0].variables[0].input_operation)
            computation_d = profile_context.x_project_properties[list(profile_context.x_project_properties.keys())[0]]["computations"][0]
            self.assertEqual(2, len(computation_d["variables"]))
            self.assertEqual("mapping", computation_d["variables"][1]["name"])
            self.assertEqual("mapped", computation_d["variables"][1]["value"])

    def disabled_test_document_controller_disposes_threads(self):
        thread_count = threading.activeCount()
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
        gc.collect()
        self.assertEqual(threading.activeCount(), thread_count)

    def disabled_test_document_controller_leaks_no_memory(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(data=numpy.zeros((8, 8)))
            document_model.append_data_item(data_item)

    def disabled_test_document_model_leaks_no_memory(self):
        # numpy min/max leak memory, so make sure they're used before testing data item
        data = numpy.zeros((2000, 2000))
        data.min(), data.max()
        # test memory usage
        memory_start = memory_usage_resource()
        with TestContext.create_memory_context() as test_context:
            document_model = test_context.create_document_model()
            data_item = DataItem.DataItem(data=data)
            document_model.append_data_item(data_item)
            data_item = None
        document_model = None
        gc.collect()
        memory_usage = memory_usage_resource() - memory_start
        print(memory_usage)
        self.assertTrue(memory_usage < 0.2)

    def disabled_test_data_item_leaks_no_memory(self):
        # numpy min/max leak memory, so make sure they're used before testing data item
        data = numpy.zeros((2000, 2000))
        data.min(), data.max()
        # test memory usage
        memory_start = memory_usage_resource()
        # data_item = DataItem.DataItem(data=data)
        # data_item.close()
        # data_item = None
        gc.collect()
        memory_usage = memory_usage_resource() - memory_start
        self.assertTrue(memory_usage < 0.2)

    def test_check_file_project_name_is_unavailable_with_existing_project(self) -> None:
        try:
            with open("ExistingProject.nsproj", "w"):
                current_working_directory = pathlib.Path.cwd()
                check_name_result = FileStorageSystem.check_file_project_name_is_available("ExistingProject", str(current_working_directory))
                self.assertEqual(check_name_result.project_path, (current_working_directory / "ExistingProject").with_suffix(".nsproj"))
                self.assertEqual(check_name_result.error_messages, ["Project Name \"ExistingProject.nsproj\" already exists"])
        finally:
            os.remove("ExistingProject.nsproj")

    def test_check_file_project_name_is_unavailable_with_existing_data_folder(self) -> None:
        try:
            os.mkdir("ExistingProject Data")
            current_working_directory = pathlib.Path.cwd()
            check_name_result = FileStorageSystem.check_file_project_name_is_available("ExistingProject", str(current_working_directory))
            self.assertEqual(check_name_result.project_path, (current_working_directory / "ExistingProject").with_suffix(".nsproj"))
            self.assertEqual(check_name_result.error_messages, ["Data Folder \"ExistingProject Data\" already exists"])
        finally:
            os.rmdir("ExistingProject Data")

    def test_check_file_project_name_is_unavailable_with_invalid_directory(self) -> None:
        invalid_directory = pathlib.Path.cwd() / "Not_A_Directory"
        check_name_result = FileStorageSystem.check_file_project_name_is_available("ExistingProject", str(invalid_directory))
        self.assertEqual(check_name_result.project_path, (invalid_directory / "ExistingProject").with_suffix(".nsproj"))
        self.assertEqual(check_name_result.error_messages, [f"Base Directory \"{invalid_directory}\" doesn't exist"])

    def test_get_project_base_name(self) -> None:
        """Test that the get_project_base_name appends an increment to the end if a file by that name already exists.

        Since the base name uses the date if you got unlucky this test could fail when part ran before midnight and the assertion after but this is unlikely.
        """
        with create_temp_profile_context() as profile_context:
            projects_dir_str = str(profile_context.projects_dir)
            Cache.db_make_directory_if_needed(projects_dir_str)
            project_name = Application.NewProjectAction.get_project_base_name(projects_dir_str)
            # Create a project file at with that name so the next call should increment the name
            with open(profile_context.projects_dir / pathlib.Path(project_name).with_suffix(".nsproj"), "w"):
                pass

            project_name_1 = Application.NewProjectAction.get_project_base_name(projects_dir_str)
            self.assertEqual(project_name_1, f"{project_name} (1)")

            with open(profile_context.projects_dir / pathlib.Path(project_name_1).with_suffix(".nsproj"), "w"):
                pass

            project_name_2 = Application.NewProjectAction.get_project_base_name(projects_dir_str)
            self.assertEqual(project_name_2, f"{project_name} (2)")

    def test_rename_current_project_with_no_items(self) -> None:
        """Test the application's rename_project works for the simplest case of no data items.

        This is ProjectStorageSystem independent, testing the project reference is updated and the project is reloaded.
        """
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            ui = TestUI.UserInterface()
            app = Application.Application(ui, set_global=False)
            app._set_profile_for_test(profile)
            project_reference = profile.project_references[0]
            document_controller = app.open_project_window(project_reference)
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            try:
                app.rename_project(project_reference, "new_name")
                project_reference = profile.project_references[0]

                self.assertIsNotNone(project_reference.project)  # Check the project reopened
                self.assertEqual("new_name", project_reference.title)  # Check the title was updated
                self.assertEqual("loaded", project_reference.project_state)  # Check the project was reloaded
                self.assertEqual("new_name", project_reference.path.stem)
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_rename_current_project_preserves_data_item(self) -> None:
        """Test the application's rename_project works with a basic data item.

        This is ProjectStorageSystem independent, only testing that the data item was preserved.
        """
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            ui = TestUI.UserInterface()
            app = Application.Application(ui, set_global=False)
            app._set_profile_for_test(profile)
            project_reference = profile.project_references[0]
            document_controller = app.open_project_window(project_reference)
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            original_snapshot: DataItem.DataItem | None = None
            try:
                document_model = app.document_model
                data_item = DataItem.DataItem(numpy.zeros((6, 6)), large_format=False)
                document_model.append_data_item(data_item)
                original_snapshot = data_item.snapshot()
                assert original_snapshot is not None
                app.rename_project(project_reference, "new_name")
                document_controller = get_document_controller(app)
                assert document_controller is not None

                self.assertEqual(1, len(document_controller.document_model.data_items))
                self.assertTrue(numpy.array_equal(original_snapshot.data, document_controller.document_model.data_items[0].data))
                self.assertEqual(original_snapshot.metadata, document_controller.document_model.data_items[0].metadata)
                self.assertEqual(original_snapshot.title, document_controller.document_model.data_items[0].title)
                self.assertEqual(original_snapshot.timezone, document_controller.document_model.data_items[0].timezone)
                self.assertEqual(original_snapshot.timezone_offset, document_controller.document_model.data_items[0].timezone_offset)
            finally:
                if original_snapshot:
                    original_snapshot.close()
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_rename_current_project_preserves_large_format_data_item(self) -> None:
        """Test the application's rename_project works with a h5 backed data item.

        This is ProjectStorageSystem independent, only testing that the data item was preserved.
        """
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            ui = TestUI.UserInterface()
            app = Application.Application(ui, set_global=False)
            app._set_profile_for_test(profile)
            project_reference = profile.project_references[0]
            document_controller = app.open_project_window(project_reference)
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            original_snapshot: DataItem.DataItem | None = None
            try:
                document_model = app.document_model
                data_item = DataItem.DataItem(numpy.zeros((6, 6, 5)), large_format=True)
                document_model.append_data_item(data_item)
                original_snapshot = data_item.snapshot()
                assert original_snapshot is not None

                app.rename_project(project_reference, "new_name")
                document_controller = get_document_controller(app)
                assert document_controller is not None

                self.assertEqual(1, len(document_controller.document_model.data_items))
                self.assertTrue(numpy.array_equal(original_snapshot.data, document_controller.document_model.data_items[0].data))
                self.assertEqual(original_snapshot.metadata, document_controller.document_model.data_items[0].metadata)
                self.assertEqual(original_snapshot.title, document_controller.document_model.data_items[0].title)
                self.assertEqual(original_snapshot.timezone, document_controller.document_model.data_items[0].timezone)
                self.assertEqual(original_snapshot.timezone_offset, document_controller.document_model.data_items[0].timezone_offset)
            finally:
                if original_snapshot:
                    original_snapshot.close()
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_rename_current_project_preserves_workspace(self) -> None:
        """Test the application's rename_project works with a workspace.

        This is ProjectStorageSystem independent, only testing that the workspace layout was preserved.
        """
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            ui = TestUI.UserInterface()
            app = Application.Application(ui, set_global=False)
            app._set_profile_for_test(profile)
            project_reference = profile.project_references[0]
            document_controller = app.open_project_window(project_reference)
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            try:
                workspace_controller = document_controller.workspace_controller
                assert workspace_controller is not None

                display_panel = workspace_controller.display_panels[0]
                document_controller.selected_display_panel = display_panel
                document_controller.perform_action("workspace.split_horizontal")
                old_workspace_layout = copy.deepcopy(document_controller.workspace_controller._workspace_layout)

                app.rename_project(project_reference, "new_name")
                document_controller = get_document_controller(app)
                assert document_controller is not None
                self.assertEqual(old_workspace_layout, document_controller.workspace_controller._workspace_layout)
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_file_project_storage_system_renames_project_file(self) -> None:
        """Test that the FileProjectStorageSystem rename_project renames the project file.

        This creates the project file manually to ensure no dependency on the default project storage system, which may change at some point.
        """
        with create_temp_profile_context() as profile_context:
            Cache.db_make_directory_if_needed(str(profile_context.projects_dir))
            project_path = profile_context.projects_dir / pathlib.Path("ExistingProject").with_suffix(".nsproj")
            project_uuid = uuid.uuid4()
            project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION, "uuid": str(project_uuid), "project_data_folders": []})
            project_path.write_text(project_data_json, "utf-8")
            storage_system = FileStorageSystem.make_index_project_storage_system(project_path)

            storage_system.rename_project("new_name")
            self.assertTrue((profile_context.projects_dir / "new_name.nsproj").exists())

    def test_file_project_storage_system_renames_data_folder(self) -> None:
        """Test that the FileProjectStorageSystem rename_project renames the data folder.

        This creates the project file and data folder manually to ensure no dependency on the default project storage system, which may change at some point.
        """
        with create_temp_profile_context() as profile_context:
            Cache.db_make_directory_if_needed(str(profile_context.projects_dir))
            pathlib.Path.mkdir(profile_context.projects_dir / "ExistingProject Data")
            project_path = profile_context.projects_dir / pathlib.Path("ExistingProject").with_suffix(".nsproj")
            project_uuid = uuid.uuid4()
            project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION, "uuid": str(project_uuid), "project_data_folders": ["ExistingProject Data"]})
            project_path.write_text(project_data_json, "utf-8")
            storage_system = FileStorageSystem.make_index_project_storage_system(project_path)
            storage_system.rename_project("new_name")
            self.assertTrue((profile_context.projects_dir / "new_name Data").is_dir())

    def test_file_project_storage_system_renames_data_folder_in_project_file(self) -> None:
        """Test that the FileProjectStorageSystem rename_project renames the data folder in the project file project_data_folders property."""
        with create_temp_profile_context() as profile_context:
            Cache.db_make_directory_if_needed(str(profile_context.projects_dir))
            pathlib.Path.mkdir(profile_context.projects_dir / "ExistingProject Data")
            project_path = profile_context.projects_dir / pathlib.Path("ExistingProject").with_suffix(".nsproj")
            project_uuid = uuid.uuid4()
            project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION, "uuid": str(project_uuid), "project_data_folders": ["ExistingProject Data"]})
            project_path.write_text(project_data_json, "utf-8")
            storage_system = FileStorageSystem.make_index_project_storage_system(project_path)
            storage_system.rename_project("new_name")
            new_project_path = profile_context.projects_dir / "new_name.nsproj"
            with new_project_path.open("r") as fp:
                properties = json.load(fp)
                self.assertEqual(["new_name Data"], properties["project_data_folders"])

    def test_rename_keeps_newer_project(self) -> None:
        with create_temp_profile_context() as profile_context:
            Cache.db_make_directory_if_needed(str(profile_context.projects_dir))
            pathlib.Path.mkdir(profile_context.projects_dir / "ExistingProject Data")
            project_path = profile_context.projects_dir / pathlib.Path("ExistingProject").with_suffix(".nsproj")
            project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION + 1, "uuid": str(uuid.uuid4()), "project_data_folders": ["ExistingProject Data"]})
            project_path.write_text(project_data_json, "utf-8")
            storage_system = FileStorageSystem.make_index_project_storage_system(project_path)
            result = storage_system.rename_project("new_name")
            self.assertFalse(result.success)
            self.assertEqual(project_data_json, project_path.read_text("utf-8"))
            self.assertTrue((profile_context.projects_dir / "ExistingProject Data").is_dir())

    def test_file_project_storage_system_fails_rename_if_existing(self) -> None:
        """Test that the FileProjectStorageSystem rename_project does not rename the project file if the target name is already a file."""
        with create_temp_profile_context() as profile_context:
            Cache.db_make_directory_if_needed(str(profile_context.projects_dir))
            project_path = profile_context.projects_dir / pathlib.Path("ExistingProject").with_suffix(".nsproj")
            project_uuid = uuid.uuid4()
            project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION, "uuid": str(project_uuid), "project_data_folders": []})
            project_path.write_text(project_data_json, "utf-8")
            storage_system = FileStorageSystem.make_index_project_storage_system(project_path)

            # Create the conflicting target project
            target_project_path = profile_context.projects_dir / pathlib.Path("new_name").with_suffix(".nsproj")
            target_project_uuid = uuid.uuid4()
            target_project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION, "uuid": str(target_project_uuid), "project_data_folders": []})
            target_project_path.write_text(target_project_data_json, "utf-8")

            result = storage_system.rename_project("new_name")

            self.assertFalse(result.success)  # The result should have failed
            self.assertTrue((profile_context.projects_dir / "ExistingProject.nsproj").exists())  # Both the original and target should still exist
            self.assertTrue((profile_context.projects_dir / "new_name.nsproj").exists())

    def test_rename_project_action_renames_current_project(self) -> None:
        """Test that the rename project action renames the project open in the window when no project is given."""
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            app = Application.Application(TestUI.UserInterface(), set_global=False)
            app._set_profile_for_test(profile)
            document_controller = app.open_project_window(profile.project_references[0])
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            try:
                document_controller.execute_action("project.rename_project", parameters={"name": "new_name"})
                renamed_document_controller = get_document_controller(app)
                assert renamed_document_controller is not None
                self.assertEqual("new_name", renamed_document_controller._project_reference.path.stem)
                self.assertTrue((profile_context.projects_dir / "new_name.nsproj").exists())
                self.assertFalse((profile_context.projects_dir / "Project.nsproj").exists())
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_rename_project_action_renames_given_project_and_leaves_current_project_open(self) -> None:
        """Test that the rename project action renames the project given by its reference uuid, not the open project."""
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            other_project_reference = profile.create_project(profile_context.projects_dir, "Other")
            assert other_project_reference is not None
            app = Application.Application(TestUI.UserInterface(), set_global=False)
            app._set_profile_for_test(profile)
            document_controller = app.open_project_window(profile.project_references[0])
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            try:
                document_controller.execute_action("project.rename_project", parameters={"name": "new_name", "project_reference_uuid": str(other_project_reference.uuid)})
                self.assertTrue((profile_context.projects_dir / "new_name.nsproj").exists())
                self.assertFalse((profile_context.projects_dir / "Other.nsproj").exists())
                self.assertTrue((profile_context.projects_dir / "Project.nsproj").exists())
                self.assertIs(document_controller, get_document_controller(app))  # The open project's window was not closed
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_rename_project_action_to_the_current_name_does_nothing(self) -> None:
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            app = Application.Application(TestUI.UserInterface(), set_global=False)
            app._set_profile_for_test(profile)
            document_controller = app.open_project_window(profile.project_references[0])
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            try:
                action_result = document_controller.execute_action("project.rename_project", parameters={"name": "Project"})
                self.assertEqual(Window.ActionStatus.FINISHED, action_result.status)
                self.assertTrue((profile_context.projects_dir / "Project.nsproj").exists())
                self.assertIs(document_controller, get_document_controller(app))  # the project's window was not closed and reopened
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_rename_project_with_no_window_open(self) -> None:
        """Test that a project can be renamed when no project window is open, as from the Choose Project dialog at startup."""
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            project_reference = profile.project_references[0]
            project_reference.unload_project()  # The test profile loads its project, but at startup no project is loaded
            profile.last_project_reference = project_reference.uuid
            app = Application.Application(TestUI.UserInterface(), set_global=False)
            app._set_profile_for_test(profile)
            app.initialize(load_plug_ins=False)
            try:
                app.execute_action("project.rename_project", parameters={"name": "new_name", "project_reference_uuid": str(project_reference.uuid)})
                self.assertTrue((profile_context.projects_dir / "new_name.nsproj").exists())
                self.assertFalse((profile_context.projects_dir / "Project.nsproj").exists())
                self.assertEqual(["new_name"], [project_reference.path.stem for project_reference in profile.project_references])
                self.assertIsNone(get_document_controller(app))  # Renaming a project which is not open should not open it
                # The last project reference must follow the renamed project so it is opened at the next startup
                last_project_reference = profile.get_project_reference(profile.last_project_reference) if profile.last_project_reference else None
                assert last_project_reference is not None
                self.assertEqual("new_name", last_project_reference.path.stem)
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_startup_does_not_change_newer_project(self) -> None:
        with create_temp_profile_context() as profile_context:
            project_path = make_newer_project(profile_context)
            profile = profile_context.create_profile()
            profile.read_profile()
            profile.last_project_reference = profile.project_references[0].uuid
            file_contents = read_file_contents(project_path.parent)
            app = Application.Application(TestUI.UserInterface(), set_global=False)
            app._set_profile_for_test(profile)
            app.initialize(load_plug_ins=False)
            try:
                app.start(profile=profile)
                self.assertIsNone(get_document_controller(app))
                self.assertEqual(file_contents, read_file_contents(project_path.parent))
            finally:
                # closing the error message opens the Choose Project window.
                while app.windows:
                    app.windows[0].request_close()
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()

    def test_opening_newer_project_raises_version_error(self) -> None:
        # the application shows the reason for this error.
        with create_memory_profile_context() as profile_context:
            profile = profile_context.create_profile(add_project=False)
            project_reference = TestContext.add_project_memory(profile, load=False, d={"version": FileStorageSystem.PROJECT_VERSION + 1})
            with self.assertRaises(FileStorageSystem.ProjectVersionNewerError):
                profile.read_project(project_reference)

    def test_newer_project_does_not_need_upgrade(self) -> None:
        # a version which isn't a number is treated as newer, and must not stop the profile from listing the project.
        for version in (FileStorageSystem.PROJECT_VERSION + 1, "4"):
            with self.subTest(version=version), create_memory_profile_context() as profile_context:
                profile = profile_context.create_profile(add_project=False)
                project_reference = TestContext.add_project_memory(profile, load=False, d={"version": version})
                self.assertEqual("invalid", project_reference.project_state)

    def test_rename_project_action_after_cancel_renames_newly_opened_project(self) -> None:
        """Test that cancelling the rename dialog does not leave the action targeting that project after switching projects."""
        with create_temp_profile_context() as profile_context:
            profile = profile_context.create_profile(project_name="Project")
            other_project_reference = profile.create_project(profile_context.projects_dir, "Other")
            assert other_project_reference is not None
            app = Application.Application(TestUI.UserInterface(), set_global=False)
            app._set_profile_for_test(profile)
            document_controller = app.open_project_window(profile.project_references[0])
            app._set_document_model(document_controller.document_model)
            app.initialize(load_plug_ins=False)
            try:
                # Open the rename dialog for the current project then cancel it, which closes the dialog window
                document_controller.perform_action("project.rename_project")
                self.assertEqual(1, len(document_controller._dialogs))
                document_controller._dialogs[0].request_close()  # Cancel the action by closing the dialog
                app.switch_project_reference(other_project_reference)  # Switch to the other project reference
                other_document_controller = get_document_controller(app)
                assert other_document_controller is not None
                other_document_controller.execute_action("project.rename_project", parameters={"name": "new_name"})
                self.assertTrue((profile_context.projects_dir / "Project.nsproj").exists())
                self.assertFalse((profile_context.projects_dir / "Other.nsproj").exists())
                self.assertTrue((profile_context.projects_dir / "new_name.nsproj").exists())
            finally:
                app._set_profile_for_test(None)
                app.exit()
                app.deinitialize()


def get_document_controller(app: Application.Application) -> DocumentController.DocumentController | None:
    for window in app.windows:
        if isinstance(window, DocumentController.DocumentController):
            return window
    return None


def make_newer_project(profile_context: TestContext.FileProfileContext) -> pathlib.Path:
    """Make a closed project of a newer version, and return the path of its index file.

    The project has a data item with a duplicate data file, and a file in its trash folder.
    """
    document_model = profile_context.create_document_model(auto_close=False)
    with document_model.ref():
        data_item = DataItem.DataItem(numpy.ones((5, 7)))
        document_model.append_data_item(data_item)
        file_path = pathlib.Path(data_item._test_get_file_path())
        project_path = pathlib.Path(document_model._project.project_storage_system.project_path)
    trash_path = project_path.with_name(project_path.stem + " Data") / "trash"
    trash_path.mkdir()
    shutil.copyfile(file_path, trash_path / file_path.name)
    shutil.copyfile(file_path, file_path.with_name("data_DUPLICATE.ndata"))
    properties = json.loads(project_path.read_text())
    properties["version"] = FileStorageSystem.PROJECT_VERSION + 1
    project_path.write_text(json.dumps(properties))
    return project_path


def read_file_contents(directory: pathlib.Path) -> typing.Mapping[pathlib.Path, bytes]:
    """Return the contents of each file in the directory and its subdirectories, by path."""
    return {file_path: file_path.read_bytes() for file_path in directory.rglob("*") if file_path.is_file()}


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.DEBUG)
    unittest.main()

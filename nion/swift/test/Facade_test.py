# standard libraries
import base64
import concurrent.futures
import contextlib
import datetime
import http.client
import io
import pathlib
import pickle
import sys
import tempfile
import threading
import typing
import unittest
import uuid
import weakref
import xmlrpc.client

# third party libraries
import numpy

# local libraries
from nion.data import Calibration
from nion.data import DataAndMetadata
from nion.swift import ConsoleDialog
from nion.swift import DocumentController
from nion.swift import Facade
from nion.swift import Thumbnails
from nion.swift import Undo
from nion.swift.model import DataItem
from nion.swift.model import Graphics
from nion.swift.model import ImportExportManager
from nion.swift.test import TestContext
from nion.ui import Declarative
from nion.ui import UserInterface
from nion.utils import Converter
from nion.utils import Geometry
from nionlib import Classes as NionLibClasses
from nionlib import Pickler as NionLibPickler
from nionlib import Structs as NionLibStructs


Facade.initialize()


def create_memory_profile_context() -> TestContext.MemoryProfileContext:
    return TestContext.MemoryProfileContext()


class ArrayBackedDataset:
    """A dataset which reads an array on request, as a reader's view of a file does, and supports no arithmetic.

    It records a read of the whole array in is_read_whole.
    """

    def __init__(self, data: numpy.ndarray) -> None:
        self.__data = data
        self.is_read_whole = False

    @property
    def shape(self) -> tuple[int, ...]:
        return self.__data.shape

    @property
    def dtype(self) -> numpy.dtype:
        return self.__data.dtype

    def __getitem__(self, key: typing.Any) -> numpy.ndarray:
        return self.__data[key]

    def __array__(self, dtype: typing.Any = None, copy: bool | None = None) -> numpy.ndarray:
        self.is_read_whole = True
        return numpy.asarray(self.__data, dtype=dtype)


class ArrayBackedDatasetIOHandlerDelegate:
    """An IO handler delegate which reads a file as the dataset which make_dataset returns.

    It keeps only a weak reference to the dataset, in dataset_reference, so that a test sees whether Swift releases it. A test
    which uses the dataset afterwards keeps its own reference.
    """

    io_handler_id = "dataset-io-handler"
    io_handler_name = "Dataset"
    io_handler_extensions = ["dataset"]

    def __init__(self, make_dataset: typing.Callable[[], ArrayBackedDataset], data_descriptor: DataAndMetadata.DataDescriptor | None = None) -> None:
        self.__make_dataset = make_dataset
        self.__data_descriptor = data_descriptor
        self.dataset_reference: weakref.ref[ArrayBackedDataset] | None = None

    def read_data_and_metadata(self, extension: str, file_path: str) -> DataAndMetadata.DataAndMetadata:
        dataset = self.__make_dataset()
        self.dataset_reference = weakref.ref(dataset)
        return DataAndMetadata.new_data_and_metadata(dataset, data_descriptor=self.__data_descriptor)

    def can_write_data_and_metadata(self, data_metadata: DataAndMetadata.DataMetadata, extension: str) -> bool:
        return False


@contextlib.contextmanager
def serve_nionlib(api: Facade.API_1) -> typing.Iterator[int]:
    """Run the nionlib server for the API on a loopback port of its own on a thread, and yield the port."""
    with Facade.create_server(api, ("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join()


class FileCreatingObject:
    """Create a file when unpickled, which shows that the server loaded the object."""

    def __init__(self, file_path: pathlib.Path) -> None:
        self.file_path = file_path

    def __reduce__(self) -> tuple[typing.Callable[[pathlib.Path], None], tuple[pathlib.Path]]:
        return pathlib.Path.touch, (self.file_path,)


def post_file_creating_call(port: int, file_path: pathlib.Path, headers: typing.Mapping[str, str]) -> int:
    """Send the server a call whose target object creates file_path when loaded, and return the response status."""
    pickled_object = base64.b64encode(pickle.dumps(FileCreatingObject(file_path))).decode("utf-8")
    body = xmlrpc.client.dumps((pickled_object, "create_calibration", pickled_object, pickled_object), "call_threadsafe_method")
    connection = http.client.HTTPConnection("127.0.0.1", port)
    try:
        connection.request("POST", "/RPC2", body, dict(headers))
        return connection.getresponse().status
    finally:
        connection.close()


def call_from_client_thread[T](document_controller: DocumentController.DocumentController, fn: typing.Callable[[], T]) -> T:
    """Return the result of fn, called on a thread of its own as a nionlib client calls, while the document controller runs the tasks queued for it."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(fn)
        while not future.done():
            document_controller.periodic()
            concurrent.futures.wait([future], timeout=0.01)
        return future.result()


class TestFacadeClass(unittest.TestCase):

    def setUp(self):
        TestContext.begin_leaks()
        self._test_setup = TestContext.TestSetup(set_global=True)
        self._test_setup.app.workspace_dir = str()

    def tearDown(self):
        self._test_setup = typing.cast(typing.Any, None)
        TestContext.end_leaks(self)

    def test_basic_api_methods(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            self.assertIsNotNone(api.library)
            self.assertIsNotNone(api.application)
            self.assertIsNotNone(api.create_calibration(1.0, 2.0, "mm"))

    def test_modeless_dialog_shows_a_value_bound_through_a_converter(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            window = api.application.document_windows[0]

            class DialogHandler(Declarative.Handler):
                def __init__(self) -> None:
                    super().__init__()
                    self.value = 3
                    self.integer_converter = Converter.IntegerToStringConverter()
                    self.line_edit: UserInterface.LineEditWidget | None = None

            handler = DialogHandler()
            u = Declarative.DeclarativeUI()
            line_edit = u.create_line_edit(text="@binding(value, converter=integer_converter)", name="line_edit")
            window.show_modeless_dialog(u.create_modeless_dialog(line_edit, title="Dialog"), handler=handler)
            self.assertEqual("3", handler.line_edit.text)

    def test_create_data_item_from_data(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data0 = numpy.arange(64).reshape(8, 8)
            data_item = DataItem.DataItem(data0)
            document_model.append_data_item(data_item)
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            self.assertEqual(library.data_item_count, 1)
            self.assertEqual(len(library.data_items), 1)
            data1 = numpy.arange(128).reshape(16, 8)
            data2 = numpy.arange(128).reshape(8, 16)
            data3 = numpy.arange(16).reshape(4, 4)
            data_item1_ref = library.create_data_item("one")
            with library.data_ref_for_data_item(data_item1_ref) as data_ref:
                data_ref.data = data1
            data_item2_ref = library.create_data_item_from_data(data2, "two")
            data_and_metadata =  api.create_data_and_metadata(data3)
            data_item3_ref = library.create_data_item_from_data_and_metadata(data_and_metadata, "three")
            self.assertEqual(library.data_item_count, 4)
            self.assertTrue(numpy.array_equal(document_model.data_items[1].data, data1))
            self.assertTrue(numpy.array_equal(document_model.data_items[2].data, data2))
            self.assertTrue(numpy.array_equal(document_model.data_items[3].data, data3))

    def test_library_and_data_items_can_be_compared_for_equality(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data_item1 = DataItem.DataItem(numpy.zeros((2, 2)))
            document_model.append_data_item(data_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((2, 2)))
            document_model.append_data_item(data_item2)
            api = Facade.get_api("~1.0", "~1.0")
            self.assertEqual(api.library, api.library)
            self.assertEqual(api.library.data_items, api.library.data_items)

    def test_graphic_is_invalid_if_source_is_removed(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_item = library.create_data_item_from_data(numpy.zeros((16, 16)))
            self.assertEqual(len(Facade.Graphic.instances), 0)
            graphic = data_item.add_point_region(10, 10)
            self.assertEqual(len(Facade.Graphic.instances), 1)
            graphic = None
            self.assertEqual(len(Facade.Graphic.instances), 0)

    def test_create_data_item_from_data_as_sequence(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_and_metadata =  DataAndMetadata.new_data_and_metadata(numpy.zeros((8, 4, 5)), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
            data_item = library.create_data_item_from_data_and_metadata(data_and_metadata, "three")
            self.assertEqual(library.data_item_count, 1)
            self.assertTrue(document_model.data_items[0].is_sequence)

    def test_data_on_empty_data_item_returns_none(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_item1_ref = library.create_data_item("one")
            with library.data_ref_for_data_item(data_item1_ref) as data_ref:
                self.assertIsNone(data_ref.data)

    def test_data_item_data_methods(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data0 = numpy.arange(64).reshape(8, 8)
            data_item = DataItem.DataItem(data0)
            document_model.append_data_item(data_item)
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data1 = numpy.arange(128).reshape(16, 8)
            data_item_ref = library.data_items[0]
            self.assertTrue(numpy.array_equal(data_item_ref.data, data0))
            data_item_ref.set_data(data1)
            self.assertTrue(numpy.array_equal(data_item_ref.data, data1))
            data2 = numpy.arange(128).reshape(8, 16)
            data_item_ref.set_data_and_metadata(api.create_data_and_metadata(data2))
            self.assertTrue(numpy.array_equal(data_item_ref.data, data2))
            self.assertTrue(numpy.array_equal(data_item_ref.data_and_metadata.data, data2))

    def test_data_item_data_metadata_does_not_load_data(self):
        # a script reads the shape, dtype and descriptor of a reloaded data item without loading its data
        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_model(auto_close=False)
            with document_model.ref():
                xdata = DataAndMetadata.new_data_and_metadata(numpy.zeros((2, 4, 8), numpy.float32), data_descriptor=DataAndMetadata.DataDescriptor(True, 0, 2))
                document_model.append_data_item(DataItem.DataItem())
                document_model.append_data_item(DataItem.new_data_item(xdata))
            data_read_count = 0

            def handle_data_read(data_item_uuid_str: str) -> None:
                nonlocal data_read_count
                data_read_count += 1

            # reload the project, counting the data items whose data is read
            data_read_listener = profile_context._test_data_read_event.listen(handle_data_read)
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            empty_data_item, data_item = api.library.data_items
            self.assertIsNone(empty_data_item.data_metadata)
            self.assertEqual((2, 4, 8), data_item.data_metadata.data_shape)
            self.assertEqual(numpy.float32, data_item.data_metadata.data_dtype)
            self.assertEqual(DataAndMetadata.DataDescriptor(True, 0, 2), data_item.data_metadata.data_descriptor)
            self.assertEqual(0, data_read_count)

    def test_set_xdata_accepts_numpy_array(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 4)))
            document_model.append_data_item(data_item)
            api = Facade.get_api("~1.0", "~1.0")
            data_item_s = api.library.data_items[0]
            data_item_s.xdata = numpy.zeros((3, 3))
            self.assertEqual((3, 3), data_item_s.xdata.data_shape)
            data_item_s.xdata = DataAndMetadata.new_data_and_metadata(numpy.zeros((5, 5)))
            self.assertEqual((5, 5), data_item_s.xdata.data_shape)

    def test_data_item_metadata_methods(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data0 = numpy.arange(64).reshape(8, 8)
            data_item = DataItem.DataItem(data0)
            data_item.set_intensity_calibration(Calibration.Calibration(0.1, 0.2, "dogs"))
            data_item.set_dimensional_calibrations([Calibration.Calibration(0.3, 0.4, "cats"), Calibration.Calibration(0.5, 0.6, "cats")])
            metadata = {"title": "Dogs eat cats."}
            data_item.metadata = metadata
            document_model.append_data_item(data_item)
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_item_ref = library.data_items[0]
            self.assertEqual(data_item_ref.intensity_calibration.units, "dogs")
            self.assertEqual(data_item_ref.dimensional_calibrations[1].units, "cats")
            self.assertEqual(data_item_ref.metadata, metadata)
            data_item_ref.set_intensity_calibration(api.create_calibration(0.11, 0.22, "cats"))
            data_item_ref.set_dimensional_calibrations([api.create_calibration(0.33, 0.44, "mice"), api.create_calibration(0.44, 0.66, "mice")])
            metadata2 = {"title": "Cats eat mice."}
            data_item_ref.set_metadata(metadata2)
            self.assertAlmostEqual(data_item.intensity_calibration.offset, 0.11)
            self.assertAlmostEqual(data_item.dimensional_calibrations[0].offset, 0.33)
            self.assertEqual(data_item.metadata, metadata2)

    def test_data_item_regions(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.arange(64).reshape(8, 8))
            document_model.append_data_item(data_item)
            display_item = document_model.get_display_item_for_data_item(data_item)
            data_item_1d = DataItem.DataItem(numpy.arange(32).reshape(32))
            document_model.append_data_item(data_item_1d)
            display_item_1d = document_model.get_display_item_for_data_item(data_item_1d)
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_item_ref = library.data_items[0]
            data_item_1d_ref = library.data_items[1]
            r0 = data_item_ref.add_point_region(0.1, 0.2)
            r1 = data_item_ref.add_rectangle_region(0.3, 0.4, 0.5, 0.6)
            r2 = data_item_ref.add_ellipse_region(0.3, 0.4, 0.5, 0.6)
            r3 = data_item_ref.add_line_region(0.1, 0.2, 0.3, 0.4)
            r4 = data_item_1d_ref.add_interval_region(0.1, 0.2)
            r5 = data_item_1d_ref.add_channel_region(0.5)
            r0.label = "One"
            self.assertEqual(r0.type, "point-region")
            self.assertEqual(r1.type, "rectangle-region")
            self.assertEqual(r2.type, "ellipse-region")
            self.assertEqual(r3.type, "line-region")
            self.assertEqual(r4.type, "interval-region")
            self.assertEqual(r5.type, "channel-region")
            r4.set_property("end", 0.3)
            self.assertAlmostEqual(r4.get_property("end"), 0.3)
            self.assertEqual(len(display_item.graphics), 4)
            self.assertEqual(len(display_item_1d.graphics), 2)
            self.assertIsInstance(display_item.graphics[0], Graphics.PointGraphic)
            self.assertIsInstance(display_item.graphics[1], Graphics.RectangleGraphic)
            self.assertIsInstance(display_item.graphics[2], Graphics.EllipseGraphic)
            self.assertIsInstance(display_item.graphics[3], Graphics.LineGraphic)
            self.assertIsInstance(display_item_1d.graphics[0], Graphics.IntervalGraphic)
            self.assertIsInstance(display_item_1d.graphics[1], Graphics.ChannelGraphic)

    def test_display_data_panel_reuses_existing_display(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            # configure data item
            data_item = DataItem.DataItem(numpy.arange(64).reshape(8, 8))
            document_model.append_data_item(data_item)
            # configure workspace
            d = {"type": "splitter", "orientation": "vertical", "splits": [0.5, 0.5], "children": [
                {"type": "image", "uuid": "0569ca31-afd7-48bd-ad54-5e2bb9f21102", "identifier": "a", "selected": True},
                {"type": "image", "uuid": "acd77f9f-2f6f-4fbf-af5e-94330b73b997", "identifier": "b"}]}
            workspace_2x1 = document_controller.workspace_controller.new_workspace("2x1", d)
            document_controller.workspace_controller.change_workspace(workspace_2x1)
            root_canvas_item = document_controller.workspace_controller.image_row.children[0]._root_canvas_item()
            root_canvas_item.layout_immediate(Geometry.IntSize(width=640, height=480))
            self.assertIsNone(document_controller.workspace_controller.display_panels[0].data_item)
            self.assertIsNone(document_controller.workspace_controller.display_panels[1].data_item)
            # test display_data_item
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            document_controller_ref = api.application.document_controllers[0]
            data_item_ref = library.data_items[0]
            # display data item and verify it is displayed
            display_panal_ref = document_controller_ref.display_data_item(data_item_ref)
            self.assertEqual(document_controller.workspace_controller.display_panels[0].data_item, data_item_ref._data_item)
            self.assertIsNone(document_controller.workspace_controller.display_panels[1].data_item)
            self.assertEqual(document_controller.workspace_controller.display_panels[0], display_panal_ref._display_panel)
            # display data item again and verify it is displayed only once
            display_panal_ref = document_controller_ref.display_data_item(data_item_ref)
            self.assertEqual(document_controller.workspace_controller.display_panels[0].data_item, data_item_ref._data_item)
            self.assertIsNone(document_controller.workspace_controller.display_panels[1].data_item)
            self.assertEqual(document_controller.workspace_controller.display_panels[0], display_panal_ref._display_panel)

    def test_target_data_item_returns_none_if_panel_is_empty(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            # configure workspace
            workspace_1x1 = document_controller.project.workspaces[0]
            document_controller.workspace_controller.change_workspace(workspace_1x1)
            display_panel = document_controller.selected_display_panel

            api = Facade.get_api("~1.0", "~1.0")
            # the display is already filled. display panel should be None.
            self.assertIsNone(api.application.document_windows[0].target_data_item)

    def test_display_data_item_returns_none_if_no_panel_available(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            # configure data item
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item2)
            # configure workspace
            workspace_1x1 = document_controller.project.workspaces[0]
            document_controller.workspace_controller.change_workspace(workspace_1x1)
            display_panel = document_controller.selected_display_panel

            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_item1_ref = library.data_items[0]
            data_item2_ref = library.data_items[1]
            # first data item gets displayed because there is an empty display panel.
            self.assertEqual(api.application.document_windows[0].display_data_item(data_item1_ref)._display_panel, display_panel)
            # the display is already filled. display panel should be None.
            self.assertIsNone(api.application.document_windows[0].display_data_item(data_item2_ref))
            # redisplay returns existing display panel.
            self.assertEqual(api.application.document_windows[0].display_data_item(data_item1_ref)._display_panel, display_panel)

    def test_create_data_item_from_data_copies_data(self):
        # data will only be a copy once it is written to storage, all references have been released, and then
        # it is reloaded. thumbnails can upset this process; so explicitly ensure the thumbnail is computed.
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            data = numpy.random.randn(2, 2)
            data_item = api.library.create_data_item_from_data(data)
            display_item = document_model.get_display_item_for_data_item(data_item._data_item)
            Thumbnails.ThumbnailManager().thumbnail_source_for_display_item(document_controller.ui, display_item).recompute_data()
            self.assertNotEqual(id(data), id(data_item.data))
            data[:, :] = numpy.random.randn(2, 2)
            self.assertFalse(numpy.array_equal(data, data_item.data))

    def test_create_data_item_from_xdata_copies_data(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            data = numpy.random.randn(2, 2)
            xdata = api.create_data_and_metadata_from_data(data)
            data_item = api.library.create_data_item_from_data_and_metadata(xdata)
            data[:, :] = numpy.random.randn(2, 2)
            self.assertFalse(numpy.array_equal(data, data_item.data))

    def test_create_empty_data_item_and_set_data_copies_data(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            data = numpy.random.randn(2, 2)
            data_item = api.library.create_data_item()
            data_item.set_data(data)
            data[:, :] = numpy.random.randn(2, 2)
            self.assertFalse(numpy.array_equal(data, data_item.data))

    def test_create_empty_data_item_and_set_xdata_copies_data(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0", "~1.0")
            data = numpy.random.randn(2, 2)
            data_item = api.library.create_data_item()
            data_item.xdata = api.create_data_and_metadata_from_data(data)
            data[:, :] = numpy.random.randn(2, 2)
            self.assertFalse(numpy.array_equal(data, data_item.data))

    class Computation1:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src, **kwargs):
            pass

        def commit(self):
            graphic = self.computation.get_result("graphic")
            src = self.computation.get_input("src")
            if not graphic:
                graphic = src.add_point_region(0.5, 0.5)
                self.computation.set_result("graphic", graphic)

    def test_register_library_computation_and_execute_it(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0")
            api.register_computation_type("computation1", self.Computation1)
            data = numpy.random.randn(2, 2)
            data_item = api.library.create_data_item()
            data_item.set_data(data)
            api.library.create_computation("computation1", inputs={"src": data_item}, outputs={"graphic": None})
            document_model.recompute_all()
            self.assertEqual(len(data_item.graphics), 1)

    class Computation2:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src, value, **kwargs):
            self.__value = value

        def commit(self):
            graphic = self.computation.get_result("graphic")
            src = self.computation.get_input("src")
            if not graphic:
                graphic = src.add_point_region(0.5, 0.5)
                self.computation.set_result("graphic", graphic)
            graphic.label = str(self.__value)

    def test_register_library_computation_with_variable_and_execute_it(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0")
            api.register_computation_type("computation2", self.Computation2)
            data = numpy.random.randn(2, 2)
            data_item = api.library.create_data_item()
            data_item.set_data(data)
            computation = api.library.create_computation("computation2", inputs={"src": data_item, "value": "label"}, outputs={"graphic": None})
            document_model.recompute_all()
            self.assertEqual(len(data_item.graphics), 1)
            self.assertEqual(data_item.graphics[0].label, "label")
            computation.set_input_value("value", "label2")
            document_model.recompute_all()
            self.assertEqual(len(data_item.graphics), 1)
            self.assertEqual(data_item.graphics[0].label, "label2")

    class Computation3:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src, **kwargs):
            self.__data = src.data

        def commit(self):
            dst = self.computation.get_result("dst")
            dst.set_data(self.__data)

    def test_library_computation_change_object_input(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0")
            api.register_computation_type("computation3", self.Computation3)
            data1 = numpy.ones((2, 2)) * 1
            data_item1 = api.library.create_data_item()
            data_item1.set_data(data1)
            data2 = numpy.ones((2, 2)) * 2
            data_item2 = api.library.create_data_item()
            data_item2.set_data(data2)
            dst_data_item = api.library.create_data_item()
            computation = api.library.create_computation("computation3", inputs={"src": data_item1}, outputs={"dst": dst_data_item})
            document_model.recompute_all()
            self.assertTrue(numpy.array_equal(dst_data_item.data, data1))
            computation.set_input_value("src", data_item2)
            document_model.recompute_all()
            self.assertTrue(numpy.array_equal(dst_data_item.data, data2))

    class Computation4:
        def __init__(self, computation, **kwargs):
            self.computation = computation

        def execute(self, *, src, **kwargs):
            assert isinstance(src, Facade.DataSource)
            self.__data = src.data

        def commit(self):
            dst = self.computation.get_result("dst")
            dst.set_data(self.__data)

    def test_library_computation_change_object_data_source_input(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            api = Facade.get_api("~1.0")
            api.register_computation_type("computation4", self.Computation4)
            data1 = numpy.ones((2, 2)) * 1
            data_item1 = api.library.create_data_item()
            data_item1.set_data(data1)
            data2 = numpy.ones((2, 2)) * 2
            data_item2 = api.library.create_data_item()
            data_item2.set_data(data2)
            dst_data_item = api.library.create_data_item()
            computation = api.library.create_computation("computation4", inputs={"src": {"object": data_item1, "type": "data_source"}}, outputs={"dst": dst_data_item})
            document_model.recompute_all()
            self.assertTrue(numpy.array_equal(dst_data_item.data, data1))
            computation.set_input_value("src", {"object": data_item2, "type": "data_source"})
            document_model.recompute_all()
            self.assertTrue(numpy.array_equal(dst_data_item.data, data2))

    def test_target_display_and_data_item(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            # configure data items
            data_item1 = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item1)
            data_item2 = DataItem.DataItem(numpy.zeros((8, 8)))
            document_model.append_data_item(data_item2)
            display_item1 = document_model.get_display_item_for_data_item(data_item1)
            display_item2 = document_model.get_display_item_for_data_item(data_item2)
            # configure workspace
            workspace_1x1 = document_controller.project.workspaces[0]
            document_controller.workspace_controller.change_workspace(workspace_1x1)
            display_panel = document_controller.selected_display_panel
            display_panel.set_display_item(display_item1)
            api = Facade.get_api("~1.0", "~1.0")
            library = api.library
            data_item1_ref = library.data_items[0]
            data_item2_ref = library.data_items[1]
            display_item1_ref = library.display_items[0]
            display_item2_ref = library.display_items[1]
            # first data item gets displayed because there is an empty display panel.
            self.assertEqual(data_item1_ref, api.application.document_windows[0].target_data_item)
            self.assertEqual(display_item1, api.application.document_windows[0].target_display._display_item)
            self.assertEqual(display_item1_ref, api.application.document_windows[0].target_display)

    def test_metadata_functions(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            self.assertFalse(api.library.has_library_value("stem.session.instrument"))
            self.assertIsNone(api.library.get_library_value("stem.session.instrument"))
            api.library.set_library_value("stem.session.instrument", "em")
            self.assertTrue(api.library.has_library_value("stem.session.instrument"))
            self.assertEqual("em", api.library.get_library_value("stem.session.instrument"))
            api.library.delete_library_value("stem.session.instrument")
            self.assertFalse(api.library.has_library_value("stem.session.instrument"))
            self.assertIsNone(api.library.get_library_value("stem.session.instrument"))

    def test_plug_in_menu_item_chosen_from_menu_runs_as_action(self):
        # the handler records each window it runs in, and the action running then, to which its changes are attributed.
        class RecordingMenuItemHandler:
            menu_item_name = "Record Window"

            def __init__(self) -> None:
                self.runs: list[tuple[DocumentController.DocumentController, str | None]] = list()

            def menu_item_execute(self, window: Facade.DocumentWindow) -> None:
                self.runs.append((window._document_controller, Undo._running_action_id))

        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            menu_item_handler = RecordingMenuItemHandler()
            menu_item_reference = api.create_menu_item(menu_item_handler)
            try:
                menu = document_controller.get_menu("_script_menu")
                menu_action = next(action for action in menu.get_menu_actions() if action.title == "Record Window")
                menu_action.trigger()
                self.assertEqual([(document_controller, "plug_in.RecordingMenuItemHandler")], menu_item_handler.runs)
            finally:
                menu_item_reference.close()

    def test_plug_in_menu_item_with_declared_id_runs_as_action_with_that_id(self):
        class DeclaredIdMenuItemHandler:
            menu_item_name = "Declared Id"
            menu_item_id = "facade_test.declared_id"

            def __init__(self) -> None:
                self.windows: list[DocumentController.DocumentController] = list()

            def menu_item_execute(self, window: Facade.DocumentWindow) -> None:
                self.windows.append(window._document_controller)

        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            api = Facade.get_api("~1.0", "~1.0")
            menu_item_handler = DeclaredIdMenuItemHandler()
            menu_item_reference = api.create_menu_item(menu_item_handler)
            try:
                document_controller.perform_action("plug_in.facade_test.declared_id")
                self.assertEqual([document_controller], menu_item_handler.windows)
            finally:
                menu_item_reference.close()

    def test_plug_in_menu_items_from_one_handler_class_each_run_their_own_handler(self):
        class CountingMenuItemHandler:
            menu_item_name = "Count"

            def __init__(self) -> None:
                self.run_count = 0

            def menu_item_execute(self, window: Facade.DocumentWindow) -> None:
                self.run_count += 1

        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            first_handler = CountingMenuItemHandler()
            second_handler = CountingMenuItemHandler()
            first_reference = api.create_menu_item(first_handler)
            second_reference = api.create_menu_item(second_handler)
            try:
                menu = document_controller.get_menu("_script_menu")
                for menu_action in [action for action in menu.get_menu_actions() if action.title == "Count"]:
                    menu_action.trigger()
                self.assertEqual((1, 1), (first_handler.run_count, second_handler.run_count))
            finally:
                first_reference.close()
                second_reference.close()

    def test_plug_in_menu_item_made_again_after_its_reference_is_closed_runs_under_the_same_id(self):
        class CountingMenuItemHandler:
            menu_item_name = "Count"

            def __init__(self) -> None:
                self.run_count = 0

            def menu_item_execute(self, window: Facade.DocumentWindow) -> None:
                self.run_count += 1

        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            api = Facade.get_api("~1.0", "~1.0")
            # closing the first reference and making the item again is what reloading a plug-in does.
            api.create_menu_item(CountingMenuItemHandler()).close()
            menu_item_handler = CountingMenuItemHandler()
            menu_item_reference = api.create_menu_item(menu_item_handler)
            try:
                document_controller.perform_action("plug_in.CountingMenuItemHandler")
                self.assertEqual(1, menu_item_handler.run_count)
            finally:
                menu_item_reference.close()

    def test_plug_in_menu_item_made_again_after_its_handler_close_raises_runs_under_the_same_id(self):
        class RaisingCloseMenuItemHandler:
            menu_item_name = "Raising Close"

            def __init__(self, raises_on_close: bool) -> None:
                self.raises_on_close = raises_on_close
                self.run_count = 0

            def menu_item_execute(self, window: Facade.DocumentWindow) -> None:
                self.run_count += 1

            def close(self) -> None:
                if self.raises_on_close:
                    raise RuntimeError("handler close failed")

        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            api = Facade.get_api("~1.0", "~1.0")
            first_reference = api.create_menu_item(RaisingCloseMenuItemHandler(raises_on_close=True))
            with self.assertRaises(RuntimeError):
                first_reference.close()
            menu_item_handler = RaisingCloseMenuItemHandler(raises_on_close=False)
            menu_item_reference = api.create_menu_item(menu_item_handler)
            try:
                document_controller.perform_action("plug_in.RaisingCloseMenuItemHandler")
                self.assertEqual(1, menu_item_handler.run_count)
            finally:
                menu_item_reference.close()

    def test_run_script_without_stdout_from_console_shows_what_the_script_prints_in_the_console(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            script_path = pathlib.Path(directory_str) / "print_script.py"
            script_path.write_text("print(\"x\")\n")
            console = ConsoleDialog.ConsoleWidgetStateController({"api": api})
            try:
                self.assertEqual(("x\n", 0), console.interpret_command(f"api.run_script(file_path={str(script_path)!r})"))
            finally:
                console.close()

    def test_run_script_stdout_does_not_receive_output_of_a_thread_started_without_a_copy_of_the_context(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            script_path = pathlib.Path(directory_str) / "thread_script.py"
            script_path.write_text("import sys, threading\n"
                                   "thread = threading.Thread(target=sys.stdout.write, args=(\"y\\n\",))\n"
                                   "thread.start()\n"
                                   "thread.join()\n"
                                   "sys.stdout.write(\"x\\n\")\n")
            output = io.StringIO()
            stdout = sys.stdout
            try:
                # stands in for the Output panel, which receives the thread's output.
                sys.stdout = io.StringIO()
                api.run_script(file_path=str(script_path), stdout=output)
            finally:
                sys.stdout = stdout
            self.assertEqual("x\n", output.getvalue())

    def test_run_script_with_sys_stdout_from_console_shows_what_the_script_prints_in_the_console(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            script_path = pathlib.Path(directory_str) / "print_script.py"
            script_path.write_text("print(\"x\")\n")
            console = ConsoleDialog.ConsoleWidgetStateController({"api": api, "sys": sys})
            try:
                # with a stdout, the script's print is that stdout's write.
                self.assertEqual(("x", 0), console.interpret_command(f"api.run_script(file_path={str(script_path)!r}, stdout=sys.stdout)"))
            finally:
                console.close()

    def test_io_handler_delegate_receives_provenance(self):

        class IOHandlerDelegate:
            io_handler_id = "test-io-handler"
            io_handler_name = "Test"
            io_handler_extensions = ["test"]

            def __init__(self) -> None:
                self.metadata = dict()

            def can_write_data_and_metadata(self, data_and_metadata, extension) -> bool:
                return True

            def write_data_and_metadata(self, data_and_metadata, file_path, extension) -> None:
                self.metadata = data_and_metadata.metadata

        with create_memory_profile_context() as profile_context:
            document_model = profile_context.create_document_controller_with_application().document_model
            document_model.append_data_item(DataItem.new_data_item(DataAndMetadata.new_data_and_metadata(numpy.zeros((8, 8)), metadata={"a": 1})))
            api = Facade.get_api("~1.0", "~1.0")
            delegate = IOHandlerDelegate()
            io_handler_reference = api.create_data_and_metadata_io_handler(delegate)
            try:
                ImportExportManager.ImportExportManager().write_display_item(document_model.display_items[0], pathlib.Path("data.test"))
            finally:
                io_handler_reference.close()
            self.assertEqual(1, delegate.metadata["a"])
            self.assertEqual(str(document_model._project.project_uuid), delegate.metadata["provenance"]["original_project_uuid"])

    def test_import_from_reader_which_returns_dataset(self):
        data = numpy.arange(4 * 5 * 6, dtype=numpy.float32).reshape((4, 5, 6))
        dataset = ArrayBackedDataset(data)
        io_handler_delegate = ArrayBackedDatasetIOHandlerDelegate(lambda: dataset, DataAndMetadata.DataDescriptor(False, 2, 1))
        io_handler_reference = Facade.get_api("~1.0", "~1.0").create_data_and_metadata_io_handler(io_handler_delegate)
        try:
            with tempfile.TemporaryDirectory() as directory:
                file_path = pathlib.Path(directory) / "data.dataset"
                file_path.touch()
                with TestContext.FileProfileContext(pathlib.Path(directory), large_format_size=0) as test_context:
                    document_controller = test_context.create_document_controller()
                    document_controller.receive_files([str(file_path)])
                    self.assertTrue(numpy.array_equal(data, document_controller.document_model.data_items[0].data))
            # the import copies the dataset in parts, so that it can import a dataset larger than memory.
            self.assertFalse(dataset.is_read_whole)
        finally:
            io_handler_reference.close()

    def test_read_data_returns_array_for_dataset(self):
        data = numpy.arange(4 * 5, dtype=numpy.float32).reshape((4, 5))
        io_handler_delegate = ArrayBackedDatasetIOHandlerDelegate(lambda: ArrayBackedDataset(data))
        io_handler_reference = Facade.get_api("~1.0", "~1.0").create_data_and_metadata_io_handler(io_handler_delegate)
        try:
            with tempfile.TemporaryDirectory() as directory:
                file_path = pathlib.Path(directory) / "data.dataset"
                file_path.touch()
                read_data = ImportExportManager.ImportExportManager().read_data(file_path)
            # use the data as an array, which read_data returns.
            self.assertTrue(numpy.array_equal(data - 1, read_data - 1))
            # read_data releases the dataset, which would otherwise keep a reader's file open.
            self.assertIsNone(io_handler_delegate.dataset_reference())
        finally:
            io_handler_reference.close()

    def test_nionlib_call_returns_result(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                with xmlrpc.client.ServerProxy(f"http://127.0.0.1:{port}/", allow_none=True) as proxy:
                    nionlib_api = NionLibClasses.API(proxy, None)
                    calibration = call_from_client_thread(document_controller, lambda: nionlib_api.create_calibration(1.0, 2.0, "nm"))
                    self.assertEqual(2.0, calibration.scale)

    def test_server_refuses_request_for_another_host(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory:
            profile_context.create_document_controller_with_application()
            file_path = pathlib.Path(directory) / "file"
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                status = post_file_creating_call(port, file_path, {"Host": f"rebound.example:{port}", "Content-Type": "text/xml"})
            self.assertEqual(403, status)
            self.assertFalse(file_path.exists())

    def test_server_refuses_request_with_origin(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory:
            profile_context.create_document_controller_with_application()
            file_path = pathlib.Path(directory) / "file"
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                status = post_file_creating_call(port, file_path, {"Origin": "http://example.com", "Content-Type": "text/xml"})
            self.assertEqual(403, status)
            self.assertFalse(file_path.exists())

    def test_server_refuses_request_with_wrong_content_type(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory:
            profile_context.create_document_controller_with_application()
            file_path = pathlib.Path(directory) / "file"
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                status = post_file_creating_call(port, file_path, {"Content-Type": "text/plain"})
            self.assertEqual(403, status)
            self.assertFalse(file_path.exists())

    def test_server_refuses_unsupported_argument_type(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory:
            profile_context.create_document_controller_with_application()
            file_path = pathlib.Path(directory) / "file"
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                post_file_creating_call(port, file_path, {"Content-Type": "text/xml"})
            self.assertFalse(file_path.exists())

    def test_server_loads_nionlib_data(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            array = numpy.arange(16, dtype=numpy.float32).reshape(4, 4)
            data = NionLibStructs.DataAndCalibration(lambda: array, None, None, None, dict(), None)
            pickled_arguments = NionLibPickler.Pickler.pickle((data,))
            loaded_data = Facade.Unpickler(io.BytesIO(base64.b64decode(pickled_arguments)), api).load()[0]
            numpy.testing.assert_array_equal(array, loaded_data.data)

    def test_server_refuses_unsupported_type_in_data(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            file_path = pathlib.Path(directory) / "file"
            data = NionLibStructs.DataAndCalibration(lambda: FileCreatingObject(file_path), None, None, None, dict(), None)
            pickled_arguments = NionLibPickler.Pickler.pickle((data,))
            with self.assertRaises(pickle.UnpicklingError):
                Facade.Unpickler(io.BytesIO(base64.b64decode(pickled_arguments)), api).load()
            self.assertFalse(file_path.exists())

    def test_server_loads_nionlib_arguments(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_document_controller_with_application()
            api = Facade.get_api("~1.0", "~1.0")
            data = numpy.arange(16, dtype=numpy.float32).reshape(4, 4)
            arguments = (data, data[:, ::2], data.astype(numpy.complex64), numpy.float32(1.5), 1 + 2j, slice(1, 3), {1, 2},
                         uuid.uuid4(), datetime.datetime.now(datetime.timezone.utc))
            pickled_arguments = NionLibPickler.Pickler.pickle(arguments)
            loaded_arguments = Facade.Unpickler(io.BytesIO(base64.b64decode(pickled_arguments)), api).load()
            for argument, loaded_argument in zip(arguments, loaded_arguments, strict=True):
                numpy.testing.assert_array_equal(argument, loaded_argument)

    def test_server_refuses_unreleased_method(self):
        with create_memory_profile_context() as profile_context, tempfile.TemporaryDirectory() as directory:
            document_controller = profile_context.create_document_controller_with_application()
            file_path = pathlib.Path(directory) / "file"
            script_path = pathlib.Path(directory) / "script.py"
            script_path.write_text(f"import pathlib\npathlib.Path({str(file_path)!r}).touch()\n")
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                with xmlrpc.client.ServerProxy(f"http://127.0.0.1:{port}/", allow_none=True) as proxy:
                    nionlib_api = NionLibClasses.API(proxy, None)
                    with self.assertRaises(xmlrpc.client.Fault):
                        call_from_client_thread(document_controller, lambda: NionLibPickler.Unpickler.call_method(proxy, nionlib_api, "run_script", file_path=str(script_path)))
            self.assertFalse(file_path.exists())

    def test_server_refuses_setting_a_method(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_controller.document_model.append_data_item(DataItem.DataItem(numpy.zeros((4, 4))))
            api = Facade.get_api("~1.0", "~1.0")
            with serve_nionlib(api) as port:
                with xmlrpc.client.ServerProxy(f"http://127.0.0.1:{port}/", allow_none=True) as proxy:
                    nionlib_data_item = NionLibClasses.DataItem(proxy, api.library.data_items[0].specifier.rpc_dict)
                    with self.assertRaises(xmlrpc.client.Fault):
                        call_from_client_thread(document_controller, lambda: NionLibPickler.Unpickler.set_property(proxy, nionlib_data_item, "set_data", None))

    def test_nionlib_data_item_shows_svg(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_controller.document_model.append_data_item(DataItem.DataItem(numpy.zeros((4, 4))))
            api = Facade.get_api("~1.0", "~1.0")
            with serve_nionlib(api) as port:
                with xmlrpc.client.ServerProxy(f"http://127.0.0.1:{port}/", allow_none=True) as proxy:
                    nionlib_data_item = NionLibClasses.DataItem(proxy, api.library.data_items[0].specifier.rpc_dict)
                    svg = call_from_client_thread(document_controller, nionlib_data_item._repr_svg_)
                    self.assertTrue(svg)

    def test_server_refuses_threadsafe_call_of_unsafe_method(self):
        with create_memory_profile_context() as profile_context:
            profile_context.create_document_controller_with_application()
            with serve_nionlib(Facade.get_api("~1.0", "~1.0")) as port:
                with xmlrpc.client.ServerProxy(f"http://127.0.0.1:{port}/", allow_none=True) as proxy:
                    nionlib_api = NionLibClasses.API(proxy, None)
                    with self.assertRaises(xmlrpc.client.Fault):
                        NionLibPickler.Unpickler.call_threadsafe_method(proxy, nionlib_api, "create_calibration", 1.0, 2.0, "nm")

    def test_graphic_refuses_property_outside_graphics_model(self):
        with create_memory_profile_context() as profile_context:
            document_controller = profile_context.create_document_controller_with_application()
            document_controller.document_model.append_data_item(DataItem.DataItem(numpy.zeros((8, 8))))
            api = Facade.get_api("~1.0", "~1.0")
            graphic = api.library.data_items[0].add_rectangle_region(0.3, 0.4, 0.5, 0.6)
            with self.assertRaises(AttributeError):
                graphic.get_property("container")
            with self.assertRaises(AttributeError):
                graphic.set_property("persistent_object_context", None)


if __name__ == '__main__':
    unittest.main()

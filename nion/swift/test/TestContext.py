# system libraries
import asyncio
import functools
import gc
import json
import logging
import pathlib
import shutil
import time
import types
import typing
import unittest
import uuid
import weakref

# local libraries
from nion.swift import Application
from nion.swift import DocumentController
from nion.swift.model import Cache
from nion.swift.model import Changes
from nion.swift.model import DataItem
from nion.swift.model import DisplayItem
from nion.swift.model import DocumentModel
from nion.swift.model import Feature
from nion.swift.model import FileStorageSystem
from nion.swift.model import HDF5Handler
from nion.swift.model import NDataHandler
from nion.swift.model import Persistence
from nion.swift.model import Profile
from nion.swift.model import StorageHandler
from nion.swift.model import Symbolic
from nion.ui import TestUI
from nion.utils import Event
from nion.utils import ReferenceCounting
from nion.utils import Registry


# the components which were registered when the test began, so that end_leaks can find those which the test left registered.
_components_registered_before_test: set[object] = set()


def begin_leaks() -> None:
    global _components_registered_before_test
    # a test which failed before end_leaks leaves objects frozen, so release and collect them first.
    if gc.get_freeze_count():
        gc.unfreeze()
        gc.collect()
    # freeze the existing objects so that the collection in end_leaks visits only those which the test creates.
    gc.freeze()
    _components_registered_before_test = set(Registry.ComponentManager()._component_types)
    Cache.ThumbnailCache.count = 0
    NDataHandler.NDataHandler.count = 0
    HDF5Handler.HDF5Handler.count = 0
    HDF5Handler.HDF5FileEntry._open_count = 0
    Persistence.PersistentObjectProxy.count = 0
    Persistence.PersistentObjectReference.count = 0
    Persistence.PersistentObject.count = 0
    ReferenceCounting.ReferenceCounted.count = 0
    Changes.UndeleteLog.count = 0
    DataItem.DataItem._data_count = 0
    Symbolic.BoundItemBase.count = 0


def end_leaks(test_case: unittest.TestCase) -> None:
    gc.collect()  # force garbage collection before checking counts
    # unfreeze before the checks, so that a failing check does not leave the earlier objects frozen.
    gc.unfreeze()
    # empty the record of refused deletes before the checks, so that a failing check doesn't leave them to later tests.
    unused_data_file_paths = set(StorageHandler._unused_data_file_paths)
    StorageHandler._unused_data_file_paths.clear()
    test_case.assertEqual(set(), unused_data_file_paths)
    test_case.assertEqual(0, Symbolic.BoundItemBase.count)
    test_case.assertEqual(0, Cache.ThumbnailCache.count)
    test_case.assertEqual(0, NDataHandler.NDataHandler.count)
    test_case.assertEqual(0, HDF5Handler.HDF5Handler.count)
    test_case.assertEqual(0, HDF5Handler.HDF5FileEntry._open_count)
    test_case.assertEqual(0, len(DocumentModel.MappedItemManager().item_map.items()))
    test_case.assertEqual(0, Persistence.PersistentObjectProxy.count)
    test_case.assertEqual(0, Persistence.PersistentObjectReference.count)
    test_case.assertEqual(0, Persistence.PersistentObject.count)
    test_case.assertEqual(0, ReferenceCounting.ReferenceCounted.count)
    test_case.assertEqual(0, DisplayItem.DisplayValues._count)
    test_case.assertEqual(0, Changes.UndeleteLog.count)
    test_case.assertEqual(set(), set(Registry.ComponentManager()._component_types) - _components_registered_before_test)
    # the next assert is very aggressive, particularly difficult to satisfy with async/threading (histogram).
    # test_case.assertEqual(0, DataItem.DataItem._data_count)


def convert_tuples_to_lists(i: typing.Any) -> typing.Any:
    itype = type(i)
    if itype == dict:
        return {k: convert_tuples_to_lists(v) for k, v in i.items()}
    elif itype == list or itype == tuple:
        return [convert_tuples_to_lists(v) for v in i]
    return i


def _deinitialize_application(app: Application.Application) -> None:
    """Deinitialize an application which a test created, and leave its profile to the profile context which owns it."""
    app._set_profile_for_test(None)
    app.deinitialize()


class TestSetup:
    def __init__(self, set_global: bool = False) -> None:
        self.app = Application.Application(TestUI.UserInterface(), set_global=set_global)
        # the finalizer must not refer to self, so it reaches the application through this local.
        app = self.app
        event_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(event_loop)

        def finalize() -> None:
            _deinitialize_application(app)
            event_loop.stop()
            event_loop.run_forever()
            asyncio.set_event_loop(None)
            event_loop.close()

        weakref.finalize(self, finalize)


class MemoryProfileContext:
    # used for testing

    def __init__(self, *, threaded_display: bool = False) -> None:
        # the thumbnail cache is shared by each project loaded from this context, so it persists across reloads.
        self.thumbnail_cache = Cache.ThumbnailCache(None)
        self.__threaded_display = threaded_display

        self.profile_properties = dict()
        self.__storage_system = FileStorageSystem.MemoryPersistentStorageSystem(library_properties=self.profile_properties)
        self.__storage_system.load_properties()

        # these contain the data for each project.
        self.x_project_properties = dict()
        self.x_data_properties_map = dict()
        self.x_data_map = dict()
        self.x_trash_map = dict()

        # these contain the data for the first created project. they also facilitate legacy project testing.
        self.project_uuid = None
        self.project_properties = None
        self.data_properties_map = None
        self.data_map = None
        self.trash_map = None

        self._test_data_read_event = Event.Event()
        self.__profile = None

        self.__items_exit: list[typing.Callable[[], None]] = [self.thumbnail_cache.close]

        self.__ui = TestUI.UserInterface()


    def reset_profile(self):
        self.__profile = None
        self.profile_properties.clear()
        self.project_uuid = None
        self.project_properties = None
        self.data_properties_map = None
        self.data_map = None
        self.trash_map = None

    def reload(self):
        self.profile_properties = convert_tuples_to_lists(self.profile_properties)
        self.x_project_properties = convert_tuples_to_lists(self.x_project_properties)
        self.x_data_properties_map = convert_tuples_to_lists(self.x_data_properties_map)
        self.x_data_map = convert_tuples_to_lists(self.x_data_map)
        self.x_trash_map = convert_tuples_to_lists(self.x_trash_map)

    def create_legacy_project(self) -> None:
        """Create a legacy project."""
        self.project_uuid = uuid.uuid4()
        self.project_properties = self.x_project_properties[self.project_uuid] = {"uuid": str(self.project_uuid)}
        self.data_properties_map = self.x_data_properties_map[self.project_uuid] = dict()
        self.data_map = self.x_data_map[self.project_uuid] = dict()
        self.trash_map = self.x_trash_map[self.project_uuid] = dict()

    def create_profile(self, add_project: bool = True) -> Profile.Profile:
        class CacheFactory(Cache.CacheFactory):
            def __init__(self, cache: Cache.ThumbnailCache) -> None:
                self.cache = cache

            def create_cache(self) -> Cache.ThumbnailCache:
                return self.cache

            def release_cache(self, cache: Cache.ThumbnailCache) -> None:
                pass

        if not self.__profile:
            library_properties = {"version": FileStorageSystem.PROFILE_VERSION}
            storage_system = self.__storage_system
            storage_system.set_library_properties(library_properties)
            profile = Profile.Profile(asyncio.get_event_loop(), storage_system=storage_system, cache_factory=CacheFactory(self.thumbnail_cache), threaded_display=self.__threaded_display)
            profile.storage_system = storage_system
            profile.profile_context = self
            if add_project:
                add_project_memory(profile, self.project_uuid)
            self.__profile = profile
            self.__items_exit.append(profile.close)
            return profile
        else:
            storage_system = self.__storage_system
            storage_system.load_properties()
            profile = Profile.Profile(asyncio.get_event_loop(), storage_system=storage_system, cache_factory=CacheFactory(self.thumbnail_cache), threaded_display=self.__threaded_display)
            profile.storage_system = storage_system
            profile.profile_context = self
            self.__items_exit.append(profile.close)
            return profile

    @property
    def profile(self) -> typing.Optional[Profile.Profile]:
        return self.__profile

    def create_document_model(self, *, project_index: int = 0, auto_close: bool = True) -> DocumentModel.DocumentModel:
        profile = self.create_profile()
        profile.read_profile()
        project_reference = profile.project_references[project_index]
        profile.read_project(project_reference)
        document_model = project_reference.document_model
        document_model._profile_for_test = profile
        if auto_close:
            document_model.add_ref()
            self.__items_exit.append(document_model.remove_ref)
        return document_model

    def create_document_controller(self, *, auto_close: bool = True) -> DocumentController.DocumentController:
        document_model = self.create_document_model(auto_close=False)
        document_controller = DocumentController.DocumentController(self.__ui, document_model, workspace_id="library")
        if auto_close:
            self.__items_exit.append(document_controller.close)
        return document_controller

    def create_secondary_document_controller(self, document_model: DocumentModel.DocumentModel, *, auto_close: bool = True) -> DocumentController.DocumentController:
        document_controller = DocumentController.DocumentController(self.__ui, document_model, workspace_id="library")
        if auto_close:
            self.__items_exit.append(document_controller.close)
        return document_controller

    def create_document_controller_with_application(self, *, auto_close: bool = True) -> DocumentController.DocumentController:
        app = Application.Application(self.__ui, set_global=False)
        self.__items_exit.append(functools.partial(_deinitialize_application, app))
        document_model = self.create_document_model(auto_close=False)
        document_controller = app.create_document_controller(document_model, "library")
        if auto_close:
            self.__items_exit.append(document_controller.close)
        self.__app = app  # hold a reference
        app._set_document_model(document_model)  # required to allow API to find document model
        return document_controller

    def create_application(self) -> Application.Application:
        app = Application.Application(self.__ui, set_global=False)
        self.__items_exit.append(functools.partial(_deinitialize_application, app))
        self.__app = app  # hold a reference
        return app

    def __enter__(self):
        return self

    def __exit__(self, type_, value, traceback):
        self.close()

    def close(self) -> None:
        for item in reversed(self.__items_exit):
            item()
        self.__items_exit = list()
        self.__app = None


class FileProfileContext:
    """A profile context which stores its profile and projects as files in a workspace directory.

    Tests use it where memory storage would hide a defect, e.g. memory storage returns the stored array itself, so an in-place
    write to it looks persisted. The workspace directory is __Test in base_directory, and it is removed on close unless no_remove
    is set. Projects read through this context store data above large_format_size bytes in HDF5 and smaller data in ndata, and
    close a data file once it has been idle for idle_file_delay by the clock.
    """

    def __init__(self, base_directory: pathlib.Path, no_remove: bool = False, *, large_format_size: int = FileStorageSystem.DEFAULT_LARGE_FORMAT_SIZE,
                 idle_file_delay: float = FileStorageSystem.DEFAULT_IDLE_FILE_DELAY, clock: typing.Callable[[], float] | None = None) -> None:
        self.project_storage_settings = FileStorageSystem.ProjectStorageSettings(large_format_size=large_format_size, idle_file_delay=idle_file_delay, _test_clock=clock or time.monotonic)
        self.workspace_dir = base_directory / "__Test"
        self.profiles_dir = base_directory / "__Test" / "Profiles"
        self.projects_dir = base_directory / "__Test" / "Projects"
        if self.workspace_dir.exists():
            shutil.rmtree(self.workspace_dir)
        Cache.db_make_directory_if_needed(self.workspace_dir)
        Cache.db_make_directory_if_needed(self.profiles_dir)
        Cache.db_make_directory_if_needed(self.projects_dir)
        self.__profile: Profile.Profile | None = None
        self.__no_remove = no_remove
        self.__items_exit: list[typing.Callable[[], None]] = list()
        self.__ui = TestUI.UserInterface()
        self.__app: Application.Application | None = None

    def create_profile(self, *, profile_name: str | None = None, project_name: str | None = None, project_data_name: str | None = None) -> Profile.Profile:
        if not self.__profile:
            profile_path = self.profiles_dir / pathlib.Path(profile_name or "Profile").with_suffix(".nsprof")
            profile_json = json.dumps({"version": FileStorageSystem.PROFILE_VERSION, "uuid": str(uuid.uuid4())})
            profile_path.write_text(profile_json, "utf-8")
            project_path = self.projects_dir / pathlib.Path(project_name or "Project").with_suffix(".nsproj")
            project_uuid = uuid.uuid4()
            project_data_json = json.dumps({"version": FileStorageSystem.PROJECT_VERSION, "uuid": str(project_uuid), "project_data_folders": [project_data_name or "Data"]})
            project_path.write_text(project_data_json, "utf-8")
            storage_system = FileStorageSystem.make_file_persistent_storage_system(profile_path)
            storage_system.load_properties()
            profile = Profile.Profile(asyncio.get_event_loop(), storage_system=storage_system, cache_factory=Cache.DbCacheFactory(self.profiles_dir, "X"), project_storage_settings=self.project_storage_settings)
            profile.storage_system = storage_system
            profile.profile_context = self
            profile.add_project_index(project_path)
            self.__profile = profile
            self.__items_exit.append(profile.close)
            return profile
        else:
            profile_path = self.profiles_dir / pathlib.Path(profile_name or "Profile").with_suffix(".nsprof")
            storage_system = FileStorageSystem.make_file_persistent_storage_system(profile_path)
            storage_system.load_properties()
            profile = Profile.Profile(asyncio.get_event_loop(), storage_system=storage_system, cache_factory=Cache.DbCacheFactory(self.profiles_dir, "X"), project_storage_settings=self.project_storage_settings)
            profile.storage_system = storage_system
            profile.profile_context = self
            self.__items_exit.append(profile.close)
            return profile

    def create_document_model(self, auto_close: bool = False, project_name: str | None = None, project_data_name: str | None = None) -> DocumentModel.DocumentModel:
        profile = self.create_profile(project_name=project_name, project_data_name=project_data_name)
        profile.read_profile()
        project_reference = profile.project_references[0]
        profile.read_project(project_reference)
        document_model = project_reference.document_model
        document_model._profile_for_test = profile
        if auto_close:
            document_model.add_ref()
            self.__items_exit.append(document_model.remove_ref)
        return document_model

    def create_document_controller(self, *, auto_close: bool = True) -> DocumentController.DocumentController:
        document_model = self.create_document_model(auto_close=False)
        document_controller = DocumentController.DocumentController(self.__ui, document_model, workspace_id="library")
        if auto_close:
            self.__items_exit.append(document_controller.close)
        return document_controller

    def create_document_controller_with_application(self, *, auto_close: bool = True) -> DocumentController.DocumentController:
        app = Application.Application(self.__ui, set_global=False)
        self.__items_exit.append(functools.partial(_deinitialize_application, app))
        document_model = self.create_document_model(auto_close=False)
        document_controller = app.create_document_controller(document_model, "library")
        if auto_close:
            self.__items_exit.append(document_controller.close)
        self.__app = app  # hold a reference
        app._set_document_model(document_model)  # required to allow API to find document model
        return document_controller

    def reset_profile(self) -> None:
        self.__profile = None

    @property
    def _file_handler_factories(self) -> typing.Sequence[StorageHandler.StorageHandlerFactoryLike]:
        # factories of handlers which belong to no project storage, for files which a test reads or writes directly.
        return [NDataHandler.NDataHandlerFactory(), HDF5Handler.HDF5HandlerFactory()]

    def __enter__(self) -> typing.Self:
        return self

    def __exit__(self, type_: type[BaseException] | None, value: BaseException | None, traceback: types.TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        for item in reversed(self.__items_exit):
            item()
        self.__items_exit = list()
        self.__profile = None
        self.__app = None
        if self.__no_remove:
            logging.debug("rmtree %s", self.workspace_dir)
        else:
            shutil.rmtree(self.workspace_dir)


class MemoryProjectReference(Profile.ProjectReference):
    type = "project_memory"
    index = 1000

    def __init__(self, d: typing.Optional[typing.Dict[str, typing.Any]] = None, make_storage_error: bool = False, valid: bool = True):
        super().__init__(self.__class__.type)
        self.define_property("_path", hidden=True)
        self.__d = d or dict()
        self.__make_storage_error = make_storage_error
        self.__valid = valid
        self._path = str(MemoryProjectReference.index)  # represents the "file path" of the memory project, unique for each project reference
        MemoryProjectReference.index += 1

    @property
    def _path(self) -> str | None:
        return typing.cast(str | None, self._get_persistent_property_value("_path"))

    @_path.setter
    def _path(self, value: str | None) -> None:
        self._set_persistent_property_value("_path", value)

    @property
    def is_valid(self) -> bool:
        return self.__valid

    @property
    def project_reference_parts(self) -> typing.Tuple[str]:
        return ("memory", self._path)

    def make_storage(self, profile_context: typing.Optional[MemoryProfileContext], project_storage_settings: FileStorageSystem.ProjectStorageSettings | None = None) -> typing.Optional[Persistence.PersistentStorageInterface]:
        if self.__make_storage_error:
            raise Exception("make_storage_error")
        return FileStorageSystem.make_memory_project_storage_system(profile_context, self.project_uuid, self.__d)

    def _upgrade_project_storage_system(self, project_storage_system: Persistence.PersistentStorageInterface) -> Profile.ProjectReference:
        new_project_reference = MemoryProjectReference()
        new_project_reference.project_uuid = uuid.uuid4()
        return new_project_reference


def create_memory_context() -> MemoryProfileContext:
    return MemoryProfileContext()


def add_project_memory(profile: Profile.Profile, _uuid: uuid.UUID = None, load: bool = True, d: typing.Dict = None, make_storage_error: bool = False, make_uuid_error: bool = False, valid: bool = True) -> Profile.ProjectReference:
    if make_uuid_error:
        d = d or dict()
        d["uuid"] = 999
    project_reference = MemoryProjectReference(d, make_storage_error, valid)
    project_reference.project_uuid = _uuid or uuid.uuid4()
    return profile.add_project_reference(project_reference, load)


def project_reference_factory(type: typing.Type) -> typing.Optional[Profile.ProjectReference]:
    if type == MemoryProjectReference.type:
        return MemoryProjectReference()
    return None


Profile.project_reference_factory_hook = project_reference_factory

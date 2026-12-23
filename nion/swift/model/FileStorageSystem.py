from __future__ import annotations

import abc
import contextlib
import copy
import dataclasses
import datetime
import gettext
import json
import logging
import traceback

import numpy
import numpy.typing
import os.path
import pathlib
import shutil
import threading
import time
import typing
import uuid

from nion.data import DataAndMetadata
from nion.swift.model import DataItem
from nion.swift.model import HDF5Handler
from nion.swift.model import Migration
from nion.swift.model import Model
from nion.swift.model import NDataHandler
from nion.swift.model import Persistence
from nion.swift.model import StorageHandler
from nion.swift.model import Utility
from nion.utils import Event

# the log of data file management: data files created, written, moved and deleted. its records are at DEBUG, so it is off
# by default. turn it on with logging.getLogger("nion.swift.data_files").setLevel(logging.DEBUG), for example from the
# console or a debugger. its records then go to the app's stderr, not to the Output panel.
data_files_logger = logging.getLogger("nion.swift.data_files")

_ = gettext.gettext

# define the versions that get stored in the JSON files
PROFILE_VERSION = 2
PROJECT_VERSION = 3
PROJECT_VERSION_0_14 = 2


PersistentDictType = typing.Dict[str, typing.Any]
_NDArray = numpy.typing.NDArray[typing.Any]
_CreateStorageHandlerFn = typing.Type[StorageHandler.StorageHandler]


# data above this many bytes is stored in HDF5, and otherwise in ndata.
DEFAULT_LARGE_FORMAT_SIZE = 16 * 1024 * 1024

# a data file whose data nobody holds closes once it has been idle for this many seconds.
DEFAULT_IDLE_FILE_DELAY = 5.0


@dataclasses.dataclass(frozen=True)
class ProjectStorageSettings:
    """How a project's file storage chooses where to store data, and when it closes idle data files.

    The settings apply to index projects only, not to legacy folder projects or to the project an upgrade writes.
    """

    large_format_size: int = DEFAULT_LARGE_FORMAT_SIZE
    """The number of bytes above which data is stored in HDF5, and otherwise in ndata."""

    idle_file_delay: float = DEFAULT_IDLE_FILE_DELAY
    """The time, by the clock, after which a data file whose data nobody holds closes."""

    _test_clock: typing.Callable[[], float] = time.monotonic
    """The clock which times idle files, returning the current time in seconds."""


@dataclasses.dataclass(frozen=True)
class ProjectNameResult:
    """Result of checking a project name is available or of renaming a project.

    project_path is the resulting path that was checked or renamed.
    error_messages will be empty when there are no errors, otherwise it is a sequence of error messages.
    The success property is True when there are no errors and False when there are errors.
    """
    error_messages: typing.Sequence[str]
    project_path: pathlib.Path

    @property
    def success(self) -> bool:
        return not self.error_messages


class ProjectDataMissingError(Exception):
    """Raised by ProjectStorageSystem.check_project_data.

    project_data_path is the data folder which the project expects.
    """

    def __init__(self, project_data_path: pathlib.Path) -> None:
        super().__init__(f"Project data folder is missing: {project_data_path}")
        self.project_data_path = project_data_path


class ProjectVersionNewerError(Exception):
    """Raised when a project's version is newer than the version which this release writes, as is_newer_project_version decides.

    project_path is the project's path, and project_version is the version from its index file.
    """

    def __init__(self, project_path: pathlib.Path, project_version: object) -> None:
        super().__init__(f"Project {project_path} has version {project_version}. This release can't open a project of a version newer than {PROJECT_VERSION}.")
        self.project_path = project_path
        self.project_version = project_version


class ReaderInfo:
    def __init__(self,
                 properties: PersistentDictType,
                 changed_ref: typing.List[bool],
                 storage_handler: StorageHandler.StorageHandler,
                 identifier: str) -> None:
        self.properties = properties
        self.changed_ref = changed_ref
        self.storage_handler = storage_handler
        self.identifier = identifier


class DataItemStorageAdapter:
    """Persistent storage for writing data item properties, relationships, and data to its storage handler."""

    def __init__(self, storage_handler: StorageHandler.StorageHandler, properties: PersistentDictType, generation: int) -> None:
        self.__storage_handler = storage_handler
        self.__properties = properties
        # the generation of the data file, which each properties write records.
        self.__generation = generation

    def close(self) -> None:
        if self.__storage_handler:
            self.__storage_handler.close()
            self.__storage_handler = typing.cast(StorageHandler.StorageHandler, None)

    @property
    def properties(self) -> PersistentDictType:
        return self.__properties

    @property
    def storage_handler(self) -> StorageHandler.StorageHandler:
        return self.__storage_handler

    @property
    def generation(self) -> int:
        return self.__generation

    def rewrite_item(self, item: Persistence.PersistentObject) -> None:
        file_datetime = getattr(item, "created_local")
        properties = Migration.transform_from_latest(copy.deepcopy(self.__properties))
        self.__storage_handler.write_properties(StorageHandler.with_data_file_generation(properties, self.__generation), file_datetime)

    def update_data(self, item: Persistence.PersistentObject, data: StorageHandler.StoredData | None, data_descriptor: DataAndMetadata.DataDescriptor | None) -> None:
        file_datetime = getattr(item, "created_local")
        if data is not None and data_descriptor:
            self.__storage_handler.write_data(data, data_descriptor, file_datetime)

    def reserve_data(self, item: Persistence.PersistentObject, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, data_descriptor: DataAndMetadata.DataDescriptor) -> None:
        file_datetime = getattr(item, "created_local")
        self.__storage_handler.reserve_data(data_shape, data_dtype, data_descriptor, file_datetime)

    def load_data(self, item: Persistence.PersistentObject) -> StorageHandler.StoredData | None:
        return self.__storage_handler.read_data()


class MigrationReader(typing.Protocol):

    def _get_migration_stages(self) -> typing.Sequence[ProjectStorageSystemMigrationStage]: ...

    def _find_data_items(self, migration_stage: ProjectStorageSystemMigrationStage) -> typing.Sequence[StorageHandler.StorageHandler]: ...

    def _read_library_properties(self, migration_stage: ProjectStorageSystemMigrationStage) -> PersistentDictType: ...


class MigrationWriter(typing.Protocol):

    def _migrate_data_item(self, reader_info: ReaderInfo, index: int, count: int) -> typing.Optional[ReaderInfo]: ...

    def _migrate_library_properties(self, library_properties: PersistentDictType, reader_info_list: typing.List[ReaderInfo]) -> None: ...


def is_newer_project_version(project_version: object) -> bool:
    """Return whether the version from a project's index file is newer than the version which this release writes.

    A project with no version, where project_version is None, isn't newer.
    """
    # the index file can hold any value. every release has written an integer, so any other value counts as newer.
    return project_version is not None and (not isinstance(project_version, int) or project_version > PROJECT_VERSION)


def migrate_to_latest(source_project_storage_system: MigrationReader,
                      target_project_storage_system: MigrationWriter) -> None:
    """Migrate the library data in source to target, upgrading them in the process.

    If target is None, then migration is done in place.
    """
    library_properties = None
    data_item_uuids = set()
    reader_info_list = list()
    library_updates: typing.Dict[uuid.UUID, typing.Dict[str, typing.Any]] = dict()
    deletions = list()

    # iterate through migration stages from newest to oldest, reading data items, updating them to the latest
    # version, and copying them to the new library. migration stages are the high level directories representing
    # different library versions up to 13. after version 13, files are stored in project files which have their own
    # versioning. run newest to oldest so that deletions in newer libraries won't be migrated; nor will data items
    # in older projects with the same uuid in a newer project.

    source_library_uuid: uuid.UUID | None = None

    for migration_stage in source_project_storage_system._get_migration_stages():

        # find all data items for the given migration stage and return a list of storage handlers.
        # examples of storage handlers are NDataHandler and HDF5Handler. these give low level access to the file.
        # every storage handler must be closed.
        storage_handlers = source_project_storage_system._find_data_items(migration_stage)

        # next, construct a list of ReaderInfo objects. ReaderInfo stores the properties portion of the data item,
        # whether it has been changed during migration, whether it is a large format file, its storage handler,
        # and an identifier key. this loop skips files that cannot be read but prints an error message.
        preliminary_reader_info_list: typing.List[ReaderInfo] = list()
        for storage_handler in storage_handlers:
            try:
                storage_handler_properties = storage_handler.read_properties()
                assert storage_handler_properties is not None
                properties = Migration.transform_to_latest(storage_handler_properties)
                reader_info = ReaderInfo(properties, [False], storage_handler, storage_handler.reference)
                preliminary_reader_info_list.append(reader_info)
            except Exception:
                storage_handler.close()
                logging.debug("Error reading %s", storage_handler.reference)
                import traceback
                traceback.print_exc()
                traceback.print_stack()
            storage_handler.prepare_move()

        new_library_properties = source_project_storage_system._read_library_properties(migration_stage)

        # grab the source_library_uuid if not known already
        if not source_library_uuid:
            source_library_uuid = uuid.UUID(new_library_properties.get("uuid", str(uuid.uuid4())))

        # now read the library properties which contains the data item deletions. data item deletions exist to
        # facilitate switching between library versions. if the user deletes an item in a newer library, that item
        # is marked as deleted so that if migration is performed again, that deleted item will not be re-migrated.
        for deletion in copy.deepcopy(new_library_properties.get("data_item_deletions", list())):
            if deletion not in deletions:
                deletions.append(deletion)

        # set library properties to one from the first/newest migration stage encountered with library properties.
        if library_properties is None:
            library_properties = copy.deepcopy(new_library_properties)

        # next, for each item in the list of ReaderInfo objects, migrate it to the latest version. doing this may
        # produce additional library updates in preliminary_library_updates. these are changes to the library that
        # must be made in order to move information that at one point was stored in the data item files into the
        # library. an example is a computation, which was originally stored in the data item file itself.
        preliminary_library_updates: typing.Dict[uuid.UUID, PersistentDictType] = dict()
        Migration.migrate_to_latest(preliminary_reader_info_list, preliminary_library_updates)

        # finally, for each item in the preliminary_reader_info_list, confirm that it is the latest version and then
        # check whether it has a unique UUID that hasn't been deleted, and, if so, try to copy the data item to its
        # new location. if successful, mark the data item as having been added to the new library and add any
        # preliminary library updates to the library updates list to be applied later.
        count = len(preliminary_reader_info_list)
        for index, reader_info in enumerate(preliminary_reader_info_list):
            properties = reader_info.properties
            try:
                version = properties.get("version", 0)
                if version == DataItem.DataItem.writer_version:
                    data_item_uuid = uuid.UUID(properties["uuid"])
                    if data_item_uuid not in data_item_uuids:
                        if not str(data_item_uuid) in deletions:
                            new_reader_info = target_project_storage_system._migrate_data_item(reader_info, index, count)
                            if new_reader_info:
                                reader_info_list.append(new_reader_info)
                                data_item_uuids.add(data_item_uuid)
                                library_update = preliminary_library_updates.get(data_item_uuid)
                                if library_update:
                                    library_updates[data_item_uuid] = library_update
            except Exception:
                logging.debug(f"Error reading {reader_info.storage_handler.reference}")
                import traceback
                traceback.print_exc()
                traceback.print_stack()

        for storage_handler in storage_handlers:
            storage_handler.close()

    assert len(reader_info_list) == len(data_item_uuids)

    assert library_properties is not None

    # for each data item represented by a ReaderInfo object, apply its library updates. this will include
    # connections, computations, and display items. for instance, before version 13, the data item and display item
    # were both stored in the data item file; this migrates the display portion to the library properties.
    for reader_info in reader_info_list:
        properties = reader_info.properties
        properties = Utility.clean_dict(copy.deepcopy(properties) if properties else dict())
        version = properties.get("version", 0)
        if version == DataItem.DataItem.writer_version:
            data_item_uuid = uuid.UUID(typing.cast(str, properties.get("uuid", str(uuid.uuid4()))))
            library_update = library_updates.get(data_item_uuid, dict())
            assert library_update is not None
            library_properties.setdefault("connections", list()).extend(library_update.get("connections", list()))
            library_properties.setdefault("computations", list()).extend(library_update.get("computations", list()))
            library_properties.setdefault("display_items", list()).extend(library_update.get("display_items", list()))

    connections_list = library_properties.get("connections", list())
    assert len(connections_list) == len({connection.get("uuid") for connection in connections_list})

    computations_list = library_properties.get("computations", list())
    assert len(computations_list) == len({computation.get("uuid") for computation in computations_list})

    # migrate the library properties
    Migration.migrate_library_to_latest(library_properties)

    # TODO: add consistency checks: no duplicated items [by uuid] such as connections or computations or data items

    assert library_properties["version"] == PROJECT_VERSION

    # propagate the UUID
    if source_library_uuid is not None:
        library_properties["uuid"] = str(source_library_uuid)

    target_project_storage_system._migrate_library_properties(library_properties, reader_info_list)


class PersistentStorageSystem(Persistence.PersistentStorageInterface):
    """Abstract base class for persistent storage which implements the persistent storage interface.

    Subclasses must implement _read_untransformed_properties and _write_untransformed_properties to read/write to persistent storage.

    The `load_properties` method must be called after instantiating the subclass.
    """

    def __init__(self) -> None:
        super().__init__()
        self.__identifier = str(uuid.uuid4())  # only used when subclasses do not override
        self.__properties: PersistentDictType = dict()
        self.__properties_lock = threading.RLock()
        self.__write_delay_counts: typing.Dict[Persistence.PersistentObject, int] = dict()
        self.__write_delay_count = 0

    def close(self) -> None:
        pass

    def reset(self) -> None:
        pass

    def get_identifier(self) -> str:
        return self.__identifier

    @abc.abstractmethod
    def _read_untransformed_properties(self) -> PersistentDictType:
        """Read internal properties from persistent storage.

        Always returns a new copy.
        """
        ...

    @abc.abstractmethod
    def _write_untransformed_properties(self, untransformed_properties: PersistentDictType) -> None:
        """Write internal properties, retrieved using _get_properties, to persistent storage."""
        ...

    def __set_persistent_storage(self, item: Persistence.PersistentObject, persistent_dict: typing.Optional[Persistence.PersistentDictType], persistent_storage: typing.Optional[Persistence.PersistentStorageInterface]) -> None:
        with self.__properties_lock:
            persistent_storage = typing.cast(typing.Optional[PersistentStorageSystem], persistent_storage)
            if persistent_storage:
                persistent_storage._unregister_persistent_dict(item)
            item.persistent_storage = persistent_storage
            if persistent_storage:
                persistent_storage._register_persistent_dict(item, persistent_dict)
            for key in item.item_names:
                component_item = item.get_item(key)
                if component_item:
                    d = item.persistent_storage._get_item_persistent_dict(item, key) if item.persistent_storage else None
                    self.__set_persistent_storage(component_item, d if persistent_dict is not None else None, item.persistent_storage if persistent_dict is not None else None)
            for key in item.relationship_names:
                for index, relationship_item in enumerate(item.get_relationship_items(key)):
                    d = item.persistent_storage._get_relationship_persistent_dict(item, relationship_item, key, index) if item.persistent_storage else None
                    self.__set_persistent_storage(relationship_item, d if persistent_dict is not None else None, item.persistent_storage if persistent_dict is not None else None)

    def set_root_item(self, item: Persistence.PersistentObject) -> None:
        """Set the storage system for this item."""
        self.__set_persistent_storage(item, self.__properties, self)

    def unload_item(self, item: Persistence.PersistentObject) -> None:
        self._unregister_persistent_dict(item)

    def load_properties(self) -> None:
        """Read properties and store them in internal storage. Should be called immediately after instantiation."""
        with self.__properties_lock:
            self.__properties = self._transform_properties(self._read_untransformed_properties())

    def get_properties(self) -> PersistentDictType:
        with self.__properties_lock:
            return copy.deepcopy(self.__properties)

    def get_combined_properties(self) -> typing.Tuple[PersistentDictType, typing.Sequence[Persistence.ReaderError]]:
        # dummy implementation for now until this is combined with load_properties.
        # subclass may override.
        with self.__properties_lock:
            return self.get_properties(), list()

    @property
    def storage_uuid(self) -> uuid.UUID | None:
        try:
            with self.__properties_lock:
                return uuid.UUID(self.__properties.get("uuid", str(uuid.uuid4()))) if self.__properties else None
        except Exception as e:
            return None

    @property
    def is_storage_empty(self) -> bool:
        with self.__properties_lock:
            return self.__properties is not None and not self.__properties

    @property
    def storage_version(self) -> int | None:
        try:
            with self.__properties_lock:
                return self.__properties.get("version", None) if self.__properties else None
        except Exception as e:
            return None

    def migrate_to_latest(self) -> None:
        pass

    def _register_persistent_dict(self, item: Persistence.PersistentObject, persistent_dict: typing.Optional[PersistentDictType]) -> None:
        setattr(item, "__persistent_dict", persistent_dict)

    def _unregister_persistent_dict(self, item: Persistence.PersistentObject) -> None:
        setattr(item, "__persistent_dict", None)

    def _get_persistent_dict(self, item: Persistence.PersistentObject) -> typing.Optional[PersistentDictType]:
        return getattr(item, "__persistent_dict", None)

    def _get_item_persistent_dict(self, container: Persistence.PersistentObject, key: str) -> typing.Optional[PersistentDictType]:
        d = getattr(container, "__persistent_dict", None)
        return d[key] if d is not None else None

    def _get_relationship_persistent_dict(self, container: Persistence.PersistentObject, item: Persistence.PersistentObject, key: str, index: int) -> typing.Optional[PersistentDictType]:
        d = getattr(container, "__persistent_dict", None)
        return d[key][index] if d is not None else None

    def _get_relationship_persistent_dict_by_uuid(self, container: Persistence.PersistentObject, item: Persistence.PersistentObject, key: str) -> typing.Optional[PersistentDictType]:
        d = getattr(container, "__persistent_dict", None)
        if d is not None:
            item_uuid = str(item.uuid)
            for item_d in d.get(key, list()):
                if item_d.get("uuid") == item_uuid:  # a little dangerous, comparing the uuid str's, significantly faster
                    return typing.cast(PersistentDictType, item_d)
        return None

    def __write_properties_if_not_delayed(self, item: typing.Optional[Persistence.PersistentObject]) -> None:
        if not item or self.__write_delay_counts.get(item, 0) == 0:
            self._write_item_properties(item)

    def _write_item_properties(self, item: typing.Optional[Persistence.PersistentObject]) -> None:
        persistent_object_parent = item.persistent_object_parent if item else None
        # if it's the root and not write delayed, write it out.
        if not persistent_object_parent:
            if self.__write_delay_count == 0:
                with self.__properties_lock:
                    self._write_untransformed_properties(self._untransform_properties(self.__properties))
        else:
            self.__write_properties_if_not_delayed(persistent_object_parent.parent)

    def _transform_properties(self, properties: PersistentDictType) -> PersistentDictType:
        # subclasses can override to implement transformations to the properties before writing to disk, often for backwards compatibility.
        return properties

    def _untransform_properties(self, properties: PersistentDictType) -> PersistentDictType:
        # subclasses can override to implement un-transformations to the properties before writing to disk, often for backwards compatibility.
        return properties

    def get_item_properties(self, item: Persistence.PersistentObject) -> PersistentDictType | None:
        return self._get_persistent_dict(item)

    def __update_modified_and_get_storage_dict(self, item: Persistence.PersistentObject) -> PersistentDictType:
        # update modified time on object and all parent objects in internal storage
        storage_dict = self._get_persistent_dict(item)
        assert storage_dict is not None
        with self.__properties_lock:
            storage_dict["modified"] = item.modified.isoformat()
        persistent_object_parent = item.persistent_object_parent
        parent = persistent_object_parent.parent if persistent_object_parent else None
        if parent:
            self.__update_modified_and_get_storage_dict(parent)
        return storage_dict

    def insert_relationship_item(self, parent: Persistence.PersistentObject, name: str, before_index: int, item: Persistence.PersistentObject) -> None:
        # insert item in internal storage
        self.__set_persistent_storage(item, item.write_to_dict(), self)
        self._insert_item(parent, name, before_index, item)

    def remove_relationship_item(self, parent: Persistence.PersistentObject, name: str, index: int, item: Persistence.PersistentObject) -> None:
        self._remove_item(parent, name, index, item)
        self.__set_persistent_storage(item, None, None)

    def load_relationship_item(self, parent: Persistence.PersistentObject, name: str, before_index: int, item: Persistence.PersistentObject) -> None:
        d = self._get_relationship_persistent_dict_by_uuid(parent, item, name) or dict()
        self.__set_persistent_storage(item, d, self)

    def unload_relationship_item(self, parent: Persistence.PersistentObject, item: Persistence.PersistentObject) -> None:
        self.__set_persistent_storage(item, None, None)

    def load_component_item(self, parent: Persistence.PersistentObject, name: str, item: Persistence.PersistentObject) -> None:
        d = self._get_item_persistent_dict(parent, name) or dict()
        self.__set_persistent_storage(item, d, self)

    def _insert_item(self, parent: Persistence.PersistentObject, name: str, before_index: int, item: Persistence.PersistentObject) -> None:
        storage_dict = self.__update_modified_and_get_storage_dict(parent)
        with self.__properties_lock:
            item_list = storage_dict.setdefault(name, list())
            item_list.insert(before_index, self._get_persistent_dict(item))
        self.__write_properties_if_not_delayed(parent)

    def _remove_item(self, parent: Persistence.PersistentObject, name: str, index: int, item: Persistence.PersistentObject) -> None:
        # remove item from internal storage
        storage_dict = self.__update_modified_and_get_storage_dict(parent)
        with self.__properties_lock:
            item_list = storage_dict[name]
            del item_list[index]
        self.__write_properties_if_not_delayed(parent)

    def set_component_item(self, parent: Persistence.PersistentObject, name: str, item: typing.Optional[Persistence.PersistentObject]) -> None:
        storage_dict = self.__update_modified_and_get_storage_dict(parent)
        if item:
            # set the item and update its persistent context
            with self.__properties_lock:
                self.__set_persistent_storage(item, item.write_to_dict(), self)
                storage_dict[name] = self._get_persistent_dict(item)
        else:
            # clear the item
            with self.__properties_lock:
                storage_dict.pop(name, None)
                if item:
                    self.__set_persistent_storage(item, None, None)
        self.__write_properties_if_not_delayed(parent)

    def set_property(self, object: Persistence.PersistentObject, name: str, value: typing.Any, delayed: bool = False) -> None:
        # set property in internal storage. if the delayed flag is set, it will not trigger a write to disk.
        storage_dict = self.__update_modified_and_get_storage_dict(object)
        with self.__properties_lock:
            storage_dict[name] = value
        if not delayed:
            self.__write_properties_if_not_delayed(object)

    def clear_property(self, object: Persistence.PersistentObject, name: str) -> None:
        # clear property in internal storage
        storage_dict = self.__update_modified_and_get_storage_dict(object)
        with self.__properties_lock:
            storage_dict.pop(name, None)
        self.__write_properties_if_not_delayed(object)

    def get_storage_property(self, item: Persistence.PersistentObject, name: str) -> typing.Optional[str]:
        return None

    def read_external_data(self, item: Persistence.PersistentObject, name: str) -> typing.Any:
        return None

    def write_external_data(self, item: Persistence.PersistentObject, name: str, value: StorageHandler.StoredData) -> None:
        pass

    def reserve_external_data(self, item: Persistence.PersistentObject, name: str, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, data_descriptor: tuple[bool, int, int]) -> None:
        pass

    def enter_write_delay(self, object: Persistence.PersistentObject) -> None:
        count = self.__write_delay_counts.setdefault(object, 0)
        self.__write_delay_counts[object] = count + 1

    def exit_write_delay(self, object: Persistence.PersistentObject) -> None:
        count = self.__write_delay_counts.get(object, 1)
        count -= 1
        if count == 0:
            self.__write_delay_counts.pop(object)
        else:
            self.__write_delay_counts[object] = count

    def is_write_delayed(self, item: Persistence.PersistentObject) -> bool:
        return self.__write_delay_counts.get(item, 0) > 0

    def rewrite_item(self, item: Persistence.PersistentObject) -> None:
        self.__write_properties_if_not_delayed(item)

    def restore_item(self, data_item_uuid: uuid.UUID) -> typing.Optional[PersistentDictType]:
        raise NotImplementedError()

    def prune(self) -> None:
        pass

    def enter_transaction(self) -> None:
        self.__write_delay_count += 1

    def exit_transaction(self) -> None:
        self.__write_delay_count -= 1
        if self.__write_delay_count == 0:
            self.__write_properties_if_not_delayed(None)

    def _get_persistence_write_count(self, item: Persistence.PersistentObject) -> typing.Optional[int]:
        return None


class FilePersistentStorageSystem(PersistentStorageSystem):
    """File based persistent storage system."""

    def __init__(self, path: pathlib.Path) -> None:
        self.__path = path
        super().__init__()

    def close(self) -> None:
        pass

    @property
    def path(self) -> pathlib.Path:
        return self.__path

    def _read_untransformed_properties(self) -> PersistentDictType:
        properties = dict()
        if self.__path and self.__path.exists():
            try:
                with self.__path.open("r") as fp:
                    properties = json.load(fp)
            except Exception:
                os.replace(self.__path, self.__path.with_suffix(".bak"))
        return properties

    def _write_untransformed_properties(self, untransformed_properties: PersistentDictType) -> None:
        if self.__path:
            with Utility.AtomicFileWriter(self.__path) as fp:
                properties = Utility.clean_dict(untransformed_properties)
                json.dump(properties, fp)


class MemoryPersistentStorageSystem(PersistentStorageSystem):
    """File based persistent storage system. Useful for testing."""

    def __init__(self, *, library_properties: typing.Optional[PersistentDictType] = None) -> None:
        self.__library_untransformed_properties = library_properties if library_properties is not None else dict()
        super().__init__()

    def close(self) -> None:
        pass

    def _read_untransformed_properties(self) -> PersistentDictType:
        return copy.deepcopy(self.__library_untransformed_properties)

    def _write_untransformed_properties(self, untransformed_properties: PersistentDictType) -> None:
        self.__library_untransformed_properties.clear()
        self.__library_untransformed_properties.update(untransformed_properties)

    def set_library_properties(self, library_properties: PersistentDictType) -> None:
        self.__library_untransformed_properties.clear()
        self.__library_untransformed_properties.update(library_properties)
        self.load_properties()


class ProjectStorageSystemMigrationStage:
    pass


def make_storage_handler_attributes(data_item: DataItem.DataItem, n_bytes_override: int | None = None) -> StorageHandler.StorageHandlerAttributes:
    dimensional_shape = data_item.dimensional_shape
    data_dtype = data_item.data_dtype
    n_bytes = n_bytes_override if n_bytes_override is not None else typing.cast(int, numpy.prod(dimensional_shape, dtype=numpy.int64)) * numpy.dtype(data_dtype).itemsize
    return StorageHandler.StorageHandlerAttributes(data_item.uuid, data_item.created_local, data_item.session_id, n_bytes)


def _get_modified_datetime(properties: PersistentDictType) -> datetime.datetime:
    # the modified time in the properties as a naive utc datetime. a missing or unparseable value counts as earliest.
    try:
        modified = datetime.datetime.fromisoformat(properties["modified"])
    except (KeyError, TypeError, ValueError):
        return datetime.datetime.min
    if modified.tzinfo is not None:
        modified = modified.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return modified


class ProjectStorageSystem(PersistentStorageSystem):
    """Persistent storage system to provide special handling of data items."""

    def __init__(self) -> None:
        super().__init__()
        self.__storage_adapter_map: typing.Dict[uuid.UUID, DataItemStorageAdapter] = dict()

        # the files which the last read found to repair. the main thread reads and repairs, so these need no lock.
        self.__incomplete_storage_handlers: list[StorageHandler.StorageHandler] = list()
        self.__duplicate_storage_handlers: list[tuple[StorageHandler.StorageHandler, uuid.UUID]] = list()

    def close(self) -> None:
        for storage_adapter in self.__storage_adapter_map.values():
            storage_adapter.close()
        self.__storage_adapter_map.clear()

    def close_released_files(self) -> None:
        """Close the data files which nobody has used for a while. Main thread only."""
        pass

    @abc.abstractmethod
    def _get_storage_handler_factory(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes) -> StorageHandler.StorageHandlerFactoryLike: ...

    @abc.abstractmethod
    def _make_storage_handler(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes, file_handler: typing.Optional[StorageHandler.StorageHandlerFactoryLike] = None) -> StorageHandler.StorageHandler: ...

    @abc.abstractmethod
    def _find_storage_handlers(self) -> typing.Sequence[StorageHandler.StorageHandler]: ...

    @abc.abstractmethod
    def _remove_storage_handler(self, storage_handler: StorageHandler.StorageHandler, *, data_item_uuid: uuid.UUID) -> None: ...

    @abc.abstractmethod
    def delete_removed_data_files(self, data_item_uuids: typing.AbstractSet[uuid.UUID]) -> typing.AbstractSet[uuid.UUID]:
        """Delete the data files of the project's removed data items.

        Return the uuids of the data items whose files no longer exist, so that the project can drop their items.
        """
        ...

    @abc.abstractmethod
    def _make_replacement_storage_handler(self, storage_handler: StorageHandler.StorageHandler, file_handler_factory: StorageHandler.StorageHandlerFactoryLike, storage_handler_attributes: StorageHandler.StorageHandlerAttributes, generation: int) -> StorageHandler.StorageHandler: ...

    @abc.abstractmethod
    def _delete_unused_storage_handler(self, storage_handler: StorageHandler.StorageHandler, *, reason: str) -> None: ...

    @abc.abstractmethod
    def _restore_item(self, data_item_uuid: uuid.UUID) -> typing.Optional[PersistentDictType]: ...

    @abc.abstractmethod
    def _prune(self) -> None: ...

    def _take_restored_storage_handler(self, data_item_uuid: uuid.UUID) -> StorageHandler.StorageHandler | None:
        # the storage handler of a removed data item's file, for the data item which an undo restores, or None.
        return None

    def _note_removed_data_file(self, data_item_uuid: uuid.UUID, storage_handler: StorageHandler.StorageHandler) -> None:
        # record the data file of a data item which the project lists as removed, so that the close deletes it.
        pass

    def release_removed_data_item(self, data_item_uuid: uuid.UUID) -> None:
        """Close and record the data file of a data item which the load read and which the project lists as removed."""
        if (storage_adapter := self.__storage_adapter_map.pop(data_item_uuid, None)) is not None:
            self._note_removed_data_file(data_item_uuid, storage_adapter.storage_handler)
            storage_adapter.close()

    def _note_data_item_of_other_version(self, data_item_uuid: uuid.UUID) -> None:
        # the load found a file of another version of the data item, which it doesn't delete.
        pass

    @abc.abstractmethod
    def _is_storage_handler_named_for_data_item(self, storage_handler: StorageHandler.StorageHandler, data_item_uuid: uuid.UUID) -> bool: ...

    @abc.abstractmethod
    def _set_aside_duplicate_storage_handler(self, storage_handler: StorageHandler.StorageHandler, data_item_uuid: uuid.UUID) -> None: ...

    @abc.abstractmethod
    def _delete_incomplete_storage_handler(self, storage_handler: StorageHandler.StorageHandler) -> None: ...

    def repair_data_files(self) -> None:
        """Delete the incomplete data files, and set aside the other files of data items, which the last read found.

        Call it after reading the items of a project of this version.
        """
        incomplete_storage_handlers, self.__incomplete_storage_handlers = self.__incomplete_storage_handlers, list()
        duplicate_storage_handlers, self.__duplicate_storage_handlers = self.__duplicate_storage_handlers, list()
        for storage_handler in incomplete_storage_handlers:
            self._delete_incomplete_storage_handler(storage_handler)
        for storage_handler, data_item_uuid in duplicate_storage_handlers:
            self._set_aside_duplicate_storage_handler(storage_handler, data_item_uuid)

    # for migration

    @abc.abstractmethod
    def _get_migration_stages(self) -> typing.Sequence[ProjectStorageSystemMigrationStage]: ...

    @abc.abstractmethod
    def _find_data_items(self, migration_stage: ProjectStorageSystemMigrationStage) -> typing.Sequence[StorageHandler.StorageHandler]: ...

    @abc.abstractmethod
    def _migrate_data_item(self, reader_info: ReaderInfo, index: int, count: int) -> typing.Optional[ReaderInfo]: ...

    @abc.abstractmethod
    def _migrate_library_properties(self, library_properties: PersistentDictType, reader_info_list: typing.List[ReaderInfo]) -> None: ...

    @abc.abstractmethod
    def _read_library_properties(self, migration_stage: ProjectStorageSystemMigrationStage) -> PersistentDictType: ...

    @abc.abstractmethod
    def normalize_project_data_path(self) -> None: ...

    def check_project_data(self) -> None:
        """Raise ProjectDataMissingError if the project is of this version, references data items and its data folder is missing.

        Call it after normalize_project_data_path.
        """
        pass

    def rename_project(self, name: str) -> ProjectNameResult:
        """Rename the project.

        Returns a ProjectNameResult.
        ProjectNameResult.project_path will be the new project path or the original if the project path did not change.
        ProjectNameResult.error_messages will be empty when there are no errors, otherwise it will contain any error messages.
        The project path changing names does not indicate success, only the ProjectNameResult.success should be used to check success.
        """
        raise NotImplementedError("rename_project not implemented")

    @property
    def _data_properties_map(self) -> typing.Dict[uuid.UUID, DataItemStorageAdapter]:
        return self.__storage_adapter_map

    def reset(self) -> None:
        self.__storage_adapter_map = dict()

    def _get_persistence_write_count(self, item: Persistence.PersistentObject) -> typing.Optional[int]:
        return getattr(self._data_properties_map[item.uuid].storage_handler, "_write_count", None)

    def _get_relationship_persistent_dict(self, container: Persistence.PersistentObject, item: Persistence.PersistentObject, key: str, index: int) -> typing.Optional[PersistentDictType]:
        if key == "data_items":
            return self._data_properties_map[item.uuid].properties
        else:
            return super()._get_relationship_persistent_dict(container, item, key, index)

    def _get_relationship_persistent_dict_by_uuid(self, container: Persistence.PersistentObject, item: Persistence.PersistentObject, key: str) -> typing.Optional[PersistentDictType]:
        if key == "data_items":
            return self._data_properties_map[item.uuid].properties
        else:
            return super()._get_relationship_persistent_dict_by_uuid(container, item, key)

    def register_storage_handler(self, storage_handler: StorageHandler.StorageHandler, properties: PersistentDictType) -> None:
        data_item_uuid = uuid.UUID(properties["uuid"])
        assert data_item_uuid not in self.__storage_adapter_map
        storage_adapter = DataItemStorageAdapter(storage_handler, properties, StorageHandler.get_data_file_generation(properties))
        self.__storage_adapter_map[data_item_uuid] = storage_adapter

    def get_combined_properties(self) -> typing.Tuple[PersistentDictType, typing.Sequence[Persistence.ReaderError]]:
        """Read data items from the data reference handler and return as a dict.

        The dict may contain keys for data_items, display_items, data_structures, connections, and computations. The read
        deletes no file, and records the files for repair_data_files.
        """
        storage_handlers = self._find_storage_handlers()
        self.__incomplete_storage_handlers = list()
        self.__duplicate_storage_handlers = list()

        reader_info_list = list()
        reader_error_list = list()
        # the data item uuid of each file read, parsed with the rest of the file so that a malformed uuid is an error for
        # that file.
        data_item_uuids: dict[ReaderInfo, uuid.UUID] = dict()
        for storage_handler in storage_handlers:
            try:
                storage_handler_properties = storage_handler.read_properties()
                storage_handler.prepare_move()
                assert storage_handler_properties is not None
                combined_properties = Migration.transform_to_latest(storage_handler_properties)
                assert combined_properties.get("uuid")
                data_item_uuid = uuid.UUID(combined_properties["uuid"])
                reader_info = ReaderInfo(combined_properties, [False], storage_handler, storage_handler.reference)
                reader_info_list.append(reader_info)
                data_item_uuids[reader_info] = data_item_uuid
            except StorageHandler.IncompleteDataFileError:
                # a file marked incomplete holds no saved data, and no version of nionswift loads it.
                storage_handler.close()
                self.__incomplete_storage_handlers.append(storage_handler)
            except Exception as e:
                # a file which cannot be read is closed and left in place.
                storage_handler.close()
                reader_error_list.append(Persistence.ReaderError(storage_handler.reference, e, traceback.extract_stack()))

        # a data item with more than one file of the version this reads takes its properties and its data from one of
        # them; the others are closed and recorded for repair_data_files. a file of another version is never chosen over
        # one of this version, and never deleted.
        reader_infos_by_uuid: dict[uuid.UUID, list[ReaderInfo]] = dict()
        for reader_info in reader_info_list:
            if reader_info.properties.get("version", 0) == DataItem.DataItem.writer_version:
                reader_infos_by_uuid.setdefault(data_item_uuids[reader_info], list()).append(reader_info)
        chosen_reader_infos = set[ReaderInfo]()
        for data_item_uuid, data_item_reader_infos in reader_infos_by_uuid.items():
            chosen_reader_info = self.__choose_reader_info(data_item_uuid, data_item_reader_infos)
            chosen_reader_infos.add(chosen_reader_info)
            for reader_info in data_item_reader_infos:
                if reader_info is not chosen_reader_info:
                    logging.getLogger("loader").warning(f"Data item {data_item_uuid} has another data file {reader_info.identifier}; using {chosen_reader_info.identifier}.")
                    reader_info.storage_handler.close()
                    self.__duplicate_storage_handlers.append((reader_info.storage_handler, data_item_uuid))
        # a file of another version stays associated with its data item, as before, unless the data item has a file of
        # this version. then it is closed and left in place.
        for reader_info in reader_info_list:
            if reader_info.properties.get("version", 0) != DataItem.DataItem.writer_version:
                data_item_uuid = data_item_uuids[reader_info]
                if data_item_uuid in reader_infos_by_uuid:
                    reader_info.storage_handler.close()
                self._note_data_item_of_other_version(data_item_uuid)
        reader_info_list = [reader_info for reader_info in reader_info_list if reader_info in chosen_reader_infos or data_item_uuids[reader_info] not in reader_infos_by_uuid]

        # to allow later writing back to storage, associate the data items with their storage adapters
        for reader_info in reader_info_list:
            storage_handler = reader_info.storage_handler
            combined_properties = reader_info.properties
            data_item_uuid = data_item_uuids[reader_info]
            storage_adapter = DataItemStorageAdapter(storage_handler, combined_properties, StorageHandler.get_data_file_generation(combined_properties))
            old_storage_adapter = self.__storage_adapter_map.pop(data_item_uuid, None)
            if old_storage_adapter:
                old_storage_adapter.close()
            self.__storage_adapter_map[data_item_uuid] = storage_adapter

        combined_properties = self.get_properties()

        # ensure unique connections
        connections_list = combined_properties.get("connections", list())
        assert len(connections_list) == len({connection.get("uuid") for connection in connections_list})

        # ensure unique computations
        computations_list = combined_properties.get("computations", list())
        assert len(computations_list) == len({computation.get("uuid") for computation in computations_list})

        # note: combined properties are already "transformed" so there is currently no transform capability for data items.

        for reader_info in reader_info_list:
            data_item_properties = reader_info.properties if reader_info.properties else dict()
            if data_item_properties.get("version", 0) == DataItem.DataItem.writer_version:
                combined_properties.setdefault("data_items", list()).append(data_item_properties)

        def data_item_created(data_item_properties: PersistentDictType) -> str:
            # created is a utc timestamp
            earliest_datetime = datetime.datetime.fromtimestamp(0, tz=datetime.timezone.utc).isoformat()
            return typing.cast(str, data_item_properties.get("created", earliest_datetime))

        data_items_copy = sorted(combined_properties.get("data_items", list()), key=data_item_created)
        if len(data_items_copy) > 0:
            combined_properties["data_items"] = data_items_copy

        return combined_properties, reader_error_list

    def __choose_reader_info(self, data_item_uuid: uuid.UUID, reader_infos: typing.Sequence[ReaderInfo]) -> ReaderInfo:
        # choose the file of the highest generation, then the newest modified time. on a tie, prefer the file named for
        # the data item, then the lexically first path.
        reader_infos_by_path = sorted(reader_infos, key=lambda reader_info: reader_info.identifier)
        return max(reader_infos_by_path, key=lambda reader_info: (StorageHandler.get_data_file_generation(reader_info.properties), _get_modified_datetime(reader_info.properties), self._is_storage_handler_named_for_data_item(reader_info.storage_handler, data_item_uuid)))

    # override
    def _write_item_properties(self, item: typing.Optional[Persistence.PersistentObject]) -> None:
        if item and isinstance(item, DataItem.DataItem):
            self.__rewrite_data_item_properties(item)
        else:
            super()._write_item_properties(item)

    def _transform_properties(self, properties: PersistentDictType) -> PersistentDictType:
        # called by the base class to transform properties after reading from storage. this is where we can apply any transformations needed for the data item properties.
        return Model.transform_forward(copy.deepcopy(properties))

    def _untransform_properties(self, properties: PersistentDictType) -> PersistentDictType:
        # called by the base class to untransform properties before writing to storage. this is where we can apply any transformations needed for the data item properties.
        # clean_dict returns a new json-clean copy, which transform_backward is free to modify without modifying the live properties.
        return Model.transform_backward(Utility.clean_dict(properties))

    # override
    def _insert_item(self, parent: Persistence.PersistentObject, name: str, before_index: int, item: Persistence.PersistentObject) -> None:
        if isinstance(item, DataItem.DataItem):
            item_uuid = item.uuid
            storage_handler = self._take_restored_storage_handler(item_uuid)
            restored_properties = storage_handler.read_properties() if storage_handler is not None else None
            if storage_handler is None:
                storage_handler = self._make_storage_handler(make_storage_handler_attributes(item))
            assert item_uuid not in self.__storage_adapter_map
            persistent_dict = self._get_persistent_dict(item)
            assert persistent_dict is not None
            if restored_properties is not None and "modified" in restored_properties:
                # a restored data item keeps the modified of its file, which its own properties leave out, so that a
                # later removal records the file's modified.
                persistent_dict["modified"] = restored_properties["modified"]
            generation = StorageHandler.get_data_file_generation(restored_properties) if restored_properties is not None else 0
            storage_adapter = DataItemStorageAdapter(storage_handler, persistent_dict, generation)
            self.__storage_adapter_map[item_uuid] = storage_adapter
        else:
            super()._insert_item(parent, name, before_index, item)

    # override
    def _remove_item(self, parent: Persistence.PersistentObject, name: str, index: int, item: Persistence.PersistentObject) -> None:
        if isinstance(item, DataItem.DataItem):
            assert item.uuid in self.__storage_adapter_map
            storage = self.__storage_adapter_map.get(item.uuid)
            assert storage
            data_files_logger.debug("data item removed: %s, data item %s", storage.storage_handler.reference, item.uuid)
            # the project lists the removed data item.
            self._remove_storage_handler(storage.storage_handler, data_item_uuid=item.uuid)
            self.__storage_adapter_map.pop(item.uuid).close()
        else:
            super()._remove_item(parent, name, index, item)

    # override
    def get_storage_property(self, item: Persistence.PersistentObject, name: str) -> typing.Optional[str]:
        if isinstance(item, DataItem.DataItem):
            return self.__get_data_item_property(item, name)
        return super().get_storage_property(item, name)

    # override
    def read_external_data(self, item: Persistence.PersistentObject, name: str) -> typing.Any:
        if isinstance(item, DataItem.DataItem) and name == "data":
            return self.__read_data_item_data(item)
        return super().read_external_data(item, name)

    # override
    def write_external_data(self, item: Persistence.PersistentObject, name: str, value: StorageHandler.StoredData) -> None:
        if isinstance(item, DataItem.DataItem) and name == "data":
            self.__write_data_item_data(item, value)
        else:
            super().write_external_data(item, name, value)

    # override
    def reserve_external_data(self, item: Persistence.PersistentObject, name: str, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, data_descriptor: tuple[bool, int, int]) -> None:
        if isinstance(item, DataItem.DataItem) and name == "data":
            self.__reserve_data_item_data(item, data_shape, numpy.dtype(data_dtype), DataAndMetadata.DataDescriptor(data_descriptor[0], data_descriptor[1], data_descriptor[2]))
        else:
            super().reserve_external_data(item, name, data_shape, data_dtype, data_descriptor)

    # override
    def rewrite_item(self, item: Persistence.PersistentObject) -> None:
        if isinstance(item, DataItem.DataItem):
            self.__rewrite_data_item_properties(item)
        else:
            super().rewrite_item(item)

    def restore_item(self, data_item_uuid: uuid.UUID) -> typing.Optional[PersistentDictType]:
        return self.__restore_item(data_item_uuid)

    def prune(self) -> None:
        self._prune()

    def find_data_items(self) -> typing.Sequence[StorageHandler.StorageHandler]:
        return self._find_storage_handlers()

    def migrate_to_latest(self) -> None:
        migrate_to_latest(self, self)

    def __get_data_item_properties(self, data_item: DataItem.DataItem) -> PersistentDictType:
        storage_adapter = self.__storage_adapter_map.get(data_item.uuid)
        assert storage_adapter
        return storage_adapter.properties

    def __get_data_item_property(self, data_item: DataItem.DataItem, name: str) -> typing.Optional[str]:
        if name == "file_path":
            storage = self.__storage_adapter_map.get(data_item.uuid)
            return storage.storage_handler.reference if storage else None
        if name == "modified":
            # the data item's modified, as its file holds it.
            storage = self.__storage_adapter_map.get(data_item.uuid)
            return storage.properties.get("modified") if storage else None
        return None

    def __read_data_item_data(self, data_item: DataItem.DataItem) -> StorageHandler.StoredData | None:
        storage_adapter = self.__storage_adapter_map.get(data_item.uuid)
        assert storage_adapter
        return storage_adapter.load_data(data_item)

    @contextlib.contextmanager
    def __storage_adapter_for_write(self, data_item: DataItem.DataItem, n_bytes: int, data_shape_and_dtype: tuple[typing.Tuple[int, ...], numpy.typing.DTypeLike] | None, *, is_reserve: bool) -> typing.Iterator[DataItemStorageAdapter]:
        # give the storage adapter for a write of data of n_bytes, of the shape and dtype if any, or for a reserve: the
        # data item's adapter, or a new one of the next generation if the data needs another storage type, or the handler
        # needs a new file for the write. after the write to a new adapter, write the properties, switch the data item to
        # it, and delete the old file.
        storage_adapter = self.__storage_adapter_map.get(data_item.uuid)
        assert storage_adapter
        storage_handler = storage_adapter.storage_handler
        storage_handler_attributes = make_storage_handler_attributes(data_item, n_bytes)
        file_handler_factory = self._get_storage_handler_factory(storage_handler_attributes)
        needs_new_file = data_shape_and_dtype is not None and storage_handler.needs_new_file(*data_shape_and_dtype, is_reserve=is_reserve)
        if file_handler_factory.get_storage_handler_type() == storage_handler.storage_handler_type and not needs_new_file:
            yield storage_adapter
            return
        generation = storage_adapter.generation + 1
        new_storage_handler = self._make_replacement_storage_handler(storage_handler, file_handler_factory, storage_handler_attributes, generation)
        new_storage_adapter = DataItemStorageAdapter(new_storage_handler, storage_adapter.properties, generation)
        try:
            yield new_storage_adapter
            new_storage_adapter.rewrite_item(data_item)
        except BaseException:
            # delete the new file on any failure, an interrupt included, and keep the old one.
            try:
                self._delete_unused_storage_handler(new_storage_handler, reason="write failed")
            finally:
                new_storage_handler.close()
            raise
        self.__storage_adapter_map[data_item.uuid] = new_storage_adapter
        data_files_logger.debug("data file replaced: %s, data item %s, previous file %s", new_storage_handler.reference, data_item.uuid, storage_handler.reference)
        self._delete_unused_storage_handler(storage_handler, reason="replaced")
        storage_handler.close()

    def __write_data_item_data(self, data_item: DataItem.DataItem, data: StorageHandler.StoredData | None) -> None:
        # the data item decides when to write its data, since it writes data which isn't a numpy array during its write delay.
        n_bytes = typing.cast(int, numpy.prod(data.shape, dtype=numpy.int64)) * numpy.dtype(data.dtype).itemsize if data is not None else 0
        data_shape_and_dtype = (data.shape, data.dtype) if data is not None else None
        with self.__storage_adapter_for_write(data_item, n_bytes, data_shape_and_dtype, is_reserve=False) as storage_adapter:
            storage_adapter.update_data(data_item, data, data_item.data_descriptor)

    def __reserve_data_item_data(self, data_item: DataItem.DataItem, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, data_descriptor: DataAndMetadata.DataDescriptor) -> None:
        n_bytes = typing.cast(int, numpy.prod(data_shape, dtype=numpy.int64)) * numpy.dtype(data_dtype).itemsize
        with self.__storage_adapter_for_write(data_item, n_bytes, (data_shape, data_dtype), is_reserve=True) as storage_adapter:
            storage_adapter.reserve_data(data_item, data_shape, data_dtype, data_descriptor)

    def __rewrite_data_item_properties(self, data_item: DataItem.DataItem) -> None:
        if not self.is_write_delayed(data_item):
            storage_adapter = self.__storage_adapter_map.get(data_item.uuid)
            assert storage_adapter
            storage_adapter.rewrite_item(data_item)

    def __restore_item(self, data_item_uuid: uuid.UUID) -> typing.Optional[PersistentDictType]:
        return self._restore_item(data_item_uuid)


class FileProjectStorageSystemMigrationStage(ProjectStorageSystemMigrationStage):
    def __init__(self, library_path: pathlib.Path, library_folder: pathlib.Path) -> None:
        self.library_path = library_path
        self.library_folder = library_folder



class FileProjectStorageSystem(ProjectStorageSystem):

    def __init__(self, project_path: pathlib.Path, project_data_path: pathlib.Path | None = None, *, settings: ProjectStorageSettings | None = None) -> None:
        super().__init__()
        self.__project_path = project_path
        self.__project_data_path = project_data_path
        self.__settings = settings or ProjectStorageSettings()
        # the idle files of this storage's handlers, closed once they have been idle for the delay.
        self.__idle_files = StorageHandler.IdleFiles(delay=self.__settings.idle_file_delay, clock=self.__settings._test_clock)
        self._file_handler_factories: list[StorageHandler.StorageHandlerFactoryLike] = [NDataHandler.NDataHandlerFactory(), HDF5Handler.HDF5HandlerFactory(self.__idle_files)]

        # the data file of each removed data item, by uuid. removing a data item adds its file, and so does the load
        # for a data item which the project lists as removed. an undo of the removal reads the data item back from the
        # file, and the restored data item takes the file. the close deletes the files which remain. main thread only.
        self.__removed_file_paths: dict[uuid.UUID, pathlib.Path] = dict()

        # the data items which have a file of another version, whose items the close keeps. only the main thread changes
        # them.
        self.__other_version_data_item_uuids: set[uuid.UUID] = set()

        # whether the load read every file of an existing data folder, and so found the removed data items' files.
        self.__is_data_folder_scanned = False

        # whether the scan of the data folder found a file with a data file's extension which no handler takes.
        self.__has_unmatched_data_file = False

    def close(self) -> None:
        super().close()
        self.__idle_files.close()
        StorageHandler.delete_unused_data_files()

    def close_released_files(self) -> None:
        self.__idle_files.close_idle_files()
        StorageHandler.delete_unused_data_files()

    def normalize_project_data_path(self) -> None:
        # in order to be resilient to name changes, first make a list of folders in project_data_folders which
        # (1) can be constructed and (2) which exist. if none actually exist, see if one exists based on the
        # root name. then, if a folder exists, use it. otherwise, use the first one that can be constructed from
        # either the project_data_folders or the root name. this method is expected to supply a project_data_path
        # that can be written; the case where the project is created is where the folder will not exist in the
        # first place.
        project_data_folder_paths = list()
        existing_project_data_folder_paths = list()
        # always prefer the index file root with " Data" suffix first
        project_data_folder_path = self.__project_path.with_name(self.__project_path.stem + " Data")
        if not project_data_folder_path.is_absolute():
            project_data_folder_path = self.__project_path.parent / project_data_folder_path
        project_data_folder_paths.append(project_data_folder_path)
        if project_data_folder_path.exists():
            existing_project_data_folder_paths.append(project_data_folder_path)
        # now check for any folders listed in the properties of the index file
        for project_data_folder in self.get_properties().get("project_data_folders", list()):
            project_data_folder_path = pathlib.Path(project_data_folder)
            if not project_data_folder_path.is_absolute():
                project_data_folder_path = self.__project_path.parent / project_data_folder_path
            project_data_folder_paths.append(project_data_folder_path)
            if project_data_folder_path.exists():
                existing_project_data_folder_paths.append(project_data_folder_path)
        if existing_project_data_folder_paths:
            self.__project_data_path = existing_project_data_folder_paths[0]
        else:
            self.__project_data_path = project_data_folder_paths[0] if len(project_data_folder_paths) > 0 else self.__project_data_path

    def check_project_data(self) -> None:
        # skip a project of another version, since loading reads no items from it; it is upgraded instead.
        if self.storage_version != PROJECT_VERSION:
            return
        project_data_path = self.__project_data_path
        assert project_data_path is not None
        if project_data_path.is_dir():
            return
        # each display data channel references a data item, which is stored in the data folder.
        display_items = self.get_properties().get("display_items", list())
        if any(display_data_channel.get("data_item_reference") for display_item in display_items for display_data_channel in display_item.get("display_data_channels", list())):
            raise ProjectDataMissingError(project_data_path)

    @property
    def project_path(self) -> pathlib.Path:
        return self.__project_path

    def _read_untransformed_properties(self) -> PersistentDictType:
        properties = dict()
        if self.__project_path and self.__project_path.exists():
            with self.__project_path.open("r") as fp:
                properties = json.load(fp)
        return properties

    def _write_untransformed_properties(self, untransformed_properties: PersistentDictType) -> None:
        self.__write_properties_inner(untransformed_properties)

    def __write_properties_inner(self, properties: PersistentDictType) -> None:
        # properties must be json-clean and may be modified.
        if self.__project_path:
            # atomically overwrite
            with Utility.AtomicFileWriter(self.__project_path) as fp:
                project_data_paths = list()
                for project_data_path in [self.__project_data_path] if self.__project_data_path else []:
                    if project_data_path.parent == self.__project_path.parent:
                        project_data_path = project_data_path.relative_to(project_data_path.parent)
                    project_data_paths.append(project_data_path)
                project_uuid = uuid.uuid4()
                properties.setdefault("uuid", str(project_uuid))
                properties.setdefault("version", PROJECT_VERSION)
                properties["project_data_folders"] = [str(project_data_path) for project_data_path in project_data_paths]
                # json.dumps uses the C encoder, whereas json.dump always uses the much slower pure Python encoder.
                fp.write(json.dumps(properties))

    def get_identifier(self) -> str:
        return str(self.__project_path)

    def _get_storage_handler_factory(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes) -> StorageHandler.StorageHandlerFactoryLike:
        # if there are two handlers, first is small, second is large
        # if there is only one handler, it is used in all cases
        is_large_format = storage_handler_attributes.n_bytes > self.__settings.large_format_size
        return self._file_handler_factories[-1] if is_large_format else self._file_handler_factories[0]

    def _make_storage_handler(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes, file_handler_factory: typing.Optional[StorageHandler.StorageHandlerFactoryLike] = None) -> StorageHandler.StorageHandler:
        file_handler_factory = file_handler_factory if file_handler_factory else self._get_storage_handler_factory(storage_handler_attributes)
        assert self.__project_data_path is not None
        return file_handler_factory.make(self.__project_data_path / self.__get_base_path(storage_handler_attributes))

    def _find_storage_handlers(self) -> typing.Sequence[StorageHandler.StorageHandler]:
        file_paths = self.__find_file_paths(self.__project_data_path)
        storage_handlers = self.__make_storage_handlers(file_paths)
        # a handler doesn't take a data file which it can't open, such as an ndata file which another program holds.
        data_file_extensions = {file_handler_factory.get_extension() for file_handler_factory in self._file_handler_factories}
        storage_handler_paths = {pathlib.Path(storage_handler.reference) for storage_handler in storage_handlers}
        self.__has_unmatched_data_file = any(pathlib.Path(file_path).suffix in data_file_extensions and pathlib.Path(file_path) not in storage_handler_paths for file_path in file_paths)
        return storage_handlers

    def get_combined_properties(self) -> typing.Tuple[PersistentDictType, typing.Sequence[Persistence.ReaderError]]:
        is_data_folder_present = self.__project_data_path is not None and self.__project_data_path.exists()
        combined_properties, reader_errors = super().get_combined_properties()
        # a file which the load can't read, or which no handler takes, may be that of a removed data item.
        self.__is_data_folder_scanned = is_data_folder_present and not reader_errors and not self.__has_unmatched_data_file
        return combined_properties, reader_errors

    def _note_removed_data_file(self, data_item_uuid: uuid.UUID, storage_handler: StorageHandler.StorageHandler) -> None:
        self.__removed_file_paths[data_item_uuid] = pathlib.Path(storage_handler.reference)

    def _note_data_item_of_other_version(self, data_item_uuid: uuid.UUID) -> None:
        self.__other_version_data_item_uuids.add(data_item_uuid)

    def _remove_storage_handler(self, storage_handler: StorageHandler.StorageHandler, *, data_item_uuid: uuid.UUID) -> None:
        file_path = pathlib.Path(storage_handler.reference)
        storage_handler.prepare_move()  # the handler closes its file.
        # the removal of a data item can be undone, so its file stays in place until the close deletes it.
        self.__removed_file_paths[data_item_uuid] = file_path
        data_files_logger.debug("data file of a removed data item: %s, data item %s", file_path, data_item_uuid)

    def _make_replacement_storage_handler(self, storage_handler: StorageHandler.StorageHandler, file_handler_factory: StorageHandler.StorageHandlerFactoryLike, storage_handler_attributes: StorageHandler.StorageHandlerAttributes, generation: int) -> StorageHandler.StorageHandler:
        # a new file of the same type goes beside the old file, with the generation as a suffix. a new file of another
        # type is named for the data item, unless another file has that path.
        if file_handler_factory.get_storage_handler_type() == storage_handler.storage_handler_type:
            return file_handler_factory.make(StorageHandler.make_replacement_data_file_path(pathlib.Path(storage_handler.reference), generation))
        assert self.__project_data_path is not None
        file_path = pathlib.Path(file_handler_factory.make_path(self.__project_data_path / self.__get_base_path(storage_handler_attributes)))
        if file_path.exists():
            file_path = StorageHandler.make_replacement_data_file_path(file_path, generation)
        return file_handler_factory.make(file_path)

    def _delete_unused_storage_handler(self, storage_handler: StorageHandler.StorageHandler, *, reason: str) -> None:
        storage_handler.prepare_move()  # release the file, since the delete refuses a file which this process holds open.
        StorageHandler.delete_unused_data_file(pathlib.Path(storage_handler.reference), reason=reason)

    def _restore_item(self, data_item_uuid: uuid.UUID) -> typing.Optional[PersistentDictType]:
        # an undo reads the removed data item back from its data file.
        file_path = self.__removed_file_paths.get(data_item_uuid)
        if file_path is None or not file_path.exists():
            return None
        file_handler_factory = self.__get_file_handler_factory_for_file(str(file_path))
        if file_handler_factory is None:
            return None
        with contextlib.closing(file_handler_factory.make(file_path)) as storage_handler:
            properties = storage_handler.read_properties()
        return Migration.transform_to_latest(properties)

    def _take_restored_storage_handler(self, data_item_uuid: uuid.UUID) -> StorageHandler.StorageHandler | None:
        if (file_path := self.__removed_file_paths.pop(data_item_uuid, None)) is not None:
            file_handler_factory = self.__get_file_handler_factory_for_file(str(file_path))
            assert file_handler_factory is not None
            data_files_logger.debug("data file restored: %s, data item %s", file_path, data_item_uuid)
            return file_handler_factory.make(file_path)
        return None

    def delete_removed_data_files(self, data_item_uuids: typing.AbstractSet[uuid.UUID]) -> typing.AbstractSet[uuid.UUID]:
        # a missing data folder, or a load which didn't read every file, may have missed a listed data item's files, and
        # a file of another version stays, so their items stay listed.
        if self.__project_data_path is None or not self.__project_data_path.exists():
            return set()
        deleted_data_item_uuids = set()
        for data_item_uuid in sorted(data_item_uuids):
            file_path = self.__removed_file_paths.pop(data_item_uuid, None)
            if file_path is None:
                if self.__is_data_folder_scanned and data_item_uuid not in self.__other_version_data_item_uuids:
                    deleted_data_item_uuids.add(data_item_uuid)
                continue
            is_item_kept = data_item_uuid in self.__other_version_data_item_uuids
            try:
                StorageHandler.delete_data_file(file_path, reason=f"data item {data_item_uuid} removed")
            except FileNotFoundError:
                # another program deleted the file since the load, which is what the delete intends.
                data_files_logger.debug("data file already deleted: %s, reason data item %s removed", file_path, data_item_uuid)
            except OSError as e:
                logging.getLogger("loader").warning(f"Unable to delete removed data file {file_path} ({e}).")
                data_files_logger.debug("removed data file delete refused: %s, error %s", file_path, e)
                is_item_kept = True
            if not is_item_kept:
                deleted_data_item_uuids.add(data_item_uuid)
        return deleted_data_item_uuids

    def _prune(self) -> None:
        if self.__project_data_path:
            trash_dir = self.__project_data_path / "trash"
            for file_path in trash_dir.rglob("*"):
                # earlier releases move the files of removed data items into the trash folder, and empty it at startup.
                file_path.unlink()
                data_files_logger.debug("trash file deleted at load: %s", file_path)

    def _is_storage_handler_named_for_data_item(self, storage_handler: StorageHandler.StorageHandler, data_item_uuid: uuid.UUID) -> bool:
        return pathlib.Path(storage_handler.reference).stem == self.__get_data_file_stem(data_item_uuid)

    def _set_aside_duplicate_storage_handler(self, storage_handler: StorageHandler.StorageHandler, data_item_uuid: uuid.UUID) -> None:
        # move the file to the duplicates folder beside the data folder, which no release reads, so that the user can
        # recover it. a file which cannot be moved stays in place; the next load chooses the same file over it again. a
        # refused move leaves the folders which it made, and a data folder on another volume than its parent refuses
        # every move.
        file_path = pathlib.Path(storage_handler.reference)
        assert self.__project_data_path is not None
        if not self.__project_data_path.name:
            # a data folder at the root of a volume has no folder beside it.
            logging.getLogger("loader").warning(f"Unable to move data file {file_path}, since the data folder is the root of a volume.")
            return
        duplicates_path = self.__project_data_path.with_name(self.__project_data_path.name + " Duplicates")
        target_file_path = duplicates_path / file_path.relative_to(self.__project_data_path)
        suffix_number = 2
        while target_file_path.exists():
            target_file_path = target_file_path.with_name(f"{file_path.stem} {suffix_number}{file_path.suffix}")
            suffix_number += 1
        try:
            StorageHandler.move_data_file(file_path, target_file_path, reason=f"another file of data item {data_item_uuid} chosen, at load")
            logging.getLogger("loader").warning(f"Moved data file {file_path} to {target_file_path}.")
        except FileNotFoundError:
            # a file which another program moved or deleted since the read leaves nothing to move.
            data_files_logger.debug("data file already gone: %s, data item %s, at load", file_path, data_item_uuid)
        except OSError as e:
            logging.getLogger("loader").warning(f"Unable to move data file {file_path} ({e}).")
            data_files_logger.debug("data file move at load refused: %s, data item %s, error %s", file_path, data_item_uuid, e)

    def _delete_incomplete_storage_handler(self, storage_handler: StorageHandler.StorageHandler) -> None:
        # a file which cannot be deleted stays in place for the next load.
        self.__delete_data_file_at_load(pathlib.Path(storage_handler.reference), reason="incomplete")

    # delete a data file which the load closed, and report a refused delete on the loader log.
    def __delete_data_file_at_load(self, file_path: pathlib.Path, *, reason: str) -> None:
        try:
            StorageHandler.delete_data_file(file_path, reason=f"{reason}, at load")
        except FileNotFoundError:
            # a file which vanished since the scan is already gone, as the delete intends.
            data_files_logger.debug("data file already gone: %s, reason %s, at load", file_path, reason)
        except OSError as e:
            logging.getLogger("loader").warning(f"Unable to delete data file {file_path} ({e}).")
            data_files_logger.debug("data file delete at load refused: %s, reason %s, error %s", file_path, reason, e)

    def _migrate_data_item(self, reader_info: ReaderInfo, index: int, count: int) -> typing.Optional[ReaderInfo]:
        storage_handler = reader_info.storage_handler
        properties = reader_info.properties
        properties = Utility.clean_dict(copy.deepcopy(properties) if properties else dict())
        data_item_uuid = uuid.UUID(typing.cast(str, properties["uuid"]))
        old_data_item = DataItem.DataItem(item_uuid=data_item_uuid)
        with contextlib.closing(old_data_item):
            old_data_item.begin_reading()
            old_data_item.read_from_dict(properties)
            old_data_item.finish_reading()
            old_data_item_path = storage_handler.reference
            # ask the storage system for the file handler for the data item path
            file_handler_factory = self.__get_file_handler_factory_for_file(str(old_data_item_path))
            # ask the storage system to make a storage handler (an instance of a file handler) for the data item
            # this ensures that the storage handler (file format) is the same as before.
            with contextlib.closing(self._make_storage_handler(make_storage_handler_attributes(old_data_item), file_handler_factory)) as target_storage_handler:
                if target_storage_handler and storage_handler.reference != target_storage_handler.reference:
                    os.makedirs(os.path.dirname(target_storage_handler.reference), exist_ok=True)
                    target_storage_handler.prepare_move()
                    shutil.copyfile(storage_handler.reference, target_storage_handler.reference)
                    shutil.copystat(storage_handler.reference, target_storage_handler.reference)
                    target_storage_handler.write_properties(Migration.transform_from_latest(copy.deepcopy(properties)), datetime.datetime.now())
                    logging.getLogger("migration").info(f"Copying data item ({index + 1}/{count}) {data_item_uuid} to new library.")
                    return ReaderInfo(properties, [False], target_storage_handler, target_storage_handler.reference)
            logging.getLogger("migration").warning(f"Unable to copy data item {data_item_uuid} to new library.")
            return None

    def _migrate_library_properties(self, library_properties: PersistentDictType, reader_info_list: typing.List[ReaderInfo]) -> None:
        self.__write_properties_inner(Utility.clean_dict(library_properties))
        for reader_info in reader_info_list:
            data_item_properties = Utility.clean_dict(reader_info.properties if reader_info.properties else dict())
            if data_item_properties.get("version", 0) == DataItem.DataItem.writer_version:
                # file modified dates are stored as local timestamps
                earliest_datetime = datetime.datetime.fromtimestamp(0).isoformat()
                created = typing.cast(str, data_item_properties.get("created", earliest_datetime))
                file_datetime = DataItem.DatetimeToStringConverter().convert_back(created) or datetime.datetime.now()
                # storage handler has already been closed; writing properties MAY reopen it.
                # close it by "prepare for move".
                # this should be redesigned so that storage handler lifetime is well defined.
                # TODO: storage handler open/close is bad design.
                reader_info.storage_handler.write_properties(reader_info.properties, file_datetime)
                reader_info.storage_handler.prepare_move()

    @staticmethod
    def _get_migration_paths(library_path: pathlib.Path) -> typing.List[typing.Tuple[pathlib.Path, pathlib.Path]]:
        return [
            (library_path / "Nion Swift Library 13.nslib", library_path / "Nion Swift Data 13"),
            (library_path / "Nion Swift Library 12.nslib", library_path / "Nion Swift Data 12"),
            (library_path / "Nion Swift Workspace.nslib", library_path / "Nion Swift Data 11"),
            (library_path / "Nion Swift Workspace.nslib", library_path / "Nion Swift Data 10"),
            (library_path / "Nion Swift Workspace.nslib", library_path / "Nion Swift Data"),
        ]

    def _get_migration_stages(self) -> typing.Sequence[ProjectStorageSystemMigrationStage]:
        return list([FileProjectStorageSystemMigrationStage(p, f) for p, f in self._get_migration_paths(self.__project_path.parent)])

    def _read_library_properties(self, migration_stage: ProjectStorageSystemMigrationStage) -> PersistentDictType:
        migration_stage = typing.cast(FileProjectStorageSystemMigrationStage, migration_stage)
        properties = dict()
        project_path = migration_stage.library_path
        if project_path and os.path.exists(project_path):
            try:
                with project_path.open("r") as fp:
                    properties = json.load(fp)
            except Exception:
                os.replace(project_path, project_path.with_suffix(".bak"))
        return properties

    def _find_data_items(self, migration_stage: ProjectStorageSystemMigrationStage) -> typing.Sequence[StorageHandler.StorageHandler]:
        migration_stage = typing.cast(FileProjectStorageSystemMigrationStage, migration_stage)
        return self.__make_storage_handlers(self.__find_file_paths(migration_stage.library_folder))

    @staticmethod
    def __get_data_file_stem(data_item_uuid: uuid.UUID) -> str:
        # data_item_uuid.bytes.encode('base64').rstrip('=\n').replace('/', '_')
        # and back: data_item_uuid = uuid.UUID(bytes=(slug + '==').replace('_', '/').decode('base64'))
        # also:

        def encode(uuid_: uuid.UUID, alphabet: str) -> str:
            result = str()
            uuid_int = uuid_.int
            while uuid_int:
                uuid_int, digit = divmod(uuid_int, len(alphabet))
                result += alphabet[digit]
            return result

        return "data_" + encode(data_item_uuid, "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890")  # 25 character results

    def __get_base_path(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes) -> pathlib.Path:
        created_local = storage_handler_attributes.created_local
        session_id = storage_handler_attributes.session_id
        path_components = created_local.strftime("%Y-%m-%d").split('-')
        session_id = session_id if session_id else created_local.strftime("%Y%m%d-000000")
        path_components.append(session_id)
        path_components.append(self.__get_data_file_stem(storage_handler_attributes.uuid))
        return pathlib.Path(*path_components)

    def __get_file_handler_factory_for_file(self, path: str) -> typing.Optional[StorageHandler.StorageHandlerFactoryLike]:
        for file_handler_factory in self._file_handler_factories:
            if file_handler_factory.is_matching(path):
                return file_handler_factory
        return None

    def __find_file_paths(self, directory: typing.Optional[pathlib.Path]) -> typing.AbstractSet[str]:
        # the absolute paths of the files in the directory which may be data files.
        absolute_file_paths = set()
        if directory and directory.exists():
            for file_path in directory.rglob("*"):
                if file_path.parent.name != "trash":
                    if not file_path.name.startswith("."):
                        absolute_file_paths.add(str(file_path))
        return absolute_file_paths

    def __make_storage_handlers(self, absolute_file_paths: typing.AbstractSet[str]) -> typing.Sequence[StorageHandler.StorageHandler]:
        # make a storage handler for each of the files which is a data file.
        storage_handlers = list()
        for file_handler_factory in self._file_handler_factories:
            for data_file in filter(file_handler_factory.is_matching, absolute_file_paths):
                try:
                    storage_handler = file_handler_factory.make(pathlib.Path(data_file))
                    assert storage_handler.is_valid
                    storage_handlers.append(storage_handler)
                except Exception as e:
                    logging.error("Exception reading file: %s", data_file)
                    logging.error(str(e))
                    raise
        return storage_handlers

    def rename_project(self, name: str) -> ProjectNameResult:
        """Renames the project file and data folder. See ProjectStorageSystem.rename_project.

        The returned ProjectNameResult.project_path will be the new project path.
        ProjectNameResult.error_messages will be empty when the rename was successful otherwise it will contain error message for the user, the exception is written separately to the logger.
        The project file and data folder (if the data folder exists) are attempted to be renamed.
        If the data folder did exist but failed be renamed then this will attempt to undo the renaming of the project file and return an error message.
        If undoing the renaming of the project file fails then the project file's name will have changed, but there will still be an error message.
        A project whose version is newer, as is_newer_project_version decides, isn't renamed, and an error message is returned.
        """
        self.load_properties()
        # the rename rewrites the index file in the format of this release.
        if is_newer_project_version(self.storage_version):
            return ProjectNameResult([_("Unable to rename the project, since a newer version of Nion Swift saved it.")], self.__project_path)
        self.normalize_project_data_path()
        # normalize_project_data_path can set the data path to a non-existent directory instead of None, so if it doesn't exist we set it to None
        old_data_path = self.__project_data_path
        if old_data_path is None or not old_data_path.is_dir():
            old_data_path = None
        old_project_path = self.__project_path
        new_project_path = old_project_path.parent / f"{name}.nsproj"
        new_data_path = old_data_path.parent / f"{name} Data" if old_data_path else None

        if new_project_path.exists():
            return ProjectNameResult([_("Failed to rename project. Project file with target name already exists.")], self.__project_path)
        if new_data_path and new_data_path.exists():
            return ProjectNameResult([_("Failed to rename project. Project data folder with target name already exists.")], self.__project_path)

        try:
            self.__project_path = old_project_path.rename(new_project_path)
        except OSError as e:
            logging.exception("Failed to rename project. Renaming Project File gave an exception:\n" + str(e))
            return ProjectNameResult([_("Exception while renaming the Project File")], self.__project_path)

        error_messages = []
        try:
            # If the directory doesn't exist then don't try renaming it
            if old_data_path is not None and new_data_path is not None:
                self.__project_data_path = old_data_path.rename(new_data_path)
        except OSError as e:
            error_messages.append(_("Exception while renaming the Data Folder"))
            logging.exception("Failed to rename project. Renaming Data Folder gave an exception:\n" + str(e))
            try:  # Try to undo the rename of the project file when the data folder failed to rename
                if new_project_path.exists():
                    self.__project_path = new_project_path.rename(old_project_path)
            except OSError as e2:
                error_messages.append(_("WARNING: Project File and Data Folder names have diverged"))
                logging.exception("Failed to undo Data Folder rename. Renaming project file gave exception:\n" + str(e2))

        # Trigger the writing of the project_data_folders in the project file
        self._write_untransformed_properties(self._untransform_properties(self.get_properties()))
        return ProjectNameResult(error_messages, self.__project_path)


def check_file_project_name_is_available(name: str, directory: str) -> ProjectNameResult:
    """Check if the provided project name is available for use as a FileProjectStorageSystem project.

    Checks the base directory exists then checks that no existing project file or data folder is in that directory with the same name.
    Returns ProjectNameResult with the calculated project_path and error_messages.
    """
    error_messages: list[str] = []
    directory_path = pathlib.Path(directory)
    new_project_path = pathlib.Path(directory) / f"{name}.nsproj"
    if not directory_path.is_dir():
        error_messages.append(_("Base Directory") + f" \"{directory_path}\" " + _("doesn't exist"))
        return ProjectNameResult(error_messages, new_project_path)

    new_data_path = new_project_path.parent / f"{name} Data"
    new_project_path_exists = new_project_path.exists()
    data_path_exists = new_data_path.exists()
    if new_project_path_exists:
        error_messages.append(_("Project Name") + f" \"{new_project_path.name}\" " + _("already exists"))
    if data_path_exists:
        error_messages.append(_("Data Folder") + f" \"{new_data_path.stem}\" " + _("already exists"))

    return ProjectNameResult(error_messages, new_project_path)


class MemoryStorageHandler(StorageHandler.StorageHandler):

    def __init__(self, uuid_: str, data_properties_map: typing.Dict[str, PersistentDictType],
                 data_map: typing.Dict[str, _NDArray], data_read_event: Event.Event) -> None:
        self.__uuid = uuid_
        self.__data_properties_map = data_properties_map
        self.__data_map = data_map
        self.__data_read_event = data_read_event
        self._write_properties_count = 0

    def close(self) -> None:
        self.__uuid = typing.cast(str, None)
        self.__data_properties_map = typing.cast(typing.Dict[str, PersistentDictType], None)
        self.__data_map = typing.cast(typing.Dict[str, _NDArray], None)

    @property
    def factory(self) -> StorageHandler.StorageHandlerFactoryLike:
        return MemoryStorageHandlerFactory()

    @property
    def storage_handler_type(self) -> str:
        return "memory"

    @property
    def reference(self) -> str:
        return str(self.__uuid)

    @property
    def is_valid(self) -> bool:
        return True

    def read_properties(self) -> PersistentDictType:
        return copy.deepcopy(self.__data_properties_map.get(self.__uuid, dict()))

    def read_data(self) -> typing.Optional[_NDArray]:
        self.__data_read_event.fire(self.__uuid)
        return self.__data_map.get(self.__uuid)

    def write_properties(self, properties: PersistentDictType, file_datetime: datetime.datetime) -> None:
        self._write_properties_count += 1
        self.__data_properties_map[self.__uuid] = Utility.clean_dict(properties)

    def write_data(self, data: StorageHandler.StoredData, data_descriptor: DataAndMetadata.DataDescriptor, file_datetime: datetime.datetime) -> None:
        self.__data_map[self.__uuid] = numpy.copy(data)

    def reserve_data(self, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, data_descriptor: DataAndMetadata.DataDescriptor, file_datetime: datetime.datetime) -> None:
        self.__data_map[self.__uuid] = numpy.zeros(data_shape, data_dtype)

    def prepare_move(self) -> None:
        pass

    def needs_new_file(self, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, *, is_reserve: bool) -> bool:
        return False


class MemoryStorageHandlerFactory(StorageHandler.StorageHandlerFactoryLike):

    def get_storage_handler_type(self) -> str:
        return "memory"

    def is_matching(self, file_path: str) -> bool:
        return True

    def make(self, file_path: pathlib.Path) -> StorageHandler.StorageHandler:
        return MemoryStorageHandler(str(uuid.uuid4()), dict(), dict(), Event.Event())

    def make_path(self, file_path: pathlib.Path) -> str:
        return str(file_path)

    def get_extension(self) -> str:
        return ".memory"


class MemoryProjectStorageSystem(ProjectStorageSystem):

    def __init__(self, *, library_properties: typing.Optional[PersistentDictType] = None,
                 data_properties_map: typing.Optional[typing.Dict[str, PersistentDictType]] = None,
                 data_map: typing.Optional[typing.Dict[str, _NDArray]] = None,
                 trash_map: typing.Optional[typing.Dict[str, PersistentDictType]] = None,
                 data_read_event: typing.Optional[Event.Event] = None) -> None:
        super().__init__()
        self.__library_properties = library_properties if library_properties is not None else dict()
        self.__data_properties_map = data_properties_map if data_properties_map is not None else dict()
        self.__data_map = data_map if data_map is not None else dict()
        self.__trash_map = trash_map if trash_map is not None else dict()
        self._test_data_read_event = data_read_event or Event.Event()
        self._write_count = 0

    def _read_untransformed_properties(self) -> PersistentDictType:
        return copy.deepcopy(self.__library_properties)

    def _write_untransformed_properties(self, untransformed_properties: PersistentDictType) -> None:
        self._write_count += 1
        self.__library_properties.clear()
        self.__library_properties.update(untransformed_properties)

    def get_identifier(self) -> str:
        return "memory"

    def _get_storage_handler_factory(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes) -> StorageHandler.StorageHandlerFactoryLike:
        return MemoryStorageHandlerFactory()

    def _make_storage_handler(self, storage_handler_attributes: StorageHandler.StorageHandlerAttributes, file_handler: typing.Optional[StorageHandler.StorageHandlerFactoryLike] = None) -> MemoryStorageHandler:
        data_item_uuid_str = str(storage_handler_attributes.uuid)
        return MemoryStorageHandler(data_item_uuid_str, self.__data_properties_map, self.__data_map, self._test_data_read_event)

    def _find_storage_handlers(self) -> typing.Sequence[StorageHandler.StorageHandler]:
        storage_handlers = list()
        for key in sorted(self.__data_properties_map):
            self.__data_properties_map[key].setdefault("uuid", str(uuid.uuid4()))
            storage_handlers.append(MemoryStorageHandler(key, self.__data_properties_map, self.__data_map, self._test_data_read_event))
        return storage_handlers

    def _remove_storage_handler(self, storage_handler: StorageHandler.StorageHandler, *, data_item_uuid: uuid.UUID) -> None:
        storage_handler_reference = storage_handler.reference
        data = self.__data_map.pop(storage_handler_reference, None)
        properties = self.__data_properties_map.pop(storage_handler_reference)
        assert storage_handler_reference not in self.__trash_map
        self.__trash_map[storage_handler_reference] = {"data": data, "properties": properties}
        storage_handler.close()

    def delete_removed_data_files(self, data_item_uuids: typing.AbstractSet[uuid.UUID]) -> typing.AbstractSet[uuid.UUID]:
        # the trash map keeps the removed data items, so that a test can restore one after a reload.
        return set()

    def _make_replacement_storage_handler(self, storage_handler: StorageHandler.StorageHandler, file_handler_factory: StorageHandler.StorageHandlerFactoryLike, storage_handler_attributes: StorageHandler.StorageHandlerAttributes, generation: int) -> StorageHandler.StorageHandler:
        return self._make_storage_handler(storage_handler_attributes)

    def _delete_unused_storage_handler(self, storage_handler: StorageHandler.StorageHandler, *, reason: str) -> None:
        # both handlers write the same entry, which the new handler has already updated.
        pass

    def _restore_item(self, data_item_uuid: uuid.UUID) -> typing.Optional[PersistentDictType]:
        data_item_uuid_str = str(data_item_uuid)
        trash_entry = self.__trash_map.pop(data_item_uuid_str)
        assert data_item_uuid_str not in self.__data_properties_map
        assert data_item_uuid_str not in self.__data_map
        self.__data_properties_map[data_item_uuid_str] = Migration.transform_to_latest(trash_entry["properties"])
        self.__data_map[data_item_uuid_str] = trash_entry["data"]
        properties = self.__data_properties_map.get(data_item_uuid_str, dict())
        properties = Migration.transform_to_latest(properties)
        return properties

    def _prune(self) -> None:
        pass  # disabled for testing self.__trash_map = dict()

    def _is_storage_handler_named_for_data_item(self, storage_handler: StorageHandler.StorageHandler, data_item_uuid: uuid.UUID) -> bool:
        return storage_handler.reference == str(data_item_uuid)

    def _set_aside_duplicate_storage_handler(self, storage_handler: StorageHandler.StorageHandler, data_item_uuid: uuid.UUID) -> None:
        # memory storage keeps the duplicate entry; each load chooses the same entry over it.
        pass

    def _delete_incomplete_storage_handler(self, storage_handler: StorageHandler.StorageHandler) -> None:
        # memory storage writes no incomplete entries.
        pass

    def _migrate_data_item(self, reader_info: ReaderInfo, index: int, count: int) -> typing.Optional[ReaderInfo]:
        storage_handler = reader_info.storage_handler
        properties = reader_info.properties
        properties = Utility.clean_dict(copy.deepcopy(properties) if properties else dict())
        if reader_info.changed_ref[0]:
            self.__data_properties_map[storage_handler.reference] = Migration.transform_from_latest(copy.deepcopy(properties))
        return reader_info

    def _migrate_library_properties(self, library_properties: PersistentDictType, reader_info_list: typing.List[ReaderInfo]) -> None:
        self.__library_properties.clear()
        self.__library_properties.update(library_properties)

        data_properties_map = dict()

        for reader_info in reader_info_list:
            data_item_properties = Utility.clean_dict(reader_info.properties if reader_info.properties else dict())
            if data_item_properties.get("version", 0) == DataItem.DataItem.writer_version:
                data_properties_map[reader_info.identifier] = data_item_properties

        def data_item_created(data_item_properties: typing.Tuple[str, PersistentDictType]) -> str:
            # created is a utc timestamp
            earliest_datetime = datetime.datetime.fromtimestamp(0, tz=datetime.timezone.utc).isoformat()
            return typing.cast(str, data_item_properties[1].get("created", earliest_datetime))

        data_properties_map = {k: v for k, v in sorted(data_properties_map.items(), key=data_item_created)}

        self.__data_properties_map.clear()
        self.__data_properties_map.update(data_properties_map)

    def _get_migration_stages(self) -> typing.Sequence[ProjectStorageSystemMigrationStage]:
        return [ProjectStorageSystemMigrationStage()]

    def _read_library_properties(self, migration_stage: ProjectStorageSystemMigrationStage) -> PersistentDictType:
        return copy.deepcopy(self.__library_properties)

    def normalize_project_data_path(self) -> None:
        pass

    def _find_data_items(self, migration_stage: ProjectStorageSystemMigrationStage) -> typing.Sequence[StorageHandler.StorageHandler]:
        return self._find_storage_handlers()


def make_file_persistent_storage_system(path: pathlib.Path) -> Persistence.PersistentStorageInterface:
    return FilePersistentStorageSystem(path)


def make_memory_persistent_storage_system() -> Persistence.PersistentStorageInterface:
    return MemoryPersistentStorageSystem()


def make_index_project_storage_system(project_path: pathlib.Path, *, settings: ProjectStorageSettings | None = None) -> ProjectStorageSystem:
    return FileProjectStorageSystem(project_path, settings=settings)


def make_folder_project_storage_system(project_folder_path: pathlib.Path) -> typing.Optional[ProjectStorageSystem]:
    for project_file, project_dir in FileProjectStorageSystem._get_migration_paths(project_folder_path):
        if project_file.exists():
            return FileProjectStorageSystem(project_file, project_dir)
    return None


def make_memory_project_storage_system(profile_context: typing.Any, _uuid: uuid.UUID, d: PersistentDictType) -> typing.Optional[Persistence.PersistentStorageInterface]:
    storage_system_uuid = d.get("uuid") or _uuid or uuid.uuid4()  # allow d to override project uuid for testing failures
    # the profile context must be valid here.
    new_project_properties = profile_context.x_project_properties.setdefault(storage_system_uuid,
                                                                             {"version": d.get("version", PROJECT_VERSION),
                                                                              "uuid": str(storage_system_uuid)})
    new_data_properties_map = profile_context.x_data_properties_map.setdefault(storage_system_uuid, dict())
    new_data_map = profile_context.x_data_map.setdefault(storage_system_uuid, dict())
    new_trash_map = profile_context.x_trash_map.setdefault(storage_system_uuid, dict())
    library_properties = d.get("project_properties", new_project_properties)
    data_properties_map = d.get("data_properties_map", new_data_properties_map)
    data_map = d.get("data_map", new_data_map)
    trash_map = d.get("trash_map", new_trash_map)
    if profile_context.project_properties is None:
        profile_context.project_properties = library_properties
    if profile_context.data_properties_map is None:
        profile_context.data_properties_map = data_properties_map
    if profile_context.data_map is None:
        profile_context.data_map = data_map
    if profile_context.trash_map is None:
        profile_context.trash_map = trash_map
    # each data read fires the profile context's data read event, so that tests can check which actions read data.
    return MemoryProjectStorageSystem(library_properties=library_properties, data_properties_map=data_properties_map, data_map=data_map, trash_map=trash_map, data_read_event=profile_context._test_data_read_event)

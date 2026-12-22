from __future__ import annotations

# standard libraries
import copy
import dataclasses
import functools
import logging
import operator
import time
import typing
import uuid
import weakref

# local libraries
from nion.swift.model import Cache
from nion.swift.model import Changes
from nion.swift.model import Connection
from nion.swift.model import DataGroup
from nion.swift.model import DataItem
from nion.swift.model import DataStructure
from nion.swift.model import DisplayItem
from nion.swift.model import FileStorageSystem
from nion.swift.model import Persistence
from nion.swift.model import Symbolic
from nion.swift.model import WorkspaceLayout
from nion.utils import Converter
from nion.utils import ListModel

PersistentDictType = typing.Dict[str, typing.Any]

ProjectItemType = typing.Union[DataItem.DataItem, DisplayItem.DisplayItem, DataStructure.DataStructure, Connection.Connection, Symbolic.Computation]


# the value of a removed data item's until, for one which the project deletes when it closes.
UNTIL_CLOSE = "close"


@dataclasses.dataclass(frozen=True)
class RemovedDataItem:
    """A removed data item which the project lists."""

    uuid: uuid.UUID
    """The removed data item's uuid."""

    modified: str | None
    """The data item's modified at the removal, as its file holds it, or None."""

    until: str | None
    """When the project deletes the data item: UNTIL_CLOSE, another value which a later release writes, or None."""


class RemovedItems:
    """The removed items of a project, which the project's index file holds under the removed_items key.

    The value of the key is an object with a list of items, each an object with a type. This release acts on the items of
    type data_item, and keeps the other items and the fields which it doesn't know. A value which isn't an object, and an
    item which isn't an object, can't be read, and are dropped.
    """

    def __init__(self, value: typing.Any) -> None:
        # typing.Any, since the value is read from JSON. dict and list, since this object changes its own copy.
        self.__value: dict[str, typing.Any] = copy.deepcopy(value) if isinstance(value, dict) else dict()
        items = self.__value.get("items")
        self.__value["items"] = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else list()

    @property
    def value(self) -> typing.Mapping[str, typing.Any] | None:
        """Return the value to write under the removed_items key, or None when it holds no items and no other fields."""
        # typing.Any, since the value is written as JSON.
        if not self.__value["items"] and len(self.__value) == 1:
            return None
        return copy.deepcopy(self.__value)

    @property
    def data_items(self) -> typing.Sequence[RemovedDataItem]:
        """Return the removed data items."""
        return [data_item for data_item in (_get_removed_data_item(item) for item in self.__value["items"]) if data_item is not None]

    def add_data_item(self, data_item: RemovedDataItem) -> None:
        """Add a removed data item, in place of any item of the same data item."""
        self.remove_data_items({data_item.uuid})
        item: dict[str, typing.Any] = {"type": "data_item", "uuid": str(data_item.uuid)}
        if data_item.modified is not None:
            item["modified"] = data_item.modified
        if data_item.until is not None:
            item["until"] = data_item.until
        self.__value["items"].append(item)

    def remove_data_items(self, data_item_uuids: typing.AbstractSet[uuid.UUID]) -> None:
        """Remove the items of the data items."""
        self.__value["items"] = [item for item in self.__value["items"] if (data_item := _get_removed_data_item(item)) is None or data_item.uuid not in data_item_uuids]


# the removed data item which the item describes, or None for an item of another type, or one without a valid uuid.
# typing.Any, since the item is read from JSON.
def _get_removed_data_item(item: typing.Mapping[str, typing.Any]) -> RemovedDataItem | None:
    if item.get("type") != "data_item" or not isinstance(item.get("uuid"), str):
        return None
    try:
        data_item_uuid = uuid.UUID(item["uuid"])
    except ValueError:
        return None
    modified = item.get("modified")
    until = item.get("until")
    return RemovedDataItem(data_item_uuid, modified if isinstance(modified, str) else None, until if isinstance(until, str) else None)


class Project(Persistence.PersistentObject):
    """A project manages raw data items, display items, computations, data structures, and connections.

    Projects are stored in project indexes, which are files that describe how to find data and and tracks the other
    project relationships (display items, computations, data structures, connections).

    Projects manage reading, writing, and data migration.
    """

    PROJECT_VERSION = 3

    def __init__(self, storage_system: FileStorageSystem.ProjectStorageSystem, cache_factory: typing.Optional[Cache.CacheFactory] = None) -> None:
        super().__init__()

        self.define_type("project")
        self.define_property("title", str(), hidden=True)
        self.define_relationship("data_items", data_item_factory, insert=self.__data_item_inserted, remove=self.__data_item_removed, hidden=True)
        self.define_relationship("display_items", display_item_factory, insert=self.__display_item_inserted, remove=self.__display_item_removed, hidden=True)
        self.define_relationship("computations", computation_factory, insert=self.__computation_inserted, remove=self.__computation_removed, hidden=True)
        self.define_relationship("data_structures", data_structure_factory, insert=self.__data_structure_inserted, remove=self.__data_structure_removed, hidden=True)
        self.define_relationship("connections", Connection.connection_factory, insert=self.__connection_inserted, remove=self.__connection_removed, hidden=True)
        self.define_relationship("data_groups", DataGroup.data_group_factory, insert=self.__data_group_inserted, remove=self.__data_group_removed, hidden=True)
        self.define_relationship("workspaces", WorkspaceLayout.factory, hidden=True)
        self.define_property("workspace_uuid", converter=Converter.UuidToStringConverter(), hidden=True)
        self.define_property("data_item_references", dict(), changed=self.__property_changed, hidden=True)  # map string key to data item, used for data acquisition channels
        self.define_property("mapped_items", list(), changed=self.__property_changed, hidden=True)  # list of item references, used for shortcut variables in scripts
        self.define_property("filter_id", hidden=True)
        self.define_property("data_group_uuid", converter=Converter.UuidToStringConverter(), hidden=True)
        self.define_property("removed_items", hidden=True)  # the value of the removed_items key, which RemovedItems reads and writes

        self.handle_start_read: typing.Optional[typing.Callable[[], None]] = None
        self.handle_insert_model_item: typing.Optional[typing.Callable[[Persistence.PersistentContainerType, str, int, Persistence.PersistentObject], None]] = None
        self.handle_remove_model_item: typing.Optional[typing.Callable[[Persistence.PersistentContainerType, str, Persistence.PersistentObject, bool], Changes.UndeleteLog]] = None
        self.handle_finish_read: typing.Optional[typing.Callable[[], None]] = None

        self.__has_been_read = False
        self.__project_load_start_time = 0.0

        self._raw_properties: typing.Optional[PersistentDictType] = None
        self.__reader_errors: typing.Sequence[Persistence.ReaderError] = list()

        self.__storage_system = storage_system
        self.__storage_system.set_root_item(self)

        self.__cache_factory = cache_factory
        self.__cache = cache_factory.create_cache() if cache_factory else None

    def close(self) -> None:
        self.handle_start_read = None
        self.handle_insert_model_item = None
        self.handle_remove_model_item = None
        self.handle_finish_read = None
        # the storage closes its files before the removed data items are deleted, so that the deletes aren't refused.
        self.__storage_system.close()
        self.__delete_removed_data_items()
        self.__storage_system = typing.cast(typing.Any, None)
        super().close()
        # released last, so that thumbnails changed while closing the items are written.
        if self.__cache_factory:
            self.__cache_factory.release_cache(typing.cast(Cache.ThumbnailCache, self.__cache))
            self.__cache_factory = None
            self.__cache = None

    @property
    def title(self) -> str:
        return typing.cast(str, self._get_persistent_property_value("title"))

    @title.setter
    def title(self, value: str) -> None:
        self._set_persistent_property_value("title", value)

    @property
    def workspace_uuid(self) -> typing.Optional[uuid.UUID]:
        uuid_str = typing.cast(typing.Optional[str], self._get_persistent_property_value("workspace_uuid"))
        return uuid.UUID(uuid_str) if uuid_str else None

    @workspace_uuid.setter
    def workspace_uuid(self, value: typing.Optional[uuid.UUID]) -> None:
        self._set_persistent_property_value("workspace_uuid", str(value) if value else None)

    @property
    def filter_id(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("filter_id"))

    @filter_id.setter
    def filter_id(self, filter_id: typing.Optional[str]) -> None:
        if filter_id != self.filter_id:
            self._set_persistent_property_value("filter_id", str(filter_id) if filter_id else None)

    @property
    def data_group(self) -> typing.Optional[DataGroup.DataGroup]:
        uuid_str = typing.cast(typing.Optional[str], self._get_persistent_property_value("data_group_uuid"))
        data_group_uuid = uuid.UUID(uuid_str) if uuid_str else None
        for data_group in self.data_groups:
            if data_group.uuid == data_group_uuid:
                return data_group
        return None

    @data_group.setter
    def data_group(self, data_group: typing.Optional[DataGroup.DataGroup]) -> None:
        if data_group != self.data_group:
            self._set_persistent_property_value("data_group_uuid", str(data_group.uuid) if data_group else None)

    @property
    def mapped_items(self) -> typing.List[Persistence._SpecifierType]:
        return list(self._get_persistent_property_value("mapped_items"))

    @mapped_items.setter
    def mapped_items(self, value: typing.List[Persistence._SpecifierType]) -> None:
        self._set_persistent_property_value("mapped_items", value)

    @property
    def data_items(self) -> typing.Sequence[DataItem.DataItem]:
        return typing.cast(typing.Sequence[DataItem.DataItem], self._get_relationship_values("data_items"))

    @property
    def display_items(self) -> typing.Sequence[DisplayItem.DisplayItem]:
        return typing.cast(typing.Sequence[DisplayItem.DisplayItem], self._get_relationship_values("display_items"))

    @property
    def computations(self) -> typing.Sequence[Symbolic.Computation]:
        return typing.cast(typing.Sequence[Symbolic.Computation], self._get_relationship_values("computations"))

    @property
    def data_structures(self) -> typing.Sequence[DataStructure.DataStructure]:
        return typing.cast(typing.Sequence[DataStructure.DataStructure], self._get_relationship_values("data_structures"))

    @property
    def connections(self) -> typing.Sequence[Connection.Connection]:
        return typing.cast(typing.Sequence[Connection.Connection], self._get_relationship_values("connections"))

    @property
    def data_groups(self) -> typing.Sequence[DataGroup.DataGroup]:
        return typing.cast(typing.Sequence[DataGroup.DataGroup], self._get_relationship_values("data_groups"))

    @property
    def workspaces(self) -> typing.Sequence[WorkspaceLayout.WorkspaceLayout]:
        return typing.cast(typing.Sequence[WorkspaceLayout.WorkspaceLayout], self._get_relationship_values("workspaces"))

    @property
    def sorted_workspaces(self) -> typing.Sequence[WorkspaceLayout.WorkspaceLayout]:
        return sorted(self.workspaces, key=operator.attrgetter("timestamp_for_sorting"), reverse=True)

    def open(self) -> None:
        self.__storage_system.reset()  # this makes storage reusable during tests

    def create_proxy(self) -> Persistence.PersistentObjectProxy[Project]:
        container = self.container
        assert container
        return container.create_item_proxy(item=self)

    @property
    def item_specifier(self) -> Persistence.PersistentObjectSpecifier:
        return Persistence.PersistentObjectSpecifier(self.uuid)

    def insert_model_item(self, container: Persistence.PersistentContainerType, name: str, before_index: int, item: Persistence.PersistentObject) -> None:
        # special handling to pass on to the document model
        assert callable(self.handle_insert_model_item)
        self.handle_insert_model_item(container, name, before_index, item)

    def remove_model_item(self, container: Persistence.PersistentContainerType, name: str, item: Persistence.PersistentObject, *, safe: bool = False) -> Changes.UndeleteLog:
        # special handling to pass on to the document model
        assert callable(self.handle_remove_model_item)
        return self.handle_remove_model_item(container, name, item, safe)

    @property
    def storage_location_str(self) -> str:
        return self.__storage_system.get_identifier()

    @property
    def thumbnail_cache(self) -> Cache.ThumbnailCache | None:
        return self.__cache

    @property
    def project_uuid(self) -> typing.Optional[uuid.UUID]:
        return self.__storage_system.storage_uuid

    @property
    def project_state(self) -> str:
        if self.__storage_system.is_storage_empty:
            return "missing"
        project_uuid = self.project_uuid
        project_version = self.project_version
        if project_uuid is not None and project_version is not None:
            if project_version == FileStorageSystem.PROJECT_VERSION:
                return "loaded" if self.__has_been_read else "unloaded"
            elif not FileStorageSystem.is_newer_project_version(project_version):
                return "needs_upgrade"
        # the project has no uuid or version, or has a newer version, which this release can't read or upgrade.
        return "invalid"

    @property
    def project_version(self) -> typing.Optional[int]:
        return self.__storage_system.storage_version

    @property
    def project_filter(self) -> ListModel.Filter:

        # Python 3.9+ weak ref
        def is_display_item_active(project_weak_ref: typing.Any, display_item: DisplayItem.DisplayItem) -> bool:
            return bool(display_item.project == project_weak_ref())

        # use a weak reference to avoid circular references loops that prevent garbage collection
        return ListModel.PredicateFilter(functools.partial(is_display_item_active, weakref.ref(self)))

    @property
    def project_storage_system(self) -> FileStorageSystem.ProjectStorageSystem:
        return self.__storage_system

    def __data_item_inserted(self, name: str, before_index: int, data_item: DataItem.DataItem) -> None:
        self.notify_insert_item("data_items", data_item, before_index)

    def __data_item_removed(self, name: str, index: int, data_item: DataItem.DataItem) -> None:
        self.notify_remove_item("data_items", data_item, index)

    def __display_item_inserted(self, name: str, before_index: int, display_item: DisplayItem.DisplayItem) -> None:
        self.notify_insert_item("display_items", display_item, before_index)

    def __display_item_removed(self, name: str, index: int, display_item: DisplayItem.DisplayItem) -> None:
        self.notify_remove_item("display_items", display_item, index)

    def __data_structure_inserted(self, name: str, before_index: int, data_structure: DataStructure.DataStructure) -> None:
        self.notify_insert_item("data_structures", data_structure, before_index)

    def __data_structure_removed(self, name: str, index: int, data_structure: DataStructure.DataStructure) -> None:
        self.notify_remove_item("data_structures", data_structure, index)

    def __computation_inserted(self, name: str, before_index: int, computation: Symbolic.Computation) -> None:
        self.notify_insert_item("computations", computation, before_index)

    def __computation_removed(self, name: str, index: int, computation: Symbolic.Computation) -> None:
        self.notify_remove_item("computations", computation, index)

    def __connection_inserted(self, name: str, before_index: int, connection: Connection.Connection) -> None:
        self.notify_insert_item("connections", connection, before_index)

    def __connection_removed(self, name: str, index: int, connection: Connection.Connection) -> None:
        self.notify_remove_item("connections", connection, index)

    def __data_group_inserted(self, name: str, before_index: int, data_group: DataGroup.DataGroup) -> None:
        self.notify_insert_item("data_groups", data_group, before_index)

    def __data_group_removed(self, name: str, index: int, data_group: DataGroup.DataGroup) -> None:
        self.notify_remove_item("data_groups", data_group, index)

    def prepare_read_project(self) -> None:
        self.__project_load_start_time = time.time()
        logging.getLogger("loader").info(f"Loading project {self.__storage_system.get_identifier()}")
        self._raw_properties, self.__reader_errors = self.__storage_system.get_combined_properties()  # combines library and data item properties
        self.uuid = uuid.UUID(self._raw_properties.get("uuid", str(uuid.uuid4())))

        for reader_error in self.__reader_errors:
            logging.getLogger("loader").error(f"Error reading {reader_error.identifier} ({reader_error.exception})")
            if False and reader_error.tb is not None:
                import sys
                import traceback
                print(f"Event Listener Traceback (most recent call last)", file=sys.stderr)
                frame_summaries = typing.cast(typing.List[typing.Any], reader_error.tb)
                for line in traceback.StackSummary.from_list(frame_summaries).format():
                    print(line, file=sys.stderr, end="")

    def read_project(self) -> None:
        if callable(self.handle_start_read):
            self.handle_start_read()
        properties = self._raw_properties
        if properties:
            project_version = properties.get("version", None)
            if project_version is not None and project_version == FileStorageSystem.PROJECT_VERSION:
                # only a project which the document model opens loads its removed items here, so the close doesn't
                # delete the removed data items of another project. the project skips its removed data items, and the
                # storage closes their files. an earlier release can change the file of a removed data item. such a
                # data item loads, and the project takes its item out of the removed items.
                removed_items = RemovedItems(properties.get("removed_items"))
                removed_data_items = {removed_data_item.uuid: removed_data_item for removed_data_item in removed_items.data_items}
                self._get_persistent_property("removed_items").set_value(properties.get("removed_items"))
                changed_data_item_uuids = set()
                for item_d in properties.get("data_items", list()):
                    data_item_uuid = uuid.UUID(item_d["uuid"])
                    if (removed_data_item := removed_data_items.get(data_item_uuid)) is not None:
                        if removed_data_item.modified == item_d.get("modified"):
                            self.__storage_system.release_removed_data_item(data_item_uuid)
                            continue
                        changed_data_item_uuids.add(data_item_uuid)
                    self._load_data_item(item_d)
                if changed_data_item_uuids:
                    removed_items.remove_data_items(changed_data_item_uuids)
                    try:
                        self.__set_removed_items(removed_items)
                    except OSError as e:
                        # the index file keeps the items, and the next load takes them out again.
                        logging.getLogger("loader").warning(f"Unable to write the removed items of project {self.uuid} ({e}).")
                for item_d in properties.get("display_items", list()):
                    self._load_display_item(item_d)
                for item_d in properties.get("data_structures", list()):
                    self._load_data_structure(item_d)
                for item_d in properties.get("computations", list()):
                    self._load_computation(item_d)
                for item_d in properties.get("connections", list()):
                    self._load_connection(item_d)
                for item_d in properties.get("data_groups", list()):
                    self._load_data_group(item_d)
                for item_d in properties.get("workspaces", list()):
                    self._load_workspace(item_d)
                workspace_uuid_str = properties.get("workspace_uuid", None)
                workspace_uuid = uuid.UUID(workspace_uuid_str) if workspace_uuid_str else None
                existing_workspace_uuid = self._get_persistent_property_value("workspace_uuid", None)
                if workspace_uuid and existing_workspace_uuid != workspace_uuid:
                    self._get_persistent_property("workspace_uuid").set_value(str(workspace_uuid))
                data_group_uuid_str = properties.get("data_group_uuid", None)
                data_group_uuid = uuid.UUID(data_group_uuid_str) if data_group_uuid_str else None
                existing_data_group_uuid = self._get_persistent_property_value("data_group_uuid", None)
                if data_group_uuid and existing_data_group_uuid != data_group_uuid:
                    self._get_persistent_property("data_group_uuid").set_value(str(data_group_uuid))
                self._get_persistent_property("filter_id").set_value(properties.get("filter_id", None))
                self._get_persistent_property("data_item_references").set_value(properties.get("data_item_references", dict()))
                self._get_persistent_property("mapped_items").set_value(properties.get("mapped_items", list()))
                # only a project of this version repairs its data folder, since an earlier release may still use the
                # data folder of another.
                self.__storage_system.repair_data_files()
                self.__has_been_read = True
                if self.__cache:
                    self.__cache.retain_thumbnails({display_item.uuid for display_item in self.display_items})
        if callable(self.handle_finish_read):
            self.handle_finish_read()
        elapsed_s = int(time.time() - self.__project_load_start_time)
        logging.getLogger("loader").info(f"Loaded project {elapsed_s}s (data items: {len(self.data_items)}, display items: {len(self.display_items)}, data structures: {len(self.data_structures)}, computations: {len(self.computations)}, connections: {len(self.connections)}, data groups: {len(self.data_groups)}, workspaces: {len(self.workspaces)})")

    def _load_data_item(self, item_d: PersistentDictType) -> typing.Optional[DataItem.DataItem]:
        data_item = DataItem.DataItem()
        data_item.begin_reading()
        data_item.read_from_dict(item_d)
        data_item.finish_reading()
        if not self.get_item_by_uuid("data_items", data_item.uuid):
            self.load_item("data_items", len(self.data_items), data_item)
            return data_item
        else:
            data_item.close()
        return None

    def _load_display_item(self, item_d: PersistentDictType) -> None:
        display_item = DisplayItem.DisplayItem()
        display_item.begin_reading()
        display_item.read_from_dict(item_d)
        display_item.finish_reading()
        if not self.get_item_by_uuid("display_items", display_item.uuid):
            self.load_item("display_items", len(self.display_items), display_item)
        else:
            display_item.close()

    def _load_data_structure(self, item_d: PersistentDictType) -> None:
        data_structure = DataStructure.DataStructure()
        data_structure.begin_reading()
        data_structure.read_from_dict(item_d)
        data_structure.finish_reading()
        if not self.get_item_by_uuid("data_structures", data_structure.uuid):
            self.load_item("data_structures", len(self.data_structures), data_structure)
        else:
            data_structure.close()

    def _load_computation(self, item_d: PersistentDictType) -> None:
        computation = Symbolic.Computation()
        computation.begin_reading()
        computation.read_from_dict(item_d)
        computation.finish_reading()
        if not self.get_item_by_uuid("computations", computation.uuid):
            self.load_item("computations", len(self.computations), computation)
            computation.update_script()
            computation.reset()
        else:
            computation.close()

    def _load_connection(self, item_d: PersistentDictType) -> None:
        connection = Connection.connection_factory(typing.cast(typing.Callable[[str], str], item_d.get))
        if connection:
            connection.begin_reading()
            connection.read_from_dict(item_d)
            connection.finish_reading()
            if not self.get_item_by_uuid("connections", connection.uuid):
                self.load_item("connections", len(self.connections), connection)
            else:
                connection.close()

    def _load_data_group(self, item_d: PersistentDictType) -> None:
        data_group = DataGroup.data_group_factory(typing.cast(typing.Callable[[str], str], item_d.get))
        if data_group:
            data_group.begin_reading()
            data_group.read_from_dict(item_d)
            data_group.finish_reading()
            if not self.get_item_by_uuid("data_groups", data_group.uuid):
                self.load_item("data_groups", len(self.data_groups), data_group)
            else:
                data_group.close()

    def _load_workspace(self, item_d: PersistentDictType) -> None:
        workspace = WorkspaceLayout.factory(typing.cast(typing.Callable[[str], str], item_d.get))
        workspace.begin_reading()
        workspace.read_from_dict(item_d)
        workspace.finish_reading()
        if not self.get_item_by_uuid("workspaces", workspace.uuid):
            self.load_item("workspaces", len(self.workspaces), workspace)
        else:
            workspace.close()

    def __property_changed(self, name: str, value: typing.Any) -> None:
        self.notify_property_changed(name)

    def append_data_item(self, data_item: DataItem.DataItem) -> None:
        self.insert_data_item(len(self.data_items), data_item)

    def insert_data_item(self, before_index: int, data_item: DataItem.DataItem) -> None:
        assert not self.get_item_by_uuid("data_items", data_item.uuid)
        # a script which reads an ndata export of a removed data item can insert it again. the inserted data item
        # replaces the removed one, so the files of the removed one are deleted.
        if self.__is_data_item_removed(data_item.uuid):
            removed_items = RemovedItems(self._get_persistent_property_value("removed_items"))
            self.__storage_system.delete_removed_data_files({data_item.uuid})
            removed_items.remove_data_items({data_item.uuid})
            self.__set_removed_items(removed_items)
        self.insert_item("data_items", before_index, data_item)
        data_item.write_data_if_not_delayed()  # initially write to disk

    def remove_data_item(self, data_item: DataItem.DataItem) -> None:
        # the project lists the removed data item.
        removed_items = RemovedItems(self._get_persistent_property_value("removed_items"))
        removed_items.add_data_item(RemovedDataItem(data_item.uuid, self.__storage_system.get_storage_property(data_item, "modified"), UNTIL_CLOSE))
        self.__set_removed_items(removed_items)
        self.remove_item("data_items", data_item)

    def restore_data_item(self, data_item_uuid: uuid.UUID, before_index: int | None = None) -> typing.Optional[DataItem.DataItem]:
        # restore the removed data item, inserting it at before_index or appending it if before_index is None.
        item_d = self.__storage_system.restore_item(data_item_uuid)
        if item_d is not None:
            data_item = DataItem.DataItem(item_uuid=uuid.UUID(item_d.get("uuid")))
            data_item.begin_reading()
            data_item.read_from_dict(item_d)
            data_item.finish_reading()
            assert not self.get_item_by_uuid("data_items", data_item.uuid)
            self.insert_item("data_items", before_index if before_index is not None else len(self.data_items), data_item)
            assert data_item.container == self
            # the data item leaves the removed items once it is back in the project.
            removed_items = RemovedItems(self._get_persistent_property_value("removed_items"))
            removed_items.remove_data_items({data_item.uuid})
            self.__set_removed_items(removed_items)
            return data_item
        return None

    def append_display_item(self, display_item: DisplayItem.DisplayItem) -> None:
        self.insert_display_item(len(self.display_items), display_item)

    def insert_display_item(self, before_index: int, display_item: DisplayItem.DisplayItem) -> None:
        assert not self.get_item_by_uuid("display_items", display_item.uuid)
        self.insert_item("display_items", before_index, display_item)

    def remove_display_item(self, display_item: DisplayItem.DisplayItem) -> None:
        self.remove_item("display_items", display_item)

    def append_data_structure(self, data_structure: DataStructure.DataStructure) -> None:
        self.insert_data_structure(len(self.data_structures), data_structure)

    def insert_data_structure(self, before_index: int, data_structure: DataStructure.DataStructure) -> None:
        assert not self.get_item_by_uuid("data_structures", data_structure.uuid)
        self.insert_item("data_structures", before_index, data_structure)

    def remove_data_structure(self, data_structure: DataStructure.DataStructure) -> None:
        self.remove_item("data_structures", data_structure)

    def append_computation(self, computation: Symbolic.Computation) -> None:
        self.insert_computation(len(self.computations), computation)

    def insert_computation(self, before_index: int, computation: Symbolic.Computation) -> None:
        assert not self.get_item_by_uuid("computations", computation.uuid)
        self.insert_item("computations", before_index, computation)

    def remove_computation(self, computation: Symbolic.Computation) -> None:
        self.remove_item("computations", computation)

    def append_connection(self, connection: Connection.Connection) -> None:
        self.insert_connection(len(self.connections), connection)

    def insert_connection(self, before_index: int, connection: Connection.Connection) -> None:
        assert not self.get_item_by_uuid("connections", connection.uuid)
        self.insert_item("connections", before_index, connection)

    def remove_connection(self, connection: Connection.Connection) -> None:
        self.remove_item("connections", connection)

    @property
    def data_item_references(self) -> typing.Dict[str, str]:
        return dict(self._get_persistent_property_value("data_item_references").items())

    def set_data_item_reference(self, key: str, data_item: DataItem.DataItem) -> None:
        data_item_references = self.data_item_references
        data_item_references[key] = str(data_item.item_specifier.write())
        self._set_persistent_property_value("data_item_references", {k: v for k, v in data_item_references.items()})

    def clear_data_item_reference(self, key: str) -> None:
        data_item_references = self.data_item_references
        del data_item_references[key]
        self._set_persistent_property_value("data_item_references", {k: v for k, v in data_item_references.items()})

    def prune(self) -> None:
        self.__storage_system.prune()

    def __delete_removed_data_items(self) -> None:
        # delete the files of the data items whose until is close, and drop the items whose files no longer exist.
        removed_items = RemovedItems(self._get_persistent_property_value("removed_items"))
        data_item_uuids = {removed_data_item.uuid for removed_data_item in removed_items.data_items if removed_data_item.until == UNTIL_CLOSE}
        if data_item_uuids and (deleted_data_item_uuids := self.__storage_system.delete_removed_data_files(data_item_uuids)):
            removed_items.remove_data_items(deleted_data_item_uuids)
            try:
                self.__set_removed_items(removed_items)
            except OSError as e:
                # the files are deleted, and a later close drops their items.
                logging.getLogger("loader").warning(f"Unable to write the removed items of project {self.uuid} ({e}).")

    def __set_removed_items(self, removed_items: RemovedItems) -> None:
        # write the removed items through the storage system, since the close deletes removed data items after the
        # document model clears the project's persistent object context.
        value = removed_items.value
        self._get_persistent_property("removed_items").set_value(value)
        if value is not None:
            self.property_changed("removed_items", value)
        else:
            self.clear_property("removed_items")

    def __is_data_item_removed(self, data_item_uuid: uuid.UUID) -> bool:
        # whether the project lists the data item as removed, read from the value without a copy, since every insert
        # checks it.
        value = self._get_persistent_property_value("removed_items")
        items = value.get("items") if isinstance(value, dict) else None
        return isinstance(items, list) and any(isinstance(item, dict) and (removed_data_item := _get_removed_data_item(item)) is not None and removed_data_item.uuid == data_item_uuid for item in items)

    def migrate_to_latest(self) -> None:
        self.__storage_system.migrate_to_latest()
        self.__storage_system.load_properties()
        self.__storage_system.normalize_project_data_path()
        self.update_storage_system()  # reload the properties
        self.prepare_read_project()
        self.read_project()

    def unmount(self) -> None:
        while len(self.data_groups) > 0:
            self.unload_item("data_groups", len(self.data_groups) - 1)
        while len(self.connections) > 0:
            self.unload_item("connections", len(self.connections) - 1)
        while len(self.computations) > 0:
            self.unload_item("computations", len(self.computations) - 1)
        while len(self.data_structures) > 0:
            self.unload_item("data_structures", len(self.data_structures) - 1)
        while len(self.display_items) > 0:
            self.unload_item("display_items", len(self.display_items) - 1)
        while len(self.data_items) > 0:
            self.unload_item("data_items", len(self.data_items) - 1)


def data_item_factory(lookup_id: typing.Callable[[str], str]) -> DataItem.DataItem:
    data_item_uuid = uuid.UUID(lookup_id("uuid"))
    return DataItem.DataItem(item_uuid=data_item_uuid)


def display_item_factory(lookup_id: typing.Callable[[str], str]) -> DisplayItem.DisplayItem:
    display_item_uuid = uuid.UUID(lookup_id("uuid"))
    return DisplayItem.DisplayItem(item_uuid=display_item_uuid)


def computation_factory(lookup_id: typing.Callable[[str], str]) -> Symbolic.Computation:
    return Symbolic.Computation()


def data_structure_factory(lookup_id: typing.Callable[[str], str]) -> DataStructure.DataStructure:
    return DataStructure.DataStructure()

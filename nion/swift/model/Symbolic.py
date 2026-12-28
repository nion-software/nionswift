"""
    Provide symbolic math services.

    The goal is to provide a module (namespace) where users can be provided with variables representing
    data items (directly or indirectly via reference to workspace panels).

    DataNodes represent data items, operations, numpy arrays, and constants.
"""
from __future__ import annotations

# standard libraries
import ast
import asyncio
import collections.abc
import concurrent.futures
import contextlib
import copy
import dataclasses
import datetime
import difflib
import enum
import functools
import gettext
import sys
import threading
import time
import traceback
import typing
import uuid

# third party libraries
import numpy

# local libraries
from nion.data import annotated_array
from nion.data import Core
from nion.data import Calibration
from nion.data import DataAndMetadata
from nion.data import Image
from nion.swift.model import Activity
from nion.swift.model import DataItem
from nion.swift.model import DataStructure
from nion.swift.model import DisplayItem
from nion.swift.model import Feature
from nion.swift.model import Graphics
from nion.swift.model import Model
from nion.swift.model import Notification
from nion.swift.model import Persistence
from nion.swift.model import PlugInManager
from nion.swift.model import Schema
from nion.swift.model.computation_api import v1 as computation_api_v1
from nion.swift.model.computation_api.v1 import protocols as computation_api_v1_protocols
from nion.utils import Converter
from nion.utils import DateTime
from nion.utils import Event
from nion.utils import Geometry
from nion.utils import Observable
from nion.utils import Process
from nion.utils import ReferenceCounting

if typing.TYPE_CHECKING:
    from nion.swift import Facade
    from nion.swift.model import Project

computation_min_period = 0.0
computation_min_factor = 0.0


_APIComputation = typing.Any

_ = gettext.gettext


def update_diff_notify(o: Observable.Observable, name: str, before_items: typing.List[Persistence.PersistentObject], after_items: typing.List[Persistence.PersistentObject]) -> None:
    assert all(bi is not None for bi in after_items)
    after_items = copy.copy(after_items)
    s = difflib.SequenceMatcher(None, before_items, after_items)
    # opcodes will describe how to make first list equal to the second list
    adjust = 0
    for tag, i1, i2, j1, j2 in s.get_opcodes():
        if tag == "delete":
            for index in range(i1, i2):
                o.notify_remove_item(name, before_items.pop(i1 + adjust), i1 + adjust)
            adjust -= (i2 - i1)
        elif tag == "replace":
            for index in range(i1, i2):
                o.notify_remove_item(name, before_items.pop(i1 + adjust), i1 + adjust)
            for index in range(j1, j2):
                before_items.insert(i1 + adjust + (index - j1), after_items[index])
                o.notify_insert_item(name, after_items[index], i1 + adjust + (index - j1))
            adjust += (j2 - j1) - (i2 - i1)
        elif tag == "insert":
            for index in range(j1, j2):
                before_items.insert(i1 + adjust + (index - j1), after_items[index])
                o.notify_insert_item(name, after_items[index], i1 + adjust + (index - j1))
            adjust += (j2 - j1)
    assert before_items == after_items


class ComputationOutput(Persistence.PersistentObject):
    """Tracks an output of a computation."""

    def __init__(self, name: typing.Optional[str] = None, specifier: typing.Optional[Specifier] = None,
                 specifiers: typing.Optional[typing.Sequence[Specifier]] = None,
                 label: typing.Optional[str] = None) -> None:  # defaults are None for factory
        super().__init__()
        self.define_type("output")
        self.define_property("name", name, changed=self.__property_changed, hidden=True)
        self.define_property("label", label if label else name, hidden=True, changed=self.__property_changed)
        self.define_item("specifier", typing.cast(Persistence._PersistentObjectFactoryFn, specifier_factory), changed=self.__specifier_changed, hidden=True)
        self.define_relationship("specifiers", typing.cast(Persistence._PersistentObjectFactoryFn, specifier_factory), insert=self.__specifier_inserted, remove=self.__specifier_removed, hidden=True)
        self.__bound_item: typing.Optional[BoundItemBase] = None
        self.__bound_item_base_item_inserted_event_listener: typing.Optional[Event.EventListener] = None
        self.__bound_item_base_item_removed_event_listener: typing.Optional[Event.EventListener] = None
        if specifier:
            self.specifier = specifier
        if specifiers is not None:  # form a list even if it is empty
            self.specifiers = specifiers

    def close(self) -> None:
        self.unbind()
        # continue closing
        super().close()

    def persistent_object_context_changed(self) -> None:
        if self.container:
            self.bind()

    @property
    def bound_item(self) -> typing.Optional[BoundItemBase]:
        return self.__bound_item

    @bound_item.setter
    def bound_item(self, bound_item: typing.Optional[BoundItemBase]) -> None:
        if self.__bound_item_base_item_inserted_event_listener:
            self.__bound_item_base_item_inserted_event_listener.close()
            self.__bound_item_base_item_inserted_event_listener = None
        if self.__bound_item_base_item_removed_event_listener:
            self.__bound_item_base_item_removed_event_listener.close()
            self.__bound_item_base_item_removed_event_listener = None
        if self.__bound_item:
            self.__bound_item.close()
        self.__bound_item = bound_item
        if self.__bound_item:
            self.__bound_item_base_item_inserted_event_listener = self.__bound_item.item_inserted_event.listen(self.item_inserted_event.fire)
            self.__bound_item_base_item_removed_event_listener = self.__bound_item.item_removed_event.listen(self.item_removed_event.fire)
            for index, base_item in enumerate(self.__bound_item.base_items):
                self.notify_insert_item("base_items", base_item, index)
        self.notify_property_changed("bound_item")

    @property
    def specifier(self) -> typing.Optional[Specifier]:
        return typing.cast(typing.Optional[Specifier], self.get_item("specifier"))

    @specifier.setter
    def specifier(self, value: typing.Optional[Specifier]) -> None:
        self.set_item("specifier", value)

    @property
    def specifiers(self) -> typing.Sequence[typing.Optional[Specifier]]:
        return typing.cast(typing.Sequence[typing.Optional[Specifier]], self._get_relationship_values("specifiers"))

    @specifiers.setter
    def specifiers(self, value: typing.Sequence[typing.Optional[Specifier]]) -> None:
        needs_binding = True
        while len(self.specifiers):
            self.remove_item("specifiers", typing.cast(Persistence.PersistentObject, self.specifiers[-1]))
            needs_binding = False
        for specifier in value:
            self.append_item("specifiers", typing.cast(Persistence.PersistentObject, specifier))
            needs_binding = False
        if needs_binding and self.container:
            self.bind()

    def __property_changed(self, name: str, value: typing.Any) -> None:
        self.notify_property_changed(name)

    def __specifier_changed(self, name: str, old_value: typing.Any, new_value: typing.Any) -> None:
        # rebind first, so that property changed listeners get the right value
        if self.container:
            self.bind()
        # notify
        self.notify_property_changed(name)

    def __specifier_inserted(self, name: str, before_index: int, variable: ComputationVariable) -> None:
        # rebind first, so that property changed listeners get the right value
        if self.container:
            self.bind()
        # notify
        self.notify_property_changed(name)

    def __specifier_removed(self, name: str, index: int, variable: ComputationVariable) -> None:
        # rebind first, so that property changed listeners get the right value
        if self.container:
            self.bind()
        # notify
        self.notify_property_changed(name)

    def bind(self) -> None:
        if self.specifier:
            self.bound_item = self.specifier.get_bound_item(self)
        else:
            self.bound_item = BoundList([object_specifier.get_bound_item(self) if object_specifier else None for object_specifier in self.specifiers])

    def unbind(self) -> None:
        self.bound_item = None

    @property
    def output_items(self) -> typing.List[Persistence.PersistentObject]:
        bound_item = self.bound_item
        if isinstance(bound_item, BoundList):
            return [item.value for item in bound_item.get_items() if item and item.value is not None]
        elif bound_item and bound_item.value is not None:
            return [bound_item.value]
        return list()

    @property
    def is_resolved(self) -> bool:
        if not self.specifier and not self.specifiers:
            return True  # nothing specified, so it is valid
        bound_item = self.bound_item
        if isinstance(bound_item, BoundList):
            return all(bound_item.get_items())
        return bound_item is not None and bound_item.value is not None

    @property
    def name(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("name"))

    @name.setter
    def name(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("name", value)

    @property
    def label(self) -> str:
        """Return the label for this output.

        This will be used in the UI to refer to this output.

        The label is determined in the following preferred order:
            - using the processor description if it exists and includes this output
            - using the computation handler if it exists and includes this output
            - using the label property if it exists
            - using the name property if it exists
        """
        container = self.container
        computation = container if isinstance(container, Computation) else None
        name = self.name
        if computation:
            computation_processor = computation.computation_processor
            if computation_processor and name:
                if label := computation_processor.get_output_label(name):
                    return label
            processing_id = computation.processing_id
            compute_class = _computation_types.get(processing_id) if processing_id else None
            if compute_class:
                label = typing.cast(typing.Optional[str], getattr(compute_class, "outputs", dict()).get(name, dict()).get("label", str()))
                if label:
                    return label
        # not a registered computation, fall back to label or name.
        return typing.cast(str, self._get_persistent_property_value("label") or name or str())

    @label.setter
    def label(self, value: str) -> None:
        self._set_persistent_property_value("label", value)


class Specifier(Schema.Entity):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None,
                 context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None,
                 reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(entity_type or Model.Specifier, context)
        self.persistent_storage = None
        if version is not None:
            self._set_field_value("version", version)
        if reference is not None:
            self._set_field_value("reference", reference)

    def __eq__(self, other: typing.Any) -> bool:
        if isinstance(other, self.__class__):
            return self.write() == other.write()
        return False

    def __hash__(self) -> typing.Any:
        return hash(self.uuid)

    @property
    def variable_type(self) -> ComputationVariableType:
        return _map_identifier_to_variable_type[self.entity_type.entity_id]

    @property
    def version(self) -> int:
        return typing.cast(int, self._get_field_value("version"))

    @property
    def reference(self) -> typing.Optional[Persistence.PersistentObject]:
        return typing.cast(Persistence.PersistentObject, self._get_field_value("reference"))

    @reference.setter
    def reference(self, value: typing.Optional[Persistence.PersistentObject]) -> None:
        self._set_field_value("reference", value)

    @property
    def reference_uuid(self) -> typing.Optional[uuid.UUID]:
        reference = self.reference
        return reference.uuid if reference else typing.cast(Schema.ReferenceField, self.get_field("reference")).reference_uuid

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        raise NotImplementedError()

    # standard overrides from entity to fit within persistent object architecture

    def _field_value_changed(self, name: str, value: typing.Any) -> None:
        # this is called when a property changes. to be compatible with the older
        # persistent object structure, check if persistent storage exists and pass
        # the message along to persistent storage.
        persistent_storage = typing.cast(Persistence.PersistentStorageInterface, getattr(self, "persistent_storage", None))
        if persistent_storage:
            if value is not None:
                persistent_storage.set_property(typing.cast(Persistence.PersistentObject, self), name, value)
            else:
                persistent_storage.clear_property(typing.cast(Persistence.PersistentObject, self), name)


class EmptySpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.EmptySpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return None


class DataSourceSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.DataSourceSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundDataSource(container, self, secondary_specifier)


class DataItemSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.DataItemSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundDataItem(container, self)


class GraphicSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.GraphicSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundGraphic(container, self, property_name)


class StructureSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.StructureSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundDataStructure(container, self, property_name)


class DataSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.DataSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundData(container, self)


class DisplayDataSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.DisplayDataSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundDisplayData(container, self, secondary_specifier)


class CroppedDataSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.CroppedDataSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundCroppedData(container, self, secondary_specifier)


class CroppedDisplayDataSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.CroppedDisplayDataSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundCroppedDisplayData(container, self, secondary_specifier)


class FilterDataSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.FilterDataSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundFilterData(container, self, secondary_specifier)


class FilteredDataSpecifier(Specifier):
    def __init__(self, entity_type: typing.Optional[Schema.EntityType] = None, context: typing.Optional[Schema.EntityContext] = None, *, version: typing.Optional[int] = None, reference: typing.Optional[Persistence.PersistentObject] = None) -> None:
        super().__init__(Model.FilteredDataSpecifier, context, version=version, reference=reference)

    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        return BoundFilteredData(container, self, secondary_specifier)


def specifier_factory(lookup_id: typing.Callable[[str], str | None]) -> typing.Optional[Specifier]:
    build_map: typing.Dict[str, typing.Callable[[], Specifier]] = {
        Model.DataSourceSpecifier.entity_id: DataSourceSpecifier,
        Model.DataItemSpecifier.entity_id: DataItemSpecifier,
        Model.GraphicSpecifier.entity_id: GraphicSpecifier,
        Model.StructureSpecifier.entity_id: StructureSpecifier,
        Model.DataSpecifier.entity_id: DataSpecifier,
        Model.DisplayDataSpecifier.entity_id: DisplayDataSpecifier,
        Model.CroppedDataSpecifier.entity_id: CroppedDataSpecifier,
        Model.CroppedDisplayDataSpecifier.entity_id: CroppedDisplayDataSpecifier,
        Model.FilterDataSpecifier.entity_id: FilterDataSpecifier,
        Model.FilteredDataSpecifier.entity_id: FilteredDataSpecifier,
    }
    type = lookup_id("type")
    return build_map[type]() if type in build_map else None


def read_specifier(d: typing.Optional[Persistence.PersistentDictType]) -> typing.Optional[Specifier]:
    if d is not None:
        dd = d  # work around mypy issue by assigning new variable with known non-none value.
        specifier = specifier_factory(lambda n: dd.get(n, None))
        if specifier:
            specifier.read(d)
        return specifier
    return None


def get_object_specifier(object: typing.Optional[Persistence.PersistentObject], object_type: typing.Optional[str] = None,
                         project: typing.Optional[Project.Project] = None) -> typing.Optional[Specifier]:
    # project is passed for testing only
    if isinstance(object, DataItem.DataItem) and not object_type:
        return DataItemSpecifier(version=1, reference=object)
    if isinstance(object, (DisplayItem.DisplayDataChannel, DataItem.DataItem)):
        if object_type == "xdata":
            return DataSpecifier(version=1, reference=object)
        elif object_type == "display_xdata":
            return DisplayDataSpecifier(version=1, reference=object)
        if object_type == "cropped_xdata":
            return CroppedDataSpecifier(version=1, reference=object)
        elif object_type == "cropped_display_xdata":
            return CroppedDisplayDataSpecifier(version=1, reference=object)
        if object_type == "filter_xdata":
            return FilterDataSpecifier(version=1, reference=object)
        elif object_type == "filtered_xdata":
            return FilteredDataSpecifier(version=1, reference=object)
    if isinstance(object, DisplayItem.DisplayDataChannel):
        return DataSourceSpecifier(version=1, reference=object)
    elif isinstance(object, Graphics.Graphic):
        return GraphicSpecifier(version=1, reference=object)
    elif isinstance(object, DataStructure.DataStructure):
        return StructureSpecifier(version=1, reference=object)
    return None


class ComputationVariableType(enum.Enum):
    BOOLEAN = "boolean"
    INTEGRAL = "integral"
    REAL = "real"
    COMPLEX = "complex"
    STRING = "string"
    DATA_SOURCE = "data_source"
    DATA_ITEM = "data_item"
    GRAPHIC = "graphic-specifier"
    STRUCTURE = "structure"
    DATA = "xdata"
    DISPLAY_DATA = "display_xdata"
    CROPPED_DATA = "cropped_xdata"
    CROPPED_DISPLAY_DATA = "cropped_display_xdata"
    FILTER_DATA = "filter_xdata"
    FILTERED_DATA = "filtered_xdata"


_map_variable_type_to_identifier = {
    ComputationVariableType.BOOLEAN: "boolean",
    ComputationVariableType.INTEGRAL: "integral",
    ComputationVariableType.REAL: "real",
    ComputationVariableType.COMPLEX: "complex",
    ComputationVariableType.STRING: "string",
    ComputationVariableType.DATA_SOURCE: "data_source",
    ComputationVariableType.DATA_ITEM: "data_item",
    ComputationVariableType.GRAPHIC: "graphic-specifier",
    ComputationVariableType.STRUCTURE: "structure",
    ComputationVariableType.DATA: "xdata",
    ComputationVariableType.DISPLAY_DATA: "display_xdata",
    ComputationVariableType.CROPPED_DATA: "cropped_xdata",
    ComputationVariableType.CROPPED_DISPLAY_DATA: "cropped_display_xdata",
    ComputationVariableType.FILTER_DATA: "filter_xdata",
    ComputationVariableType.FILTERED_DATA: "filtered_xdata",
}


_map_identifier_to_variable_type = {
    "boolean": ComputationVariableType.BOOLEAN,
    "integral": ComputationVariableType.INTEGRAL,
    "real": ComputationVariableType.REAL,
    "complex": ComputationVariableType.COMPLEX,
    "string": ComputationVariableType.STRING,
    "data_source": ComputationVariableType.DATA_SOURCE,
    "data_item": ComputationVariableType.DATA_ITEM,
    "graphic-specifier": ComputationVariableType.GRAPHIC,
    "structure": ComputationVariableType.STRUCTURE,
    "xdata": ComputationVariableType.DATA,
    "display_xdata": ComputationVariableType.DISPLAY_DATA,
    "cropped_xdata": ComputationVariableType.CROPPED_DATA,
    "cropped_display_xdata": ComputationVariableType.CROPPED_DISPLAY_DATA,
    "filter_xdata": ComputationVariableType.FILTER_DATA,
    "filtered_xdata": ComputationVariableType.FILTERED_DATA,
}

_data_source_types = (
    ComputationVariableType.DATA_SOURCE,
    ComputationVariableType.DATA_ITEM,
    ComputationVariableType.DATA,
    ComputationVariableType.DISPLAY_DATA,
    ComputationVariableType.CROPPED_DATA,
    ComputationVariableType.CROPPED_DISPLAY_DATA,
    ComputationVariableType.FILTER_DATA,
    ComputationVariableType.FILTERED_DATA
)


class ComputationInputOperation:
    """Describe an input operation that selects/reduces data (for example 'axes:datum', 'display', or default) for iteration compatibility."""
    def __init__(self, operation_id: str | None = None) -> None:
        self.operation_id = operation_id

    def __eq__(self, other: typing.Any) -> bool:
        if isinstance(other, ComputationInputOperation):
            return self.operation_id == other.operation_id
        return False

    @staticmethod
    def from_operation_id(operation_id: str | None) -> ComputationInputOperation:
        if (operation_id and operation_id.startswith("axes:")) or (operation_id in ("display",)):
            return ComputationInputOperation(operation_id=operation_id)
        return ComputationInputOperation()

    @staticmethod
    def create_axis_set_operation(axis_set_id: str) -> ComputationInputOperation:
        """Create an input operation that selects a specific axis set (sequence, collection, or datum)."""
        return ComputationInputOperation(operation_id=f"axes:{axis_set_id}")

    @staticmethod
    def create_display_operation() -> ComputationInputOperation:
        """Create an input operation that uses display-derived data semantics for this input."""
        return ComputationInputOperation(operation_id="display")

    def __repr__(self) -> str:
        return f"ComputationInputOperation(operation_id={self.operation_id})"

    @property
    def axis_set_id(self) -> str | None:
        """Return the axis-set id for 'axes:<id>' operations, otherwise None."""
        if self.operation_id and self.operation_id.startswith("axes:"):
            return self.operation_id[len("axes:"):]
        return None

    @property
    def is_display_operation(self) -> bool:
        return self.operation_id == "display"


def get_axis_set_data_metadata_list(data_metadata: DataAndMetadata.DataMetadata) -> typing.Mapping[str, DataAndMetadata.DataMetadata]:
    """Return axis-set metadata in iteration order: sequence, collection, then datum when present."""
    datum_data_metadata = DataAndMetadata.DataMetadata(
        data_shape=data_metadata.datum_dimension_shape,
        data_dtype=data_metadata.data_dtype,
        intensity_calibration=data_metadata.intensity_calibration,
        dimensional_calibrations=data_metadata.datum_dimensional_calibrations,
        metadata=data_metadata.metadata,
        timestamp=data_metadata.timestamp,
        data_descriptor=DataAndMetadata.DataDescriptor(False, 0, data_metadata.datum_dimension_count),
        timezone=data_metadata.timezone,
        timezone_offset=data_metadata.timezone_offset
    )
    collection_data_metadata = DataAndMetadata.DataMetadata(
        data_shape=data_metadata.collection_dimension_shape,
        data_dtype=data_metadata.data_dtype,
        intensity_calibration=data_metadata.intensity_calibration,
        dimensional_calibrations=data_metadata.collection_dimensional_calibrations,
        metadata=data_metadata.metadata,
        timestamp=data_metadata.timestamp,
        data_descriptor=DataAndMetadata.DataDescriptor(False, 0, data_metadata.collection_dimension_count),
        timezone=data_metadata.timezone,
        timezone_offset=data_metadata.timezone_offset
    ) if data_metadata.collection_dimension_count else None
    sequence_data_metadata = DataAndMetadata.DataMetadata(
        data_shape=data_metadata.sequence_dimension_shape,
        data_dtype=data_metadata.data_dtype,
        intensity_calibration=data_metadata.intensity_calibration,
        dimensional_calibrations=data_metadata.sequence_dimensional_calibrations,
        metadata=data_metadata.metadata,
        timestamp=data_metadata.timestamp,
        data_descriptor=DataAndMetadata.DataDescriptor(False, 0, 1),
        timezone=data_metadata.timezone,
        timezone_offset=data_metadata.timezone_offset
    ) if data_metadata.is_sequence else None
    m = dict[str, DataAndMetadata.DataMetadata]()
    if sequence_data_metadata:
        m["sequence"] = sequence_data_metadata
    if collection_data_metadata:
        m["collection"] = collection_data_metadata
    m["datum"] = datum_data_metadata
    return m


def is_iterable(data_input: ComputationProcessorDataInput, data_metadata: DataAndMetadata.DataMetadata) -> bool:
    """Determine if the data described by the data metadata is iterable according to the requirements of the computation processor data input."""

    axis_set_data_metadata_list = get_axis_set_data_metadata_list(data_metadata)

    # if there are fewer than 2 axis sets, then it can't be iterable according to the requirements of the computation
    # processor data input, which requires at least a collection or sequence axis set in addition to the datum axis set.
    if len(axis_set_data_metadata_list) < 2:
        return False

    # check if any of the requirements of the computation processor data input are satisfied by the data metadata for
    # any of the axis sets. if so, then it is iterable according to the requirements of the computation processor data input.
    for requirement in data_input.requirements:
        if any(requirement.is_data_metadata_valid(data_metadata) for data_metadata in axis_set_data_metadata_list.values()):
            return True

    # none of the requirements of the computation processor data input are satisfied by the data metadata for any of
    # the axis sets, so it can't be iterable according to the requirements of the computation processor data input.
    return False


class VariableSpecifierLike(typing.Protocol):
    def get_bound_item(self, container: Persistence.PersistentObject, secondary_specifier: typing.Optional[Specifier] = None, property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
        ...


class ComputationVariable(Persistence.PersistentObject):
    """Tracks a variable (value or object) used in a computation.

    A variable has a value type. This is used to track what kind of input the variable is tracking. This class uses
    the value type to translate its input to a value type that the computation processor can understand. For example,
    a computation variable may have a 'graphic' input, but the computation processor may only understand a 'rectangle
    region' input, so the variable can translate.

    A variable has user visible name and a label used in the script, but these are deprecated in favor of using the
    computation processor description to provide this information.

    Scalar value types have a value, a default, and optional min and max values. The control type is used to
    specify the preferred UI control (e.g. checkbox vs. input field).

    Specifier value types have a specifier/secondary_specifier/property_name which can be resolved to a part of a
    specific object. The specifier indicates the object and the part of the object to be used (e.g., a data item and the
    masked data of that data item). The secondary specifier is used to augment the first object (e.g. a crop graphic on
    an image). The property name is also used to augment the specifier (e.g., a field of a data structure or graphic).

    The object provides four events: changed, fired when anything changes; variable_type_changed, fired when the
    variable type changes; needs_rebind, fired when a specifier changes and the variable needs rebinding to the context;
    and needs_rebuild, fired when the UI needs rebuilding. variable_type_changed and needs_rebuild are specific to the
    inspector and shouldn't be used elsewhere.

    Clients can ask for the bound_variable which supplies an object that provides a read-only value property and a
    changed_event. This object can be used to watch for changes to the value type portion of this object.

    Clients can also get/set the bound_item, which must be an object that provides a read-only value property and a
    changed_event.  This object can be used to watch for changes to the object portion of this object.
    """

    def __init__(self,
                 name: str | None = None, *,
                 label: str | None = None,
                 property_name: str | None = None,
                 value_type: ComputationVariableType | None = None,
                 value: typing.Any = None,
                 value_default: typing.Any = None,
                 value_min: typing.Any = None,
                 value_max: typing.Any = None,
                 control_type: str | None = None,
                 specifier: Specifier | None = None,
                 secondary_specifier: Specifier | None = None,
                 input_operation: ComputationInputOperation | None = None,
                 items: typing.Sequence[ComputationItem] | None = None) -> None:
        super().__init__()
        self.define_type("variable")
        # setup
        # contemplating changes here? remember that this is mainly a place to store a value and track changes
        # to the value. this is not a place to specify how the value is presented, even though there are some
        # existing fields (control_type) for that which are leftovers from the original implementation.
        self.define_property("name", name, changed=self.__property_changed, hidden=True)
        self.define_property("label", label if label else name, changed=self.__property_changed, hidden=True)
        self.define_property("value_type", _map_variable_type_to_identifier.get(value_type, None) if value_type else None, changed=self.__property_changed, hidden=True)
        self.define_property("value", value, changed=self.__property_changed, reader=self.__value_reader, writer=self.__value_writer, hidden=True)
        self.define_property("value_default", value_default, changed=self.__property_changed, reader=self.__value_reader, writer=self.__value_writer, hidden=True)
        self.define_property("value_min", value_min, changed=self.__property_changed, reader=self.__value_reader, writer=self.__value_writer, hidden=True)
        self.define_property("value_max", value_max, changed=self.__property_changed, reader=self.__value_reader, writer=self.__value_writer, hidden=True)
        self.define_property("property_name", property_name, changed=self.__property_changed, hidden=True)
        self.define_property("control_type", control_type, changed=self.__property_changed, hidden=True)
        self.define_property("input_operation", input_operation.operation_id if input_operation else None, changed=self.__property_changed, hidden=True)
        self.define_item("specifier", typing.cast(Persistence._PersistentObjectFactoryFn, specifier_factory), changed=self.__specifier_changed, hidden=True)
        self.define_item("secondary_specifier", typing.cast(Persistence._PersistentObjectFactoryFn, specifier_factory), changed=self.__specifier_changed, hidden=True)
        self.define_relationship("object_specifiers", typing.cast(Persistence._PersistentObjectFactoryFn, specifier_factory), insert=self.__specifier_inserted, remove=self.__specifier_removed, hidden=True)
        self.data_event = Event.Event()
        self.variable_type_changed_event = Event.Event()
        self.needs_rebuild_event = Event.Event()  # an event to be fired when the UI needs a rebuild
        self.__bound_item: typing.Optional[BoundItemBase] = None
        self.__bound_item_changed_event_listener: typing.Optional[Event.EventListener] = None
        self.__bound_item_base_item_inserted_event_listener: typing.Optional[Event.EventListener] = None
        self.__bound_item_base_item_removed_event_listener: typing.Optional[Event.EventListener] = None
        if specifier:
            self.specifier = specifier
        if secondary_specifier:
            self.secondary_specifier = secondary_specifier
        if items is not None:  # form a list even if it is empty
            self.object_specifiers = [get_object_specifier(item.item, item.type) if item and item.item else EmptySpecifier() for item in items] if items is not None else None
        self.__computation_processing_id: str | None = None
        self.__computation_processor: ComputationProcessor | None = None

    def close(self) -> None:
        self.unbind()
        # continue closing
        super().close()

    def __repr__(self) -> str:
        return "{} ({} {} {} {} {})".format(super().__repr__(), self.name, self.label, self.value, self.specifier, self.secondary_specifier)

    def read_from_dict(self, properties: Persistence.PersistentDictType) -> None:
        # used for persistence
        # ensure that value_type is read first
        value_type_property = self._get_persistent_property("value_type")
        value_type_property.read_from_dict(properties)
        super().read_from_dict(properties)

    def write_to_dict(self) -> Persistence.PersistentDictType:
        # used for persistence. left here since read_from_dict is defined.
        return super().write_to_dict()

    def persistent_object_context_changed(self) -> None:
        if self.container:
            self.bind()

    def set_computation_processor(self, computation_processor: ComputationProcessor | None, computation_processing_id: str | None = None) -> None:
        self.__computation_processor = computation_processor
        self.__computation_processing_id = computation_processing_id

    @property
    def is_iterable(self) -> bool:
        bound_item = self.bound_item
        if bound_item and self.__computation_processor:
            data_input = self.__computation_processor.get_source(self.name)
            if isinstance(bound_item, BoundDataSource):
                data_source = bound_item.value
                data_metadata = data_source.data_metadata if data_source else None
                if data_input and data_metadata:
                    return is_iterable(data_input, data_metadata)
        return False

    @property
    def name(self) -> str:
        return typing.cast(str, self._get_persistent_property_value("name"))

    @name.setter
    def name(self, value: str) -> None:
        self._set_persistent_property_value("name", value)

    @property
    def label(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("label"))

    @label.setter
    def label(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("label", value)

    @property
    def value_type(self) -> typing.Optional[ComputationVariableType]:
        return _map_identifier_to_variable_type.get(self._get_persistent_property_value("value_type"), None)

    @value_type.setter
    def value_type(self, value: typing.Optional[ComputationVariableType]) -> None:
        self._set_persistent_property_value("value_type", _map_variable_type_to_identifier.get(value, None) if value else None)

    @property
    def control_type(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("control_type"))

    @control_type.setter
    def control_type(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("control_type", value)

    @property
    def input_operation(self) -> ComputationInputOperation:
        return ComputationInputOperation.from_operation_id(typing.cast(str | None, self._get_persistent_property_value("input_operation")))

    @input_operation.setter
    def input_operation(self, value: ComputationInputOperation | None) -> None:
        self._set_persistent_property_value("input_operation", value.operation_id if value else None)

    @property
    def property_name(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("property_name"))

    @property_name.setter
    def property_name(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("property_name", value)

    @property
    def value(self) -> typing.Any:
        return typing.cast(typing.Any, self._get_persistent_property_value("value"))

    @value.setter
    def value(self, value: typing.Any) -> None:
        self._set_persistent_property_value("value", value)

    @property
    def value_default(self) -> typing.Any:
        return typing.cast(typing.Any, self._get_persistent_property_value("value_default"))

    @value_default.setter
    def value_default(self, value: typing.Any) -> None:
        self._set_persistent_property_value("value_default", value)

    @property
    def value_min(self) -> typing.Any:
        return typing.cast(typing.Any, self._get_persistent_property_value("value_min"))

    @value_min.setter
    def value_min(self, value: typing.Any) -> None:
        self._set_persistent_property_value("value_min", value)

    @property
    def value_max(self) -> typing.Any:
        return typing.cast(typing.Any, self._get_persistent_property_value("value_max"))

    @value_max.setter
    def value_max(self, value: typing.Any) -> None:
        self._set_persistent_property_value("value_max", value)

    @property
    def specifier(self) -> typing.Optional[Specifier]:
        return typing.cast(typing.Optional[Specifier], self.get_item("specifier"))

    @specifier.setter
    def specifier(self, value: typing.Optional[Specifier]) -> None:
        self.set_item("specifier", value)

    @property
    def secondary_specifier(self) -> typing.Optional[Specifier]:
        return typing.cast(typing.Optional[Specifier], self.get_item("secondary_specifier"))

    @secondary_specifier.setter
    def secondary_specifier(self, value: typing.Optional[Specifier]) -> None:
        self.set_item("secondary_specifier", value)

    @property
    def object_specifiers(self) -> typing.Sequence[typing.Optional[Specifier]]:
        return typing.cast(typing.Sequence[typing.Optional[Specifier]], self._get_relationship_values("object_specifiers"))

    @object_specifiers.setter
    def object_specifiers(self, value: typing.Sequence[typing.Optional[Specifier]]) -> None:
        needs_binding = True
        while len(self.object_specifiers):
            self.remove_item("object_specifiers", typing.cast(Persistence.PersistentObject, self.object_specifiers[-1]))
            needs_binding = False
        for specifier in value:
            self.append_item("object_specifiers", typing.cast(Persistence.PersistentObject, specifier))
            needs_binding = False
        if needs_binding and self.container:
            self.bind()

    def bind(self) -> None:
        if self.value_type is not None or self.specifier:
            variable_specifier = self._variable_specifier
            if variable_specifier:
                self.bound_item = variable_specifier.get_bound_item(self, self.secondary_specifier, self.property_name)
            else:
                self.bound_item = None
        else:
            self.bound_item = BoundList(
                [object_specifier.get_bound_item(self) if object_specifier else None for object_specifier in
                 self.object_specifiers])

    def unbind(self) -> None:
        self.bound_item = None

    @property
    def _bound_items(self) -> typing.Sequence[typing.Optional[BoundItemBase]]:
        bound_item = self.bound_item
        assert isinstance(bound_item, BoundList)
        return bound_item.get_items()

    def _insert_specifier_in_list(self, index: int, specifier: Specifier) -> None:
        self.insert_item("object_specifiers", index, typing.cast(Persistence.PersistentObject, specifier))

    def _remove_item_from_list(self, index: int) -> None:
        self.remove_item("object_specifiers", typing.cast(Persistence.PersistentObject, self.object_specifiers[index]))

    def save_properties(self) -> tuple[typing.Any, Specifier | None, Specifier | None, ComputationInputOperation]:
        # used for undo
        return self.value, copy.deepcopy(self.specifier), copy.deepcopy(self.secondary_specifier), self.input_operation

    def restore_properties(self, properties: tuple[typing.Any, Specifier | None, Specifier | None, ComputationInputOperation]) -> None:
        # used for undo
        self.value = properties[0]
        self.specifier = properties[1]
        self.secondary_specifier = properties[2]
        self.input_operation = properties[3]

    def __value_reader(self, persistent_property: Persistence.PersistentProperty, properties: Persistence.PersistentDictType) -> typing.Any:
        value_type = self.value_type
        raw_value = properties.get(persistent_property.key)
        if raw_value is not None:
            if value_type == ComputationVariableType.BOOLEAN:
                return bool(raw_value)
            elif value_type == ComputationVariableType.INTEGRAL:
                return int(raw_value)
            elif value_type == ComputationVariableType.REAL:
                return float(raw_value)
            elif value_type == ComputationVariableType.COMPLEX:
                return complex(*raw_value)
            elif value_type == ComputationVariableType.STRING:
                return str(raw_value)
        return None

    def __value_writer(self, persistent_property: Persistence.PersistentProperty, properties: Persistence.PersistentDictType, value: typing.Any) -> None:
        value_type = self.value_type
        if value is not None:
            if value_type == ComputationVariableType.BOOLEAN:
                properties[persistent_property.key] = bool(value)
            if value_type == ComputationVariableType.INTEGRAL:
                properties[persistent_property.key] = int(value)
            if value_type == ComputationVariableType.REAL:
                properties[persistent_property.key] = float(value)
            if value_type == ComputationVariableType.COMPLEX:
                properties[persistent_property.key] = complex(value).real, complex(value).imag
            if value_type == ComputationVariableType.STRING:
                properties[persistent_property.key] = str(value)

    @property
    def _variable_specifier(self) -> typing.Optional[VariableSpecifierLike]:
        """Return the variable specifier for this variable.

        The specifier can be used to look up the value of this variable in a computation context.
        """
        if self.value_type is not None:
            class VariableSpecifier(VariableSpecifierLike):
                def __init__(self, computation_variable: ComputationVariable) -> None:
                    self.__computation_variable = computation_variable

                def get_bound_item(self, container: Persistence.PersistentObject,
                                   secondary_specifier: typing.Optional[Specifier] = None,
                                   property_name: typing.Optional[str] = None) -> typing.Optional[BoundItemBase]:
                    return self.__computation_variable.bound_variable

            return VariableSpecifier(self)
        else:
            return self.specifier

    @property
    def specified_object(self) -> typing.Optional[Persistence.PersistentObject]:
        bound_item = self.__bound_item
        return bound_item.value if bound_item else None

    @specified_object.setter
    def specified_object(self, value: typing.Optional[Persistence.PersistentObject]) -> None:
        if value:
            self.specifier = get_object_specifier(value)
        else:
            self.specifier = None

    @property
    def secondary_specified_object(self) -> typing.Optional[Persistence.PersistentObject]:
        return typing.cast(typing.Optional[Persistence.PersistentObject], getattr(self.__bound_item, "_graphic", None))

    @secondary_specified_object.setter
    def secondary_specified_object(self, value: typing.Optional[Persistence.PersistentObject]) -> None:
        if value:
            self.secondary_specifier = get_object_specifier(value)
        else:
            self.secondary_specifier = None

    @property
    def bound_variable(self) -> BoundItemBase:
        """Return an object with a value property and a changed_event.

        The value property returns the value of the variable. The changed_event is fired
        whenever the value changes.
        """

        class BoundVariable(BoundItemBase):
            def __init__(self, variable: ComputationVariable) -> None:
                super().__init__(None)
                self.valid = True
                self.__variable = variable

                def property_changed(key: str) -> None:
                    if key == "value":
                        self.data_event.fire(BoundDataEventType.VARIABLE)

                self.__variable_property_changed_listener = variable.property_changed_event.listen(property_changed)

            @property
            def value(self) -> typing.Any:
                return self.__variable.value

            def close(self) -> None:
                self.__variable_property_changed_listener.close()
                self.__variable_property_changed_listener = typing.cast(typing.Any, None)
                super().close()

        return BoundVariable(self)

    @property
    def bound_item(self) -> typing.Optional[BoundItemBase]:
        return self.__bound_item

    @bound_item.setter
    def bound_item(self, bound_item: typing.Optional[BoundItemBase]) -> None:
        if self.__bound_item_changed_event_listener:
            self.__bound_item_changed_event_listener.close()
            self.__bound_item_changed_event_listener = None
        if self.__bound_item_base_item_inserted_event_listener:
            self.__bound_item_base_item_inserted_event_listener.close()
            self.__bound_item_base_item_inserted_event_listener = None
        if self.__bound_item_base_item_removed_event_listener:
            self.__bound_item_base_item_removed_event_listener.close()
            self.__bound_item_base_item_removed_event_listener = None
        if self.__bound_item:
            self.__bound_item.close()
        self.__bound_item = bound_item
        if self.__bound_item:
            def handle_data_event(event: BoundDataEventType) -> None:
                self.data_event.fire(event)

            self.__bound_item_changed_event_listener = self.__bound_item.data_event.listen(handle_data_event)
            self.__bound_item_base_item_inserted_event_listener = self.__bound_item.item_inserted_event.listen(self.item_inserted_event.fire)
            self.__bound_item_base_item_removed_event_listener = self.__bound_item.item_removed_event.listen(self.item_removed_event.fire)
            for index, base_item in enumerate(self.__bound_item.base_items):
                self.notify_insert_item("base_items", base_item, index)
        self.notify_property_changed("bound_item")
        self.notify_property_changed("is_iterable")

    @property
    def is_resolved(self) -> bool:
        if not self.specifier:
            return True  # nothing specified, so it is valid
        bound_item = self.bound_item
        if isinstance(bound_item, BoundList):
            return all(bound_item.get_items())
        return bound_item is not None and bound_item.value is not None

    @property
    def is_list(self) -> bool:
        return isinstance(self.bound_item, BoundList)

    @property
    def input_items(self) -> typing.List[Persistence.PersistentObject]:
        return self.bound_item.base_items if self.bound_item else list()

    @property
    def direct_input_items(self) -> typing.List[Persistence.PersistentObject]:
        return self.bound_item.base_items if self.bound_item and not getattr(self.bound_item, "is_list", False) else list()

    def __property_changed(self, name: str, value: typing.Any) -> None:
        # send the primary property changed event
        self.notify_property_changed(name)
        # now send out dependent property changed events
        if name in ["name", "label"]:
            self.notify_property_changed("display_label")
        # send out the changed event
        self.data_event.fire(BoundDataEventType.UNSPECIFIED)
        # finally send out the rebuild event for the inspectors
        if name in ["value_type", "value_min", "value_max", "control_type"]:
            self.needs_rebuild_event.fire()

    def __specifier_changed(self, name: str, old_value: typing.Any, new_value: typing.Any) -> None:
        # rebind first, so that property changed listeners get the right value
        # TODO: is this needed if the specifier is used directly in the bound item? (it is not now, but might be in the future)
        if name in ("specifier", "secondary_specifier"):
            if self.container:
                if self.specifier:
                    self.bound_item = self.specifier.get_bound_item(self.container, self.secondary_specifier, self.property_name)
                else:
                    self.bound_item = None
        # notify
        if name in ("specifier"):
            self.notify_property_changed("specified_object")
        if name in ("secondary_specifier"):
            self.notify_property_changed("secondary_specified_object")
        # send out the changed event
        self.data_event.fire(BoundDataEventType.UNSPECIFIED)

    def __specifier_inserted(self, name: str, before_index: int, specifier: typing.Optional[Specifier]) -> None:
        # update the bound list
        if self.container:
            self.bind()
            # self.notify_insert_item("_bound_items", bound_item, before_index)
        # notify
        self.notify_property_changed("specified_objects")
        # send out the changed event
        self.data_event.fire(BoundDataEventType.UNSPECIFIED)

    def __specifier_removed(self, name: str, index: int, specifier: typing.Optional[Specifier]) -> None:
        # update the bound list
        if self.container:
            self.bind()
            # self.notify_remove_item("_bound_items", value, index)
        # notify
        self.notify_property_changed("specified_objects")
        # send out the changed event
        self.data_event.fire(BoundDataEventType.UNSPECIFIED)

    def notify_property_changed(self, key: str) -> None:
        # whenever a property changed event is fired, also fire the changed_event
        # is there a test for this? not that I can find.
        super().notify_property_changed(key)
        if key not in ("bound_item",):
            self.data_event.fire(BoundDataEventType.UNSPECIFIED)

    def get_control_type_default(self, value_type: ComputationVariableType) -> typing.Optional[str]:
        mapping = {
            ComputationVariableType.BOOLEAN: "checkbox",
            ComputationVariableType.INTEGRAL: "slider",
            ComputationVariableType.REAL: "field",
            ComputationVariableType.COMPLEX: "field",
            ComputationVariableType.STRING: "field"
        }
        return mapping.get(value_type, None)

    data_item_types = ("data_item", "data", "display_data", "data_source")  # used for backward compatibility

    @property
    def variable_type(self) -> typing.Optional[ComputationVariableType]:
        if self.value_type is not None:
            return self.value_type
        elif self.specifier is not None:
            return self.specifier.variable_type
        return None

    @variable_type.setter
    def variable_type(self, value_type: typing.Optional[ComputationVariableType]) -> None:
        if value_type != self.variable_type:
            if value_type in (ComputationVariableType.BOOLEAN, ComputationVariableType.INTEGRAL, ComputationVariableType.REAL, ComputationVariableType.COMPLEX, ComputationVariableType.STRING):
                self.specifier = None
                self.secondary_specifier = None
                self.value_type = value_type
                self.control_type = self.get_control_type_default(value_type)
                if value_type == ComputationVariableType.BOOLEAN:
                    self.value_default = True
                elif value_type == ComputationVariableType.INTEGRAL:
                    self.value_default = 0
                elif value_type == ComputationVariableType.REAL:
                    self.value_default = 0.0
                elif value_type == ComputationVariableType.COMPLEX:
                    self.value_default = 0 + 0j
                else:
                    self.value_default = None
                self.value_min = None
                self.value_max = None
            else:
                def lookup(property_name: str) -> str:
                    return _map_variable_type_to_identifier.get(value_type, str()) if value_type else str()

                specifier = specifier_factory(lookup)
                if specifier:
                    self.value_type = None
                    self.control_type = None
                    self.value_default = None
                    self.value_min = None
                    self.value_max = None
                    self.specifier = specifier
                    self.secondary_specifier = None
            self.variable_type_changed_event.fire()

    @property
    def specifier_reference(self) -> typing.Optional[Persistence.PersistentObject]:
        return self.specifier.reference if self.specifier else None

    @specifier_reference.setter
    def specifier_reference(self, reference: typing.Optional[Persistence.PersistentObject]) -> None:
        if self.specifier:
            self.specifier.reference = reference

    @property
    def secondary_specifier_reference(self) -> typing.Optional[Persistence.PersistentObject]:
        return self.secondary_specifier.reference if self.secondary_specifier else None

    @secondary_specifier_reference.setter
    def secondary_specifier_reference(self, reference: typing.Optional[Persistence.PersistentObject]) -> None:
        if self.secondary_specifier:
            self.secondary_specifier.reference = reference

    @property
    def display_label(self) -> str:
        """Return the display label for this computation source/parameter.

        This will be used in the UI to refer to this computation source/parameter.

        The display label is determined in the following preferred order:
            - using the processor description if it exists and includes this source or parameter
            - using the computation handler if it exists and includes this input
            - using the label property if it exists
            - using the name property if it exists
        """
        name = self.name
        label: str | None
        computation_processor = self.__computation_processor
        if computation_processor and name:
            if label := computation_processor.get_input_label(name):
                return label
        processing_id = self.__computation_processing_id
        compute_class = _computation_types.get(processing_id) if processing_id else None
        if compute_class:
            label = typing.cast(typing.Optional[str], getattr(compute_class, "inputs", dict()).get(name, dict()).get("label", str()))
            if label:
                return label
        # not a registered computation, fall back to label or name.
        return self.label or name or str()

    @property
    def entity_id(self) -> typing.Optional[str]:
        computation = self.container
        if isinstance(computation, Computation):
            processing_id = computation.processing_id
            compute_class = _computation_types.get(processing_id) if processing_id else None
            if compute_class:
                label = typing.cast(typing.Optional[str], getattr(compute_class, "inputs", dict()).get(self.name, dict()).get("entity_id", str()))
                if label:
                    return label
        return None

    @property
    def has_range(self) -> bool:
        return self.value_type is not None and self.value_min is not None and self.value_max is not None


def variable_factory(lookup_id: typing.Callable[[str], str]) -> typing.Optional[ComputationVariable]:
    build_map = {
        "variable": ComputationVariable,
    }
    type = lookup_id("type")
    return build_map[type]() if type in build_map else None


def result_factory(lookup_id: typing.Callable[[str], str]) -> ComputationOutput:
    return ComputationOutput()


class DataSource:
    def __init__(self, data_item: DataItem.DataItem | None, display_data_channel: DisplayItem.DisplayDataChannel | None, graphic: Graphics.Graphic | None) -> None:
        assert not (data_item and display_data_channel)
        self.__data_item = data_item
        self.__display_data_channel = display_data_channel
        display_item = typing.cast("DisplayItem.DisplayItem", display_data_channel.container) if display_data_channel else None
        self.__mask_items = list[Graphics.MaskItem]()
        if display_item:
            for graphic_ in display_item.graphics:
                if graphic_.has_attribute(Graphics.GraphicAttributeEnum.TWO_DIMENSIONAL):
                    if graphic_.used_role in ("mask", "fourier_mask"):
                        self.__mask_items.append(graphic_.get_mask_item())
        data_item = display_data_channel.data_item if display_data_channel else data_item
        self.__xdata = data_item.xdata if data_item else None
        self.__display_data_shape_calculator = DisplayItem.DisplayDataShapeCalculator(self.__xdata.data_metadata if self.__xdata else None)
        self.__graphic_bounds = graphic.bounds if isinstance(graphic, Graphics.RectangleTypeGraphic) else None
        self.__graphic_rotation = graphic.rotation if isinstance(graphic, Graphics.RectangleTypeGraphic) else 0.0
        self.__graphic_interval = graphic.interval if isinstance(graphic, Graphics.IntervalGraphic) else None
        self.__display_item = display_item
        self.__cached_display_data_info: DisplayItem.DisplayDataInfo | None = None
        self.__cached_derived_display_values: DisplayItem.DerivedDisplayValues | None = None

    def close(self) -> None:
        self.__cached_display_data_info = None
        self.__cached_derived_display_values = None

    @property
    def __display_data_info(self) -> DisplayItem.DisplayDataInfo | None:
        if not self.__cached_display_data_info:
            display_item = self.__display_item
            self.__cached_display_data_info = display_item._display_data_info if display_item else None
        return self.__cached_display_data_info

    @property
    def __derived_display_values(self) -> DisplayItem.DerivedDisplayValues | None:
        display_data_info = self.__display_data_info
        if display_data_info and not self.__cached_derived_display_values:
            self.__cached_derived_display_values = display_data_info.derived_display_values
        return self.__cached_derived_display_values

    @property
    def data(self) -> typing.Optional[DataAndMetadata._ImageDataType]:
        return self.__xdata.data if self.__xdata else None

    @property
    def xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__xdata

    @property
    def data_metadata(self) -> typing.Optional[DataAndMetadata.DataMetadata]:
        return self.__xdata.data_metadata if self.__xdata else None

    @property
    def element_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__display_data_info.element_data_and_metadata if self.__display_data_info else None

    @property
    def display_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__display_data_info.display_data_and_metadata if self.__display_data_info else None

    @property
    def display_rgba(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        display_data_channel = self.__display_data_channel
        if display_data_channel:
            if derived_display_values := self.__derived_display_values:
                display_rgba = derived_display_values.display_rgba
                return DataAndMetadata.new_data_and_metadata(Image.get_byte_view(display_rgba)) if display_rgba is not None else None
        return None

    @property
    def normalized_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        display_data_channel = self.__display_data_channel
        if display_data_channel:
            if derived_display_values := self.__derived_display_values:
                return derived_display_values.normalized_data_and_metadata
        return None

    @property
    def adjusted_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        display_data_channel = self.__display_data_channel
        if display_data_channel:
            if derived_display_values := self.__derived_display_values:
                return derived_display_values.adjusted_data_and_metadata
        return None

    @property
    def transformed_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        display_data_channel = self.__display_data_channel
        if display_data_channel:
            if derived_display_values := self.__derived_display_values:
                return derived_display_values.transformed_data_and_metadata
        return None

    def __cropped_xdata(self, xdata: typing.Optional[DataAndMetadata.DataAndMetadata]) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        if self.__graphic_bounds is not None and xdata and xdata.is_data_2d:
            if self.__graphic_rotation:
                return Core.function_crop_rotated(xdata, self.__graphic_bounds.as_tuple(), self.__graphic_rotation)
            else:
                return Core.function_crop(xdata, self.__graphic_bounds.as_tuple())
        if self.__graphic_interval is not None and xdata and xdata.is_data_1d:
            return Core.function_crop_interval(xdata, self.__graphic_interval)
        return xdata

    def _crop_xdata(self, xdata: typing.Optional[DataAndMetadata.DataAndMetadata]) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__cropped_xdata(xdata)

    @property
    def cropped_element_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__cropped_xdata(self.element_xdata)

    @property
    def cropped_display_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__cropped_xdata(self.display_xdata)

    @property
    def cropped_normalized_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__cropped_xdata(self.normalized_xdata)

    @property
    def cropped_adjusted_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__cropped_xdata(self.adjusted_xdata)

    @property
    def cropped_transformed_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__cropped_xdata(self.transformed_xdata)

    @property
    def cropped_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        xdata = self.__xdata
        return self.__cropped_xdata(xdata) if xdata else None

    @property
    def filtered_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        xdata = self.__xdata
        filter_xdata = self.filter_xdata
        if xdata and filter_xdata:
            if xdata.is_data_complex_type:
                return Core.function_fourier_mask(xdata, filter_xdata)
            else:
                return filter_xdata * xdata
        return xdata

    @property
    def filter_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        xdata = self.__xdata
        assert xdata
        shape = xdata.datum_dimension_shape
        assert shape is not None
        datum_calibrations = xdata.datum_dimensional_calibrations
        if datum_calibrations is None:
            datum_calibrations = [Calibration.Calibration() for _ in range(len(shape))]
        calibrated_origin: Graphics.CalibratedOriginType
        if len(shape) == 1:
            calibrated_origin = datum_calibrations[0].convert_from_calibrated_value(0.0)
        elif len(shape) == 2:
            calibrated_origin = Geometry.FloatPoint(
                y=datum_calibrations[0].convert_from_calibrated_value(0.0),
                x=datum_calibrations[1].convert_from_calibrated_value(0.0))
        else:
            raise NotImplementedError("Filtering not implemented for data with more than two dimensions.")
        mask: DataAndMetadata._ImageDataType | None = None
        for mask_item in self.__mask_items:
            if mask is None:
                mask = numpy.zeros(shape)
            mask = numpy.logical_or(mask, mask_item.get_mask_data(shape, calibrated_origin))
        if mask is None:
            mask = numpy.ones(shape)
        return DataAndMetadata.new_data_and_metadata(data=mask)


class BoundDataEventType(enum.Enum):
    DATA = "data"
    DISPLAY_DATA = "display_data"
    CROP_REGION = "crop"
    FILTER = "filter"
    VARIABLE = "variable"
    GRAPHIC = "graphic"
    STRUCTURE = "structure"
    UNSPECIFIED = "unknown"


class BoundItemBase(Observable.Observable):
    # note: base objects are different from items temporarily while the notification machinery is put in place

    count = 0

    def __init__(self, specifier: typing.Optional[Specifier]) -> None:
        super().__init__()
        BoundItemBase.count += 1
        self.specifier = specifier
        self.data_event = Event.Event()
        self.valid = False
        self.__base_items: typing.List[Persistence.PersistentObject] = list()

    def close(self) -> None:
        BoundItemBase.count -= 1

    @property
    def computation_value(self) -> typing.Any:
        # this is the value passed to a computation using this bound item
        return self.value

    @property
    def value(self) -> typing.Any:
        # this is the value or input object for the bound item.
        # this may be different from computation_value while transitioning to the asynchronous computation system.
        return None

    @property
    def base_items(self) -> typing.List[Persistence.PersistentObject]:
        return self.__base_items

    def _update_base_items(self, base_items: typing.List[Persistence.PersistentObject]) -> None:
        update_diff_notify(self, "base_items", self.__base_items, base_items)


class BoundData(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: DataSpecifier) -> None:
        super().__init__(specifier)
        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid))
        self.__data_changed_event_listener: typing.Optional[Event.EventListener] = None

        def handle_data() -> None:
            self.data_event.fire(BoundDataEventType.DATA)

        def maintain_data_source() -> None:
            if self.__data_changed_event_listener:
                self.__data_changed_event_listener.close()
                self.__data_changed_event_listener = None
            item = self._item
            if item:
                self.__data_changed_event_listener = item.data_changed_event.listen(handle_data)
            self.valid = item is not None
            self._update_base_items(list(self._get_base_items()))

        def item_registered(item: Persistence.PersistentObject) -> None:
            maintain_data_source()

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            maintain_data_source()

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        maintain_data_source()

    def close(self) -> None:
        if self.__data_changed_event_listener:
            self.__data_changed_event_listener.close()
            self.__data_changed_event_listener = None
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        super().close()

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        return [self._item] if self._item else list()

    @property
    def value(self) -> typing.Optional[DataSource]:
        return DataSource(self._item, None, None) if self._item else None

    @property
    def _item(self) -> typing.Optional[DataItem.DataItem]:
        item = self.__item_reference.item
        if isinstance(item, DisplayItem.DisplayDataChannel):
            item = item.data_item
        return typing.cast(typing.Optional[DataItem.DataItem], item)


class BoundDisplayDataChannelBase(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: Specifier, secondary_specifier: typing.Optional[Specifier]) -> None:
        super().__init__(specifier)

        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid if specifier else None))
        self.__graphic_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(secondary_specifier.reference_uuid if secondary_specifier else None))
        self.__display_data_changed_listener: Event.EventListener | None = None

        def handle_display_data_changed() -> None:
            self.data_event.fire(BoundDataEventType.DISPLAY_DATA)

        def maintain_data_source() -> None:
            self.__display_data_changed_listener = None
            display_data_channel = self._display_data_channel
            if display_data_channel:
                self.__display_data_changed_listener = display_data_channel.display_data_and_metadata_changed.listen(handle_display_data_changed)
            self.valid = display_data_channel is not None
            self._update_base_items(self._get_base_items())

        def item_registered(item: Persistence.PersistentObject) -> None:
            maintain_data_source()

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            maintain_data_source()

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        self.__graphic_reference.on_item_registered = item_registered
        self.__graphic_reference.on_item_unregistered = item_unregistered

        maintain_data_source()

    def close(self) -> None:
        self.__display_data_changed_listener = None
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        self.__graphic_reference.on_item_registered = None
        self.__graphic_reference.on_item_unregistered = None
        super().close()

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        base_items = list()
        if self._display_data_channel:
            if self._display_data_channel.container:
                base_items.append(self._display_data_channel.container)
            if self._display_data_channel.data_item:
                base_items.append(self._display_data_channel.data_item)
        if self._graphic:
            base_items.append(self._graphic)
        return base_items

    @property
    def _display_data_channel(self) -> typing.Optional[DisplayItem.DisplayDataChannel]:
        return typing.cast(typing.Optional[DisplayItem.DisplayDataChannel], self.__item_reference.item)

    @property
    def _graphic(self) -> typing.Optional[Graphics.Graphic]:
        return typing.cast(typing.Optional[Graphics.Graphic], self.__graphic_reference.item)

    @property
    def value(self) -> typing.Optional[DataSource]:
        display_data_channel = self._display_data_channel
        if display_data_channel and display_data_channel.data_item:
            graphic = self._graphic
            return DataSource(None, display_data_channel, graphic)
        return None


class BoundDisplayData(BoundDisplayDataChannelBase):
    pass


class BoundCroppedData(BoundDisplayDataChannelBase):
    pass


class BoundCroppedDisplayData(BoundDisplayDataChannelBase):
    pass


class BoundDataSource(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: DataSourceSpecifier, secondary_specifier: typing.Optional[Specifier]) -> None:
        super().__init__(specifier)

        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid if specifier else None))
        self.__graphic_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(secondary_specifier.reference_uuid if secondary_specifier else None))

        self.__data_changed_event_listener: Event.EventListener | None = None
        self.__display_data_changed_listener: Event.EventListener | None = None
        self.__property_changed_listener: Event.EventListener | None = None
        self.__graphic_property_changed_listeners = list[Event.EventListener | None]()
        self.__graphic_inserted_event_listener: Event.EventListener | None = None
        self.__graphic_removed_event_listener: Event.EventListener | None = None

        def item_registered(item: Persistence.PersistentObject) -> None:
            self.__maintain()

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            self.__maintain()

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        self.__graphic_reference.on_item_registered = item_registered
        self.__graphic_reference.on_item_unregistered = item_unregistered

        self.__maintain()

    def close(self) -> None:
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        self.__graphic_reference.on_item_registered = None
        self.__graphic_reference.on_item_unregistered = None
        self.__data_changed_event_listener = None
        self.__display_data_changed_listener = None
        self.__property_changed_listener = None
        self.__graphic_property_changed_listeners.clear()
        self.__graphic_inserted_event_listener = None
        self.__graphic_removed_event_listener = None
        super().close()

    @property
    def value(self) -> typing.Optional[DataSource]:
        display_data_channel = self._display_data_channel
        if display_data_channel and display_data_channel.data_item:
            graphic = self._graphic
            return DataSource(None, display_data_channel, graphic)
        return None

    def __maintain(self) -> None:
        display_data_channel = self._display_data_channel
        data_item = display_data_channel.data_item if display_data_channel else None
        if display_data_channel and data_item:
            self.valid = True
            graphic = self._graphic

            def handle_data() -> None:
                self.data_event.fire(BoundDataEventType.DATA)

            self.__data_changed_event_listener = data_item.data_changed_event.listen(handle_data)

            def handle_display_data_changed() -> None:
                self.data_event.fire(BoundDataEventType.DISPLAY_DATA)

            self.__display_data_changed_listener = display_data_channel.display_data_and_metadata_changed.listen(handle_display_data_changed)

            def property_changed(key: str) -> None:
                self.data_event.fire(BoundDataEventType.CROP_REGION)

            if graphic:
                self.__property_changed_listener = graphic.property_changed_event.listen(property_changed)

            # when a graphic changes, if it's used in the mask or fourier_mask role, send out the changed event.
            def filter_property_changed(graphic: Graphics.Graphic, key: str) -> None:
                if key == "role" or graphic.used_role in ("mask", "fourier_mask"):
                    self.data_event.fire(BoundDataEventType.FILTER)

            # when a new graphic is inserted, track it
            def graphic_inserted(key: str, graphic: Graphics.Graphic, before_index: int) -> None:
                if key == "graphics":
                    property_changed_listener = None
                    if graphic.has_attribute(Graphics.GraphicAttributeEnum.TWO_DIMENSIONAL):
                        property_changed_listener = graphic.property_changed_event.listen(functools.partial(filter_property_changed, graphic))
                        filter_property_changed(graphic, "label")  # dummy non-role value
                    self.__graphic_property_changed_listeners.insert(before_index, property_changed_listener)

            # when a graphic is removed, untrack it
            def graphic_removed(key: str, graphic: Graphics.Graphic, index: int) -> None:
                if key == "graphics":
                    property_changed_listener = self.__graphic_property_changed_listeners.pop(index)
                    if property_changed_listener:
                        property_changed_listener.close()
                        filter_property_changed(graphic, "label")  # dummy non-role value

            display_item = typing.cast("DisplayItem.DisplayItem", display_data_channel.container) if display_data_channel else None

            self.__graphic_inserted_event_listener = display_item.item_inserted_event.listen(graphic_inserted) if display_item else None
            self.__graphic_removed_event_listener = display_item.item_removed_event.listen(graphic_removed) if display_item else None

            # set up initial tracking
            for graphic in display_item.graphics if display_item else list():
                property_changed_listener = None
                if graphic.has_attribute(Graphics.GraphicAttributeEnum.TWO_DIMENSIONAL):
                    property_changed_listener = graphic.property_changed_event.listen(functools.partial(filter_property_changed, graphic))
                self.__graphic_property_changed_listeners.append(property_changed_listener)
        else:
            self.valid = False
            self.__data_changed_event_listener = None
            self.__display_data_changed_listener = None
            self.__property_changed_listener = None
            self.__graphic_property_changed_listeners.clear()
            self.__graphic_inserted_event_listener = None
            self.__graphic_removed_event_listener = None

        self._update_base_items(self._get_base_items())

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        base_items: typing.List[Persistence.PersistentObject] = list()
        display_data_channel = self._display_data_channel
        data_item = display_data_channel.data_item if display_data_channel else None
        if data_item:
            base_items.append(data_item)
        graphic = self._graphic
        if graphic:
            base_items.append(graphic)
        return base_items

    @property
    def _display_data_channel(self) -> typing.Optional[DisplayItem.DisplayDataChannel]:
        return typing.cast(typing.Optional[DisplayItem.DisplayDataChannel], self.__item_reference.item)

    @property
    def _graphic(self) -> typing.Optional[Graphics.Graphic]:
        return typing.cast(typing.Optional[Graphics.Graphic], self.__graphic_reference.item)


class BoundDataItem(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: DataItemSpecifier) -> None:
        super().__init__(specifier)

        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid if specifier else None))
        self.__data_item_changed_event_listener: typing.Optional[Event.EventListener] = None

        def item_registered(item: Persistence.PersistentObject) -> None:
            assert isinstance(item, DataItem.DataItem)

            def handle_data_item_changed() -> None:
                self.data_event.fire(BoundDataEventType.DATA)

            self.__data_item_changed_event_listener = item.data_item_changed_event.listen(handle_data_item_changed)
            self._update_base_items(self._get_base_items())

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            if self.__data_item_changed_event_listener:
                self.__data_item_changed_event_listener.close()
                self.__data_item_changed_event_listener = None
            self._update_base_items(self._get_base_items())

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        if self.__item_reference.item:
            item_registered(self.__item_reference.item)
            self.valid = True
        else:
            self.valid = False

    def close(self) -> None:
        if self.__data_item_changed_event_listener:
            self.__data_item_changed_event_listener.close()
            self.__data_item_changed_event_listener = None
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        self.__item_reference = typing.cast(typing.Any, None)
        super().close()

    @property
    def computation_value(self) -> typing.Any:
        return DataSource(self._data_item, None, None)

    @property
    def value(self) -> typing.Optional[DataItem.DataItem]:
        return self._data_item

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        return [self._data_item] if self._data_item else list()

    @property
    def _data_item(self) -> typing.Optional[DataItem.DataItem]:
        return typing.cast(typing.Optional[DataItem.DataItem], self.__item_reference.item if self.__item_reference else None)


class BoundFilterLikeData(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: Specifier, secondary_specifier: typing.Optional[Specifier]) -> None:
        super().__init__(specifier)

        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid if specifier else None))
        self.__display_data_changed_listener: Event.EventListener | None = None
        self.__display_item_item_inserted_event_listener: typing.Optional[Event.EventListener] = None
        self.__display_item_item_removed_event_listener: typing.Optional[Event.EventListener] = None

        def handle_display_data_changed() -> None:
            self.data_event.fire(BoundDataEventType.DISPLAY_DATA)

        def maintain_data_source() -> None:
            self.__display_data_changed_listener = None
            if self.__display_item_item_inserted_event_listener:
                self.__display_item_item_inserted_event_listener.close()
                self.__display_item_item_inserted_event_listener = None
            if self.__display_item_item_removed_event_listener:
                self.__display_item_item_removed_event_listener.close()
                self.__display_item_item_removed_event_listener = None
            display_data_channel = self._display_data_channel
            if display_data_channel:
                self.__display_data_changed_listener = display_data_channel.display_data_and_metadata_changed.listen(handle_display_data_changed)
                display_item = typing.cast(typing.Optional[DisplayItem.DisplayItem], display_data_channel.container)
                if display_item:
                    def maintain(name: str, value: typing.Any, index: int) -> None:
                        if name == "graphics":
                            maintain_data_source()

                    self.__display_item_item_inserted_event_listener = display_item.item_inserted_event.listen(maintain)
                    self.__display_item_item_removed_event_listener = display_item.item_removed_event.listen(maintain)
            self.valid = display_data_channel is not None
            self._update_base_items(self._get_base_items())

        def item_registered(item: Persistence.PersistentObject) -> None:
            maintain_data_source()

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            maintain_data_source()

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        maintain_data_source()

    def close(self) -> None:
        self.__display_data_changed_listener = None
        if self.__display_item_item_inserted_event_listener:
            self.__display_item_item_inserted_event_listener.close()
            self.__display_item_item_inserted_event_listener = None
        if self.__display_item_item_removed_event_listener:
            self.__display_item_item_removed_event_listener.close()
            self.__display_item_item_removed_event_listener = None
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        super().close()

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        base_items: typing.List[Persistence.PersistentObject] = list()
        if self._display_data_channel:
            data_item = self._display_data_channel.data_item
            display_item = self._display_data_channel.display_item
            if data_item and display_item:
                base_items.append(display_item)
                base_items.append(data_item)
                graphics = display_item.graphics
                for graphic in graphics:
                    if graphic.has_attribute(Graphics.GraphicAttributeEnum.TWO_DIMENSIONAL):
                        base_items.append(graphic)
        return base_items

    @property
    def _display_data_channel(self) -> typing.Optional[DisplayItem.DisplayDataChannel]:
        return typing.cast(typing.Optional[DisplayItem.DisplayDataChannel], self.__item_reference.item if self.__item_reference else None)

    @property
    def value(self) -> typing.Optional[DataItem.DataItem]:
        display_data_channel = self._display_data_channel
        return display_data_channel.data_item if display_data_channel else None

    @property
    def computation_value(self) -> typing.Optional[DataSource]:
        display_data_channel = self._display_data_channel
        if display_data_channel and display_data_channel.data_item:
            return DataSource(None, display_data_channel, None)
        return None


class BoundFilterData(BoundFilterLikeData):
    pass


class BoundFilteredData(BoundFilterLikeData):
    pass


class BoundDataStructure(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: StructureSpecifier, property_name: typing.Optional[str]) -> None:
        super().__init__(specifier)

        self.__property_name = property_name

        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid if specifier else None))
        self.__changed_listener: typing.Optional[Event.EventListener] = None
        self.__property_changed_listener: typing.Optional[Event.EventListener] = None

        def data_structure_changed(property_name: str) -> None:
            self.data_event.fire(BoundDataEventType.STRUCTURE)

        def item_registered(item: Persistence.PersistentObject) -> None:
            assert isinstance(item, DataStructure.DataStructure)
            self.__changed_listener = item.data_structure_changed_event.listen(data_structure_changed)
            self.__property_changed_listener = item.property_changed_event.listen(data_structure_changed)
            self._update_base_items(self._get_base_items())

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            if self.__changed_listener:
                self.__changed_listener.close()
                self.__changed_listener = None
            if self.__property_changed_listener:
                self.__property_changed_listener.close()
                self.__property_changed_listener = None
            self._update_base_items(self._get_base_items())

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        if self.__item_reference.item:
            item_registered(self.__item_reference.item)
            self.valid = True
        else:
            self.valid = False

    def close(self) -> None:
        if self.__changed_listener:
            self.__changed_listener.close()
            self.__changed_listener = None
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        super().close()

    @property
    def computation_value(self) -> typing.Any:
        if self.__property_name:
            return getattr(self._data_structure, self.__property_name)

        class DataStructureComputationValue:
            def __init__(self, d: typing.Mapping[str, typing.Any]) -> None:
                self.structure_type = d.get("structure_type", None)
                for k, v in d["properties"].items():
                    setattr(self, k, v)

            def get_property(self, property: str) -> typing.Any:
                return getattr(self, property, None)

            def set_property(self, property: str, value: typing.Any) -> None:
                setattr(self, property, value)

        return DataStructureComputationValue(self._data_structure.write_to_dict()) if self._data_structure else None

    @property
    def value(self) -> typing.Any:
        if self._data_structure and self.__property_name:
            return self._data_structure.get_property_value(self.__property_name)
        return self._data_structure

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        return [self._data_structure] if self._data_structure else list()

    @property
    def _data_structure(self) -> typing.Optional[DataStructure.DataStructure]:
        return typing.cast(typing.Optional[DataStructure.DataStructure], self.__item_reference.item if self.__item_reference else None)

    @property
    def _property_name(self) -> typing.Optional[str]:
        return self.__property_name


class BoundGraphic(BoundItemBase):

    def __init__(self, container: Persistence.PersistentObject, specifier: GraphicSpecifier, property_name: typing.Optional[str]) -> None:
        super().__init__(specifier)

        self.__property_name = property_name

        self.__item_reference = container.create_item_reference(item_specifier=Persistence.read_persistent_specifier(specifier.reference_uuid if specifier else None))
        self.__changed_listener: typing.Optional[Event.EventListener] = None

        def property_changed(property_name: str) -> None:
            # temporary hack to improve performance of line profile. long term solution will be to
            # have the computation decide what is a valid reason for recomputing.
            # see the test test_adjusting_interval_on_line_profile_does_not_trigger_recompute
            if not property_name in ("interval_descriptors",):
                self.data_event.fire(BoundDataEventType.GRAPHIC)

        def item_registered(item: Persistence.PersistentObject) -> None:
            self.__changed_listener = item.property_changed_event.listen(property_changed)
            self._update_base_items(self._get_base_items())

        def item_unregistered(item: Persistence.PersistentObject) -> None:
            if self.__changed_listener:
                self.__changed_listener.close()
                self.__changed_listener = None
            self._update_base_items(self._get_base_items())

        self.__item_reference.on_item_registered = item_registered
        self.__item_reference.on_item_unregistered = item_unregistered

        if self.__item_reference.item:
            item_registered(self.__item_reference.item)
            self.valid = True
        else:
            self.valid = False

    def close(self) -> None:
        if self.__changed_listener:
            self.__changed_listener.close()
            self.__changed_listener = None
        self.__item_reference.on_item_registered = None
        self.__item_reference.on_item_unregistered = None
        super().close()

    @property
    def computation_value(self) -> typing.Any:
        region = self._graphic.get_region() if self._graphic else None
        if self.__property_name:
            return getattr(region, self.__property_name)
        return region

    @property
    def value(self) -> typing.Any:
        if self.__property_name:
            return getattr(self._graphic, self.__property_name)
        return self._graphic

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        return [self._graphic] if self._graphic else list()

    @property
    def _graphic(self) -> typing.Optional[Graphics.Graphic]:
        return typing.cast(Graphics.Graphic, self.__item_reference.item if self.__item_reference else None)

    @property
    def _property_name(self) -> typing.Optional[str]:
        return self.__property_name


class ComputationItem:
    def __init__(self, *, item: typing.Optional[Persistence.PersistentObject] = None, type: typing.Optional[str] = None,
                 secondary_item: typing.Optional[Persistence.PersistentObject] = None,
                 items: typing.Optional[typing.Sequence[ComputationItem]] = None) -> None:
        self.item = item
        self.type = type
        self.secondary_item = secondary_item
        self.items = list(items) if items is not None else None


def make_item(item: typing.Optional[Persistence.PersistentObject], *, type: typing.Optional[str] = None, secondary_item: typing.Optional[Persistence.PersistentObject] = None) -> ComputationItem:
    return ComputationItem(item=item, type=type, secondary_item=secondary_item)


def make_item_list(items: typing.Sequence[Persistence.PersistentObject], *, type: typing.Optional[str] = None) -> ComputationItem:
    computation_items: typing.List[ComputationItem] = list()
    for item in items:
        if isinstance(item, ComputationItem):
            computation_items.append(item)
        else:
            computation_items.append(make_item(item, type=type))
    return ComputationItem(items=computation_items)


class BoundList(BoundItemBase):

    def __init__(self, bound_items: typing.Sequence[typing.Optional[BoundItemBase]]) -> None:
        super().__init__(None)
        self.__bound_items: typing.List[typing.Optional[BoundItemBase]] = list()
        self.is_list = True
        self.__changed_listeners: typing.List[typing.Optional[Event.EventListener]] = list()
        self.__inserted_listeners: typing.List[typing.Optional[Event.EventListener]] = list()
        self.__removed_listeners: typing.List[typing.Optional[Event.EventListener]] = list()
        for index, bound_item in enumerate(bound_items):
            self.item_inserted(index, bound_item)

    def close(self) -> None:
        while len(self.__bound_items) > 0:
            self.item_removed(0)
        self.__bound_items = typing.cast(typing.Any, None)
        self.__resolved_items = None
        self.__changed_listeners = typing.cast(typing.Any, None)
        self.__inserted_listeners = typing.cast(typing.Any, None)
        self.__removed_listeners = typing.cast(typing.Any, None)
        super().close()

    @property
    def computation_value(self) -> typing.List[typing.Any]:
        return [bound_item.computation_value if bound_item else None for bound_item in self.__bound_items]

    @property
    def value(self) -> typing.List[typing.Any]:
        return [bound_item.value if bound_item else None for bound_item in self.__bound_items]

    def _get_base_items(self) -> typing.List[Persistence.PersistentObject]:
        base_items: typing.List[Persistence.PersistentObject] = list()
        for bound_item in self.__bound_items:
            if bound_item:
                for base_object in bound_item.base_items:
                    if not base_object in base_items:
                        base_items.append(base_object)
        return base_items

    def get_items(self) -> typing.List[typing.Optional[BoundItemBase]]:
        return copy.copy(self.__bound_items)

    def item_inserted(self, index: int, bound_item: typing.Optional[BoundItemBase]) -> None:
        self.__bound_items.insert(index, bound_item)

        def handle_bound_items_changed(name: str, index: int, value: typing.Any) -> None:
            if name == "base_items":
                self._update_base_items(self._get_base_items())

        self.__changed_listeners.insert(index, bound_item.data_event.listen(self.data_event.fire) if bound_item else None)
        self.__inserted_listeners.insert(index, bound_item.item_inserted_event.listen(handle_bound_items_changed) if bound_item else None)
        self.__removed_listeners.insert(index, bound_item.item_removed_event.listen(handle_bound_items_changed) if bound_item else None)
        self._update_base_items(self._get_base_items())

    def item_removed(self, index: int) -> None:
        bound_item = self.__bound_items.pop(index)
        if bound_item:
            bound_item.close()
        changed_listener = self.__changed_listeners.pop(index)
        if changed_listener:
            changed_listener.close()
        inserted_listener = self.__inserted_listeners.pop(index)
        if inserted_listener:
            inserted_listener.close()
        removed_listener = self.__removed_listeners.pop(index)
        if removed_listener:
            removed_listener.close()
        self._update_base_items(self._get_base_items())



class ComputationErrorNotification(Notification.Notification):
    def __init__(self, computation: Computation) -> None:
        super().__init__("nion.computation.error", "\N{WARNING SIGN} Computation Error", "The computation is in an error state.", computation.error_text or str())
        self.computation = computation


# an enumeration of the computation status
class ComputationResultStatusEnum(enum.StrEnum):
    PENDING   = "pending"     # pending
    SUCCESS   = "successful"  # finished successfully
    CANCELLED = "cancelled"   # cancelled, result indeterminate
    ERROR     = "error"       # encountered error, result indeterminate


class Computation(Persistence.PersistentObject):
    """A computation on data and other inputs.

    Watches for changes to the sources and fires a computation_mutated_event
    when a new computation needs to occur.

    Call parse_expression first to establish the computation. Bind will be automatically called.

    Call bind to establish connections after reloading. Call unbind to release connections.

    Listen to computation_mutated_event and call evaluate in response to perform
    computation (on thread).

    The computation will listen to any bound items established in the bind method. When those
    items signal a change, the computation_mutated_event will be fired.

    The processing_id is used to specify a computation that may be updated with a different script
    in the future. For instance, the line profile processing via the UI will produce a somewhat
    complicated computation expression. By recording processing_id, if the computation expression
    evolves to a better version in the future, it can be replaced with the newer version by knowing
    that the intention of the original expression was a line profile from the UI.

    The processing_id is cleared if the user changes the script expression.
    """

    def __init__(self, expression: typing.Optional[str] = None) -> None:
        super().__init__()
        self.define_type("computation")
        self.define_property("source_specifier", changed=self.__source_specifier_changed, key="source_uuid", hidden=True)
        self.define_property("original_expression", expression, hidden=True)
        self.define_property("error_text", changed=self.__property_changed, hidden=True)
        self.define_property("last_computed_elapsed_time", changed=self.__property_changed, hidden=True)
        self.define_property("last_computed_timestamp", converter=Converter.DatetimeToStringConverter(), changed=self.__property_changed, hidden=True)
        self.define_property("last_computed_status", ComputationResultStatusEnum.PENDING.value, changed=self.__property_changed, hidden=True)
        self.define_property("label", changed=self.__property_changed, hidden=True)
        self.define_property("processing_id", changed=self.__property_changed, hidden=True)  # see note above
        self.define_property("needs_recompute", False, changed=self.__property_changed, hidden=True)
        self.define_property("auto_update", True, changed=self.__property_changed, hidden=True)
        self.define_relationship("variables", variable_factory, insert=self.__variable_inserted, remove=self.__variable_removed, hidden=True)
        self.define_relationship("results", result_factory, insert=self.__result_inserted, remove=self.__result_removed, hidden=True)
        self.attributes: Persistence.PersistentDictType = dict()  # not persistent, defined by underlying class
        self.__source_reference = self.create_item_reference()
        self.__variable_changed_event_listeners: typing.List[Event.EventListener] = list()
        self.__variable_base_item_inserted_event_listeners: typing.List[Event.EventListener] = list()
        self.__variable_base_item_removed_event_listeners: typing.List[Event.EventListener] = list()
        self.__result_changed_event_listeners: typing.List[Event.EventListener] = list()
        self.__result_base_item_inserted_event_listeners: typing.List[Event.EventListener] = list()
        self.__result_base_item_removed_event_listeners: typing.List[Event.EventListener] = list()
        self.last_evaluate_data_time = 0.0
        self.__in_transaction_state = False
        self.__write_delay_modified_count = 0
        self.__recompute_enabled = True  # used for disabling recompute machinery while close document
        self.__needs_update = True
        self.computation_mutated_event = Event.Event()
        self.computation_output_changed_event = Event.Event()
        self.is_initial_computation_complete = threading.Event()  # helpful for waiting for initial computation
        self._evaluation_count_for_test = 0
        self.__input_items: typing.List[Persistence.PersistentObject] = list()
        self.__direct_input_items: typing.List[Persistence.PersistentObject] = list()
        self.__output_items: typing.List[Persistence.PersistentObject] = list()
        self._inputs: typing.Set[Persistence.PersistentObject] = set()  # used by document model for tracking dependencies
        self._outputs: typing.Set[Persistence.PersistentObject] = set()
        self.pending_project: typing.Optional[Project.Project] = None  # used for new computations to tell them where they'll end up
        self.__progress: float | None = None
        self._stop_computation_event = Event.Event()
        self.__error_stack_trace = str()
        self.__error_notification: typing.Optional[Notification.Notification] = None
        # manage the state of asynchronous computations. these can only be modified on main thread.
        self.is_running = False
        # if the computation is committing, it won't be soft deleted if outputs are intentionally deleted.
        self.is_committing = False
        # if the computation is running and needs to be deleted, this can delay deletion until the computation finishes.
        self.is_deleted = False

    def close(self) -> None:
        # the error notification can no longer open this computation for editing, and it would keep its document in memory.
        if self.__error_notification:
            self.__error_notification.dismiss()
            self.__error_notification = None
        self.__variable_changed_event_listeners = typing.cast(typing.Any, None)
        self.__variable_base_item_inserted_event_listeners = typing.cast(typing.Any, None)
        self.__variable_base_item_removed_event_listeners = typing.cast(typing.Any, None)
        self.__result_changed_event_listeners = typing.cast(typing.Any, None)
        self.__result_base_item_inserted_event_listeners = typing.cast(typing.Any, None)
        self.__result_base_item_removed_event_listeners = typing.cast(typing.Any, None)
        super().close()

    @property
    def needs_update(self) -> bool:
        return self.__needs_update

    @needs_update.setter
    def needs_update(self, value: bool) -> None:
        if value != self.__needs_update:
            self.__needs_update = value
            self.notify_property_changed("needs_update")
            if self.__recompute_enabled:
                # whether the computation needs to run is not a change to the computation, so keep the modified state,
                # which undo of a change to the computation compares to see that it still applies.
                modified_state = self.modified_state
                self._set_persistent_property_value("needs_recompute", value)
                self.modified_state = modified_state

    def reset(self) -> None:
        # called after the model (project) is loaded. this ensures the state of needs_update is correctly set
        # since it may have been udpated due to inputs becoming available.
        self.needs_update = self._get_persistent_property_value("needs_recompute") or False

    def about_to_be_deleted(self) -> None:
        # called when computation is about to be deleted via model closing. this ensures that input objects to
        # this computation do not trigger recompute.
        self.__recompute_enabled = False

    def soft_delete(self) -> None:
        # soft delete triggers deletion after the computation finishes running. this method marks the computation
        # for soft delete and flags it to stop.
        self.is_deleted = True
        self.stop()

    @property
    def in_transaction_state(self) -> bool:
        return self.__in_transaction_state

    def __enter_write_delay_state(self) -> None:
        self.__write_delay_modified_count = self.modified_count
        if self.persistent_object_context:
            self.enter_write_delay()

    def __exit_write_delay_state(self) -> None:
        if self.persistent_object_context:
            self.exit_write_delay()
            if self.modified_count > self.__write_delay_modified_count:
                self.rewrite()

    def _transaction_state_entered(self) -> None:
        self.__in_transaction_state = True
        # first enter the write delay state.
        self.__enter_write_delay_state()

    def _transaction_state_exited(self) -> None:
        self.__in_transaction_state = False
        # exit the write delay state.
        self.__exit_write_delay_state()

    def persistent_object_context_changed(self) -> None:
        # handle case where persistent object context is set on an item that is already under transaction.
        # this can occur during acquisition. any other cases?
        super().persistent_object_context_changed()

        if self.__in_transaction_state:
            self.__enter_write_delay_state()

    @property
    def variables(self) -> typing.Sequence[ComputationVariable]:
        return typing.cast(typing.Sequence[ComputationVariable], self._get_relationship_values("variables"))

    @property
    def results(self) -> typing.Sequence[ComputationOutput]:
        return typing.cast(typing.Sequence[ComputationOutput], self._get_relationship_values("results"))

    @property
    def project(self) -> Project.Project:
        return typing.cast("Project.Project", self.container)

    def create_proxy(self) -> Persistence.PersistentObjectProxy[Computation]:
        return self.project.create_item_proxy(item=self)

    @property
    def item_specifier(self) -> Persistence.PersistentObjectSpecifier:
        return Persistence.PersistentObjectSpecifier(self.uuid)

    def read_properties_from_dict(self, d: Persistence.PersistentDictType) -> None:
        """Set the source, expression, error text, label and processing id given in a dict of persistent keys.

        The keys read are source_uuid, original_expression, error_text, label and processing_id, as write_to_dict writes them. Other keys
        are ignored, and a property whose key is missing is left as it is. A key whose value is None clears its property. A change to the
        expression marks the computation for update.
        """
        if "source_uuid" in d:
            self.source_specifier = d["source_uuid"]
        if "original_expression" in d and d["original_expression"] != self.original_expression:
            self.original_expression = d["original_expression"]
            self.needs_update = True
            self.computation_mutated_event.fire()
        if "error_text" in d:
            self.error_text = d["error_text"]
        if "label" in d:
            self.label = d["label"]
        if "processing_id" in d:
            self.processing_id = d["processing_id"]

    @property
    def source(self) -> typing.Optional[Persistence.PersistentObject]:
        return self.__source_reference.item

    @source.setter
    def source(self, source: typing.Optional[Persistence.PersistentObject]) -> None:
        self.__source_reference.item = source
        self.source_specifier = Persistence.write_persistent_specifier(source.uuid) if source else None

    def is_valid_with_removals(self, items: typing.Set[Persistence.PersistentObject]) -> bool:
        for variable in self.variables:
            if variable.object_specifiers:
                input_items = set(variable.input_items)
                # if removing items results in no bound items and at least some items are in bound items, computation
                # is no longer valid. all items of at least one set have been removed. do not remove computations with
                # empty bound items that already exist.
                if not (input_items - items) and input_items.intersection(items):
                    return False
        return True

    def __source_specifier_changed(self, name: str, d: Persistence.PersistentDictType) -> None:
        self.__source_reference.item_specifier = Persistence.read_persistent_specifier(d)

    @property
    def needs_recompute(self) -> bool:
        return typing.cast(bool | None, self._get_persistent_property_value("needs_recompute")) == True

    @needs_recompute.setter
    def needs_recompute(self, value: bool) -> None:
        self._set_persistent_property_value("needs_recompute", value)

    @property
    def auto_update(self) -> bool:
        return typing.cast(bool | None, self._get_persistent_property_value("auto_update")) == True

    @auto_update.setter
    def auto_update(self, value: bool) -> None:
        self._set_persistent_property_value("auto_update", value)

    @property
    def processing_id(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("processing_id"))

    @processing_id.setter
    def processing_id(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("processing_id", value)

    @property
    def has_mapping_choice(self) -> bool:
        """Return whether the source can either compute the displayed element (not mapped) or each datum (mapped)."""
        return self.processing_id in Model.window_processing_ids

    @property
    def is_always_mapped(self) -> bool:
        """Return whether the source always computes each datum, leaving no choice of input operation."""
        return self.processing_id in Model.mapped_processing_ids

    @property
    def is_on_executor_path(self) -> bool:
        """Return whether the computation runs on the executor path: its processor exists and is not an old built-in."""
        computation_processor = self.computation_processor
        return computation_processor is not None and not computation_processor.old_built_in

    @property
    def label(self) -> typing.Optional[str]:
        """Return the label for this computation.

        This will be used in the UI to refer to this computation.

        The label is determined in the following preferred order:
            - using the processor description if it exists
            - using the computation handler if it exists
            - using the label property if it exists
        """
        if computation_processor := self.computation_processor:
            if label := computation_processor.title:
                return label
        processing_id = self.processing_id
        compute_class = _computation_types.get(processing_id) if processing_id else None
        if compute_class:
            label = typing.cast(str | None, getattr(compute_class, "label", None))
            if label:
                return label
        return typing.cast(str | None, self._get_persistent_property_value("label"))

    @label.setter
    def label(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("label", value)

    def get_computation_attribute(self, attribute: str, default: typing.Any = None) -> typing.Any:
        """Return an attribute for this computation.

        The attribute is determined in the following preferred order:
            - using the processor description if it exists and has the attribute
            - using the computation handler if it exists
        """
        computation_processor = self.computation_processor
        if computation_processor and attribute in computation_processor.attributes:
            return computation_processor.attributes[attribute]
        processing_id = self.processing_id
        compute_class = _computation_types.get(processing_id) if processing_id else None
        if compute_class:
            return getattr(compute_class, "attributes", dict()).get(attribute, default)
        return default

    @property
    def source_specifier(self) -> typing.Optional[Persistence._SpecifierType]:
        return typing.cast(typing.Optional[Persistence._SpecifierType], self._get_persistent_property_value("source_specifier"))

    @source_specifier.setter
    def source_specifier(self, value: typing.Optional[Persistence._SpecifierType]) -> None:
        self._set_persistent_property_value("source_specifier", value)

    @property
    def original_expression(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("original_expression"))

    @original_expression.setter
    def original_expression(self, value: typing.Optional[str]) -> None:
        self._set_persistent_property_value("original_expression", value)

    @property
    def error_text(self) -> typing.Optional[str]:
        return typing.cast(typing.Optional[str], self._get_persistent_property_value("error_text"))

    @error_text.setter
    def error_text(self, value: typing.Optional[str]) -> None:
        modified_state = self.modified_state
        self._set_persistent_property_value("error_text", value)
        self.modified_state = modified_state
        if self.__error_notification:
            self.__error_notification.dismiss()
            self.__error_notification = None
        if value:
            self.__error_notification = ComputationErrorNotification(self)
            Notification.notify(self.__error_notification)

    @property
    def error_stack_trace(self) -> str:
        return self.__error_stack_trace

    @error_stack_trace.setter
    def error_stack_trace(self, value: str) -> None:
        if self.__error_stack_trace != value:
            self.__error_stack_trace = value
            self.notify_property_changed("error_stack_trace")

    def update_status(self, computed_status: ComputationResultStatusEnum, error_text: str | None, error_stack_trace: str | None, timestamp: datetime.datetime | None, elapsed_time: float | None) -> None:
        # the status records a run of the computation, not a change to it, so keep the modified state, as the error text
        # does, which undo of a change to the computation compares to see that it still applies.
        modified_state = self.modified_state
        self._set_persistent_property_value("last_computed_status", computed_status.value)
        self._set_persistent_property_value("last_computed_elapsed_time", elapsed_time)
        self._set_persistent_property_value("last_computed_timestamp", timestamp)
        self.modified_state = modified_state
        self.notify_property_changed("last_computed_elapsed_time")
        self.notify_property_changed("last_computed_timestamp")
        self.notify_property_changed("last_computed_status")
        if self.error_text != error_text:
            self.error_text = error_text
        error_stack_trace = error_stack_trace or str()
        if self.error_stack_trace != error_stack_trace:
            self.error_stack_trace = error_stack_trace

    @property
    def last_computed_elapsed_time(self) -> float | None:
        return typing.cast(float | None, self._get_persistent_property_value("last_computed_elapsed_time"))

    @property
    def last_computed_timestamp(self) -> datetime.datetime | None:
        return typing.cast(datetime.datetime | None, self._get_persistent_property_value("last_computed_timestamp"))

    @property
    def last_computed_status(self) -> ComputationResultStatusEnum:
        status_str = typing.cast(str | None, self._get_persistent_property_value("last_computed_status"))
        try:
            return ComputationResultStatusEnum(status_str or "pending")
        except ValueError:
            return ComputationResultStatusEnum.PENDING

    @property
    def progress(self) -> float | None:
        return self.__progress

    def _set_progress(self, value: float | None) -> None:
        # this is a method instead of a property as a reminder that this is an internal property and should not be
        # set by external code.
        if self.__progress != value:
            self.__progress = value
            self.notify_property_changed("progress")

    def stop(self) -> None:
        self._stop_computation_event.fire()

    def __property_changed(self, name: str, value: typing.Optional[str]) -> None:
        self.notify_property_changed(name)
        self.computation_mutated_event.fire()

    def __get_output_items(self) -> typing.List[Persistence.PersistentObject]:
        output_items = list()
        for result in self.results:
            output_items.extend(result.output_items)
        return output_items

    def __result_inserted(self, name: str, before_index: int, result: ComputationOutput) -> None:
        assert name == "results"

        def handle_result_item_inserted(name: str, value: typing.Any, index: int) -> None:
            if name == "base_items":
                update_diff_notify(self, "output_items", self.__output_items, self.__get_output_items())
                self.computation_output_changed_event.fire()

        def handle_result_item_removed(name: str, value: typing.Any, index: int) -> None:
            if name == "base_items":
                update_diff_notify(self, "output_items", self.__output_items, self.__get_output_items())

        self.__result_base_item_inserted_event_listeners.insert(before_index, result.item_inserted_event.listen(handle_result_item_inserted))
        self.__result_base_item_removed_event_listeners.insert(before_index, result.item_removed_event.listen(handle_result_item_removed))

        def handle_result_changed(property_name: str) -> None:
            if property_name == "specifier":
                update_diff_notify(self, "output_items", self.__output_items, self.__get_output_items())
                self.computation_output_changed_event.fire()

        self.__result_changed_event_listeners.insert(before_index, result.property_changed_event.listen(handle_result_changed))

        result.bind()

        update_diff_notify(self, "output_items", self.__output_items, self.__get_output_items())

    def __result_removed(self, name: str, index: int, result: ComputationOutput) -> None:
        assert name == "results"
        self.__result_changed_event_listeners.pop(index).close()
        self.__result_base_item_inserted_event_listeners.pop(index).close()
        self.__result_base_item_removed_event_listeners.pop(index).close()
        result.unbind()
        update_diff_notify(self, "output_items", self.__output_items, self.__get_output_items())

    def __get_input_items(self) -> typing.List[Persistence.PersistentObject]:
        input_items = list()
        for variable in self.variables:
            input_items.extend(variable.input_items)
        return input_items

    def __get_direct_input_items(self) -> typing.List[Persistence.PersistentObject]:
        input_items = list()
        for variable in self.variables:
            input_items.extend(variable.direct_input_items)
        return input_items

    def __variable_inserted(self, name: str, before_index: int, variable: ComputationVariable) -> None:
        assert name == "variables"

        def needs_update(variable: ComputationVariable, event_type: BoundDataEventType) -> None:
            # When a variable has input_operation.is_display_operation set, DISPLAY_DATA events should trigger an update.
            if variable.input_operation.is_display_operation and event_type == BoundDataEventType.DISPLAY_DATA:
                if self.is_resolved and not self.is_deleted:
                    self.needs_update = True
            elif not self.computation_processor or (self.computation_processor.needs_update_for_event(variable.name, event_type) and self.is_resolved and not self.is_deleted):
                self.needs_update = True

            self.computation_mutated_event.fire()

        self.__variable_changed_event_listeners.insert(before_index, variable.data_event.listen(functools.partial(needs_update, variable)))

        def handle_variable_item_inserted(variable: ComputationVariable, name: str, value: typing.Any, index: int) -> None:
            if name == "base_items":
                update_diff_notify(self, "input_items", self.__input_items, self.__get_input_items())
                update_diff_notify(self, "direct_input_items", self.__direct_input_items, self.__get_direct_input_items())
                needs_update(variable, BoundDataEventType.UNSPECIFIED)

        def handle_variable_item_removed(variable: ComputationVariable, name: str, value: typing.Any, index: int) -> None:
            if name == "base_items":
                update_diff_notify(self, "input_items", self.__input_items, self.__get_input_items())
                update_diff_notify(self, "direct_input_items", self.__direct_input_items, self.__get_direct_input_items())
                needs_update(variable, BoundDataEventType.UNSPECIFIED)

        self.__variable_base_item_inserted_event_listeners.insert(before_index, variable.item_inserted_event.listen(functools.partial(handle_variable_item_inserted, variable)))
        self.__variable_base_item_removed_event_listeners.insert(before_index, variable.item_removed_event.listen(functools.partial(handle_variable_item_removed, variable)))

        variable.set_computation_processor(self.computation_processor, self.processing_id)
        variable.bind()

        if not self._is_reading:
            self.computation_mutated_event.fire()
            self.needs_update = True
            self.notify_insert_item("variables", variable, before_index)

        update_diff_notify(self, "input_items", self.__input_items, self.__get_input_items())
        update_diff_notify(self, "direct_input_items", self.__direct_input_items, self.__get_direct_input_items())

    def __variable_removed(self, name: str, index: int, variable: ComputationVariable) -> None:
        assert name == "variables"
        self.__variable_changed_event_listeners.pop(index).close()
        self.__variable_base_item_inserted_event_listeners.pop(index).close()
        self.__variable_base_item_removed_event_listeners.pop(index).close()
        variable.unbind()
        variable.set_computation_processor(None, None)
        self.computation_mutated_event.fire()
        self.needs_update = True
        self.notify_remove_item("variables", variable, index)
        update_diff_notify(self, "input_items", self.__input_items, self.__get_input_items())
        update_diff_notify(self, "direct_input_items", self.__direct_input_items, self.__get_direct_input_items())

    def add_variable(self, variable: ComputationVariable) -> None:
        self.insert_variable(len(self.variables), variable)

    def insert_variable(self, index: int, variable: ComputationVariable) -> None:
        self.insert_item("variables", index, variable)

    def remove_variable(self, variable: ComputationVariable) -> None:
        self.remove_item("variables", variable)

    def create_variable(self, name: typing.Optional[str] = None, value_type: typing.Optional[ComputationVariableType | str] = None,
                        value: typing.Any = None, value_default: typing.Any = None, value_min: typing.Any = None,
                        value_max: typing.Any = None, control_type: typing.Optional[str] = None,
                        specified_item: typing.Optional[Persistence.PersistentObject] = None,
                        label: typing.Optional[str] = None) -> ComputationVariable:
        specifier = get_object_specifier(specified_item)
        value_type_e = value_type if isinstance(value_type, ComputationVariableType) else (_map_identifier_to_variable_type[value_type] if value_type else None)
        variable = ComputationVariable(name, value_type=value_type_e, value=value, value_default=value_default,
                                       value_min=value_min, value_max=value_max, control_type=control_type,
                                       specifier=specifier, label=label)
        self.add_variable(variable)
        return variable

    def create_input_item(self, name: str, input_item: ComputationItem, *, property_name: typing.Optional[str] = None,
                          label: typing.Optional[str] = None, _item_specifier: typing.Optional[Specifier] = None,
                          input_operation: ComputationInputOperation | None = None) -> ComputationVariable:
        if input_item.secondary_item:
            assert isinstance(input_item.secondary_item, Graphics.Graphic)
        # Note: _item_specifier is only for testing
        if input_item.items is not None:
            variable = ComputationVariable(name, items=input_item.items, label=label, input_operation=input_operation)
            self.add_variable(variable)
            return variable
        else:
            specifier = _item_specifier or get_object_specifier(input_item.item, input_item.type)
            secondary_specifier = get_object_specifier(input_item.secondary_item) if input_item.secondary_item else None
            variable = ComputationVariable(name, specifier=specifier, secondary_specifier=secondary_specifier, property_name=property_name, label=label, input_operation=input_operation)
            self.add_variable(variable)
            return variable

    def create_output_item(self, name: str, output_item: typing.Optional[ComputationItem] = None, *,
                           label: typing.Optional[str] = None,
                           _item_specifier: typing.Optional[Specifier] = None) -> typing.Optional[ComputationOutput]:
        # Note: _item_specifier is only for testing
        if output_item and output_item.items is not None:
            specifiers = [get_object_specifier(item.item) for item in output_item.items]
            result = ComputationOutput(name, specifiers=specifiers, label=label)  # type: ignore
            self.append_item("results", result)
            self.computation_mutated_event.fire()
            return result
        elif output_item:
            assert not output_item.type
            assert not output_item.secondary_item
            specifier = _item_specifier or get_object_specifier(output_item.item)
            result = ComputationOutput(name, specifier=specifier, label=label)
            self.append_item("results", result)
            self.computation_mutated_event.fire()
            return result
        return None

    def remove_item_from_objects(self, name: str, index: int) -> None:
        variable = self._get_variable(name)
        if variable:
            variable._remove_item_from_list(index)

    def insert_item_into_objects(self, name: str, index: int, input_item: ComputationItem) -> None:
        variable = self._get_variable(name)
        specifier = get_object_specifier(input_item.item, input_item.type)
        if variable and specifier is not None:
            variable._insert_specifier_in_list(index, specifier)

    def list_item_removed(self, object: typing.Any) -> typing.Optional[typing.Tuple[int, int, typing.Optional[Specifier]]]:
        # when an item is removed from the library, this method is called for each computation.
        # if the item being removed matches a variable item, mark the computation as needing an update.
        # if the item is contained in a list variable, create undelete entries and return them.
        # undelete_entries = list()
        for variable in self.variables:
            # check if the bound item matches the object. mark for update if so.
            # TODO: really needed?
            if variable.bound_item and variable.bound_item.value == object:
                self.needs_update = True
            # check if the bound item is a list and item in list matches the object. if so, create
            # an undelete entry for the variable. undelete entry describes how to reconstitute
            # the list item.
            if variable.object_specifiers:
                for index, (object_specifier, bound_item) in enumerate(zip(variable.object_specifiers, variable._bound_items)):
                    base_items = bound_item.base_items if bound_item else list()
                    if object in base_items:
                        object_specifier_copy = copy.deepcopy(object_specifier)
                        variables_index = self.variables.index(variable)
                        variable._remove_item_from_list(index)
                        return (index, variables_index, object_specifier_copy)
        return None

    @property
    def expression(self) -> typing.Optional[str]:
        return self.original_expression

    @expression.setter
    def expression(self, value: typing.Optional[str]) -> None:
        if value != self.original_expression:
            self.original_expression = value
            self.processing_id = None
            self.needs_update = True
            self.computation_mutated_event.fire()

    @classmethod
    def parse_names(cls, expression: str) -> typing.Set[str]:
        """Return the list of identifiers used in the expression."""
        names: typing.Set[str] = set()
        try:
            ast_node = ast.parse(expression, "ast")

            class Visitor(ast.NodeVisitor):
                def visit_Name(self, node: typing.Any) -> None:
                    names.add(node.id)

            Visitor().visit(ast_node)
        except Exception:
            pass
        return names

    def __resolve_inputs(self, api: typing.Any) -> typing.Tuple[ComputationParameters, bool]:
        computation_parameter_dict = dict[str, ComputationParameter]()
        is_resolved = True
        for variable in self.variables:
            bound_object = variable.bound_item
            if bound_object is not None:
                resolved_object = bound_object.computation_value if bound_object else None
                # in the ideal world, we could clone the object/data and computations would not be
                # able to modify the input objects; reality, though, dictates that performance is
                # more important than this protection. so use the resolved object directly.
                api_object = api._new_api_object(resolved_object) if resolved_object else None
                computation_parameter_value = api_object if api_object else resolved_object  # use api only if resolved_object is an api style object
                computation_parameter_dict[variable.name] = ComputationParameter(computation_parameter_value, variable.input_operation)
                is_resolved = is_resolved and resolved_object is not None
            else:
                is_resolved = False
        for result in self.results:
            is_resolved = is_resolved and result.is_resolved
        return ComputationParameters(computation_parameter_dict), is_resolved

    async def async_evaluate(self, event_loop: asyncio.AbstractEventLoop, thread_pool_executor: concurrent.futures.ThreadPoolExecutor) -> typing.Optional[ComputationExecutor]:
        # this function is always run on the main thread.
        # run the execute function in a thread pool executor using the asyncio event loop.
        # the executor and all parameters are assumed to be thread safe.
        executor: typing.Optional[ComputationExecutor] = None
        needs_update = self.needs_update
        self.needs_update = False
        if needs_update:
            api = PlugInManager.api_broker_fn("~1.0", None)
            has_new_registered_processor = self.computation_processor is not None and not self.computation_processor.old_built_in
            if self.expression and not has_new_registered_processor:
                executor = ScriptExpressionComputationExecutor(self, api)
            else:
                executor = RegisteredComputationExecutor(self, api)
            computation_parameters, is_resolved = self.__resolve_inputs(api)
            if is_resolved:
                def execute(context: ComputationExecutorContext, kwargs: dict[str, typing.Any]) -> None:
                    # execute is not allowed to raise exceptions.
                    executor.execute(context)
                    self._set_progress(None)

                self._set_progress(0.0)
                context = ComputationExecutorContext(self, computation_parameters)

                await event_loop.run_in_executor(thread_pool_executor, execute, context, dict(computation_parameters.parameter_value_map))
            else:
                executor.error_text = _("Missing parameters.")
            self._evaluation_count_for_test += 1
            self.last_evaluate_data_time = time.perf_counter()
        return executor

    def evaluate(self, api: typing.Any) -> typing.Optional[ComputationExecutor]:
        executor: typing.Optional[ComputationExecutor] = None
        needs_update = self.needs_update
        self.needs_update = False
        if needs_update:
            has_new_registered_processor = self.computation_processor is not None and not self.computation_processor.old_built_in
            if self.expression and not has_new_registered_processor:
                executor = ScriptExpressionComputationExecutor(self, api)
            else:
                executor = RegisteredComputationExecutor(self, api)
            computation_parameters, is_resolved = self.__resolve_inputs(api)
            if is_resolved:
                executor.execute(ComputationExecutorContext(self, computation_parameters))
            else:
                executor.error_text = _("Missing parameters.")
            self._evaluation_count_for_test += 1
            self.last_evaluate_data_time = time.perf_counter()
        return executor

    @property
    def is_resolved(self) -> bool:
        for variable in self.variables:
            if not variable.is_resolved:
                return False
        for result in self.results:
            if not result.is_resolved:
                return False
        return True

    @property
    def is_orphaned(self) -> bool:
        for result in self.results:
            if not result.is_resolved:
                return True
        return False

    def undelete_variable_item(self, name: str, index: int, specifier: Specifier) -> None:
        variable = self._get_variable(name)
        if variable:
            variable._insert_specifier_in_list(index, specifier)

    def get_preliminary_input_items(self) -> typing.Set[Persistence.PersistentObject]:
        input_items: typing.Set[Persistence.PersistentObject] = set()
        container = self if self.persistent_object_context else self.pending_project or self
        for variable in self.variables:
            if variable.object_specifiers:
                for object_specifier in variable.object_specifiers:
                    bound_item = object_specifier.get_bound_item(container) if object_specifier else None
                    if bound_item:
                        with contextlib.closing(bound_item):
                            input_items.update(set(bound_item.base_items))
            else:
                if variable._variable_specifier:
                    bound_item = variable._variable_specifier.get_bound_item(container, variable.secondary_specifier, variable.property_name)
                    if bound_item:
                        with contextlib.closing(bound_item):
                            input_items.update(set(bound_item.base_items))
        return input_items

    def get_preliminary_output_items(self) -> typing.Set[Persistence.PersistentObject]:
        output_items: typing.Set[Persistence.PersistentObject] = set()
        container = self if self.persistent_object_context else self.pending_project or self
        for result in self.results:
            if result.specifier:
                bound_item = result.specifier.get_bound_item(container) if result.specifier else None
                if bound_item:
                    with contextlib.closing(bound_item):
                        output_items.update(set(bound_item.base_items))
            else:
                for specifier in result.specifiers:
                    bound_item = specifier.get_bound_item(container) if specifier else None
                    if bound_item:
                        with contextlib.closing(bound_item):
                            output_items.update(set(bound_item.base_items))
        return output_items

    @property
    def input_items(self) -> typing.List[Persistence.PersistentObject]:
        return self.__input_items

    @property
    def direct_input_items(self) -> typing.List[Persistence.PersistentObject]:
        return self.__direct_input_items

    @property
    def output_items(self) -> typing.List[Persistence.PersistentObject]:
        return self.__output_items

    def set_input_item(self, name: str, input_item: ComputationItem) -> None:
        variable = self._get_variable(name)
        if variable:
            assert input_item.item
            assert input_item.type is None
            assert input_item.secondary_item is None
            assert input_item.items is None
            variable.specifier = get_object_specifier(input_item.item)

    def set_output_item(self, name:str, output_item: typing.Optional[ComputationItem]) -> None:
        result = self._get_output(name)
        if result:
            if output_item and output_item.items is not None:
                result.specifiers = [get_object_specifier(o.item) for o in output_item.items]
            else:
                if output_item:
                    assert output_item.item
                    assert output_item.type is None
                    assert output_item.secondary_item is None
                result.specifier = get_object_specifier(output_item.item) if output_item else None

    def get_input(self, name: str) -> typing.Any:
        variable = self._get_variable(name)
        return variable.bound_item.value if variable and variable.bound_item else None

    def get_input_data_item(self, name: str) -> DataItem.DataItem | None:
        variable = self._get_variable(name)
        bound_item = variable.bound_item if variable else None
        return bound_item.base_items[0] if bound_item and len(bound_item.base_items) > 0 and isinstance(bound_item.base_items[0], DataItem.DataItem) else None

    def get_input_graphic(self, name: str) -> Graphics.Graphic | None:
        variable = self._get_variable(name)
        bound_item = variable.bound_item if variable else None
        return bound_item.base_items[1] if bound_item and len(bound_item.base_items) > 1 and isinstance(bound_item.base_items[1], Graphics.Graphic) else None

    def get_output(self, name: str) -> typing.Any:
        result = self._get_output(name)
        if result:
            if isinstance(result.bound_item, BoundList):
                return result.output_items
            elif result.bound_item:
                return result.bound_item.value
            else:
                return None
        return None

    def set_input_value(self, name: str, value: typing.Any) -> None:
        variable = self._get_variable(name)
        if variable:
            variable.value = value

    def get_input_value(self, name: str) -> typing.Any:
        variable = self._get_variable(name)
        assert variable
        with contextlib.closing(variable.bound_variable) as bound_variable:
            return bound_variable.value if variable and bound_variable else None

    def get_variable_input_items(self, name: str) -> typing.Set[Persistence.PersistentObject]:
        variable = self._get_variable(name)
        return set(variable.input_items) if variable else set()

    def _get_variable(self, name: str) -> typing.Optional[ComputationVariable]:
        for variable in self.variables:
            if variable.name == name:
                return variable
        return None

    def _get_output(self, name: str) -> typing.Optional[ComputationOutput]:
        for result in self.results:
            if result.name == name:
                return result
        return None

    def _has_variable(self, name: str) -> bool:
        variable = self._get_variable(name)
        return variable is not None

    def _clear_referenced_object(self, name: str) -> None:
        result = self._get_output(name)
        if result:
            self.remove_item("results", result)
            self.computation_mutated_event.fire()
            self.needs_update = True

    def update_script(self) -> None:
        # only an old built-in runs as a script, so only it saves one. an earlier version computes a mapped sum or average
        # with its own code and fails on a saved script.
        if (computation_processor := self.computation_processor) and computation_processor.old_built_in:
            if expression := computation_processor.expression:
                src_names = [processing_description_source.name for processing_description_source in computation_processor.sources]
                script = xdata_expression(expression)
                script = script.format(**dict(zip(src_names, src_names)))
                self._get_persistent_property("original_expression").value = script

    @property
    def computation_processor(self) -> ComputationProcessor | None:
        processing_id = self.processing_id
        return ComputationProcessor._processors.get(processing_id) if processing_id else None

    def get_computation_metadata(self, name: str) -> typing.Optional[Persistence.PersistentDictType]:
        # return the computation description for the output data item with name
        # the intention of the computation metadata is to describe the computation performed to produce this data
        # item result.

        def make_data_item_description(data_item: DataItem.DataItem) -> PersistentDictType:
            # note: the data item description intentionally does not copy metadata. this is to avoid performance
            # issues with recursively including metadata. ideally the sum of all metadata stays small (< 32k).
            item_d = dict[str, typing.Any]()
            item_d["type"] = "data-item"
            item_d["uuid"] = str(data_item.uuid)
            if data_item.data_shape:
                item_d["shape"] = data_item.data_shape
            if data_item.data_dtype:
                item_d["data_type"] = numpy.dtype(data_item.data_dtype).name
            if data_item.data_metadata:
                data_descriptor_d = dict[str, typing.Any]()
                data_descriptor = data_item.data_metadata.data_descriptor
                if data_descriptor.is_sequence:
                    data_descriptor_d["is_sequence"] = data_descriptor.is_sequence
                if data_descriptor.collection_dimension_count:
                    data_descriptor_d["collection_dimension_count"] = data_descriptor.collection_dimension_count
                if data_descriptor.datum_dimension_count:
                    data_descriptor_d["datum_dimension_count"] = data_descriptor.datum_dimension_count
                item_d["data_descriptor"] = data_descriptor_d
            if data_item.title:
                item_d["title"] = data_item.title
            if "computation" in data_item.metadata:
                item_d["computation"] = data_item.metadata["computation"]
            return item_d

        def make_display_data_channel_description(display_data_channel: DisplayItem.DisplayDataChannel) -> PersistentDictType:
            display_data_channel_d = dict[str, typing.Any]()
            display_data_channel_d["uuid"] = str(display_data_channel.uuid)
            if display_data_channel.sequence_index:
                display_data_channel_d["sequence_index"] = display_data_channel.sequence_index
            if any(display_data_channel.collection_index):
                display_data_channel_d["collection_index"] = display_data_channel.collection_index
            if display_data_channel.slice_center:
                display_data_channel_d["slice_center"] = display_data_channel.slice_center
            display_data_channel_d["data_item_uuid"] = display_data_channel.data_item_reference
            return display_data_channel_d

        def make_data_structure_description(data_structure: DataStructure.DataStructure) -> PersistentDictType:
            data_structure_d = dict[str, typing.Any]()
            data_structure_d["uuid"] = str(data_structure.uuid)
            if data_structure.structure_type:
                data_structure_d["structure_type"] = data_structure.structure_type
            if data_structure_properties_d := data_structure.write_to_dict().get("properties", None):
                data_structure_d["properties"] = data_structure_properties_d
            return data_structure_d

        def make_point_description(p: Geometry.FloatPoint) -> PersistentDictType:
            point_d = dict[str, typing.Any]()
            point_d["x"] = p.x
            point_d["y"] = p.y
            return point_d

        def make_size_description(size: Geometry.FloatSize) -> PersistentDictType:
            size_d = dict[str, typing.Any]()
            size_d["width"] = size.width
            size_d["height"] = size.height
            return size_d

        def make_rect_description(rect: Geometry.FloatRect) -> PersistentDictType:
            rect_d = dict[str, typing.Any]()
            rect_d["top-left"] = make_point_description(rect.top_left)
            rect_d["size"] = make_size_description(rect.size)
            return rect_d

        def make_graphic_description(graphic: Graphics.Graphic) -> PersistentDictType:
            graphic_d = dict[str, typing.Any]()
            graphic_d["uuid"] = str(graphic.uuid)
            graphic_d["graphic_type"] = graphic.type
            if graphic.graphic_id:
                graphic_d["graphic_id"] = graphic.graphic_id
            if isinstance(graphic, Graphics.RectangleTypeGraphic):
                graphic_d["bounds"] = make_rect_description(graphic.bounds)
                graphic_d["rotation"] = graphic.rotation
            if isinstance(graphic, Graphics.LineTypeGraphic):
                graphic_d["start"] = make_point_description(graphic.start)
                graphic_d["end"] = make_point_description(graphic.end)
            if isinstance(graphic, Graphics.LineProfileGraphic):
                graphic_d["width"] = graphic.width
            if isinstance(graphic, Graphics.PointTypeGraphic):
                graphic_d["position"] = make_point_description(graphic.position)
            if isinstance(graphic, Graphics.IntervalGraphic):
                graphic_d["interval"] = graphic.interval
            if isinstance(graphic, Graphics.ChannelGraphic):
                graphic_d["channel"] = graphic.position
            if isinstance(graphic, Graphics.SpotGraphic):
                graphic_d["bounds"] = make_rect_description(graphic.bounds)
                graphic_d["rotation"] = graphic.rotation
            if isinstance(graphic, Graphics.WedgeGraphic):
                graphic_d["angle_interval"] = graphic.angle_interval
            if isinstance(graphic, Graphics.RingGraphic):
                graphic_d["radius_1"] = graphic.radius_1
                graphic_d["radius_2"] = graphic.radius_2
                graphic_d["mode"] = graphic.mode
            if isinstance(graphic, Graphics.LatticeGraphic):
                graphic_d["u_pos"] = make_size_description(graphic.u_pos)
                graphic_d["v_pos"] = make_size_description(graphic.v_pos)
                # future change will make the cell be defined by an ellipse size and rotation
                graphic_d["size"] = make_size_description(Geometry.FloatSize(graphic.radius, graphic.radius))
                graphic_d["rotation"] = 0.0
            return graphic_d

        def make_object_description(object_type: str, variable_bound_item: BoundItemBase) -> PersistentDictType:
            parameter_d = dict[str, typing.Any]()
            parameter_d["object_type"] = object_type
            if isinstance(variable_bound_item, BoundData) and variable_bound_item._item:
                parameter_d["data-item"] = make_data_item_description(variable_bound_item._item)
            if isinstance(variable_bound_item,
                          BoundDisplayDataChannelBase) and variable_bound_item._display_data_channel:
                if variable_bound_item._display_data_channel:
                    parameter_d["display-data-channel"] = make_display_data_channel_description(
                        variable_bound_item._display_data_channel)
                if variable_bound_item._display_data_channel and variable_bound_item._display_data_channel.data_item:
                    parameter_d["data-item"] = make_data_item_description(
                        variable_bound_item._display_data_channel.data_item)
                if variable_bound_item._graphic:
                    parameter_d["graphic"] = make_graphic_description(variable_bound_item._graphic)
            if isinstance(variable_bound_item, BoundDataSource):
                if variable_bound_item._display_data_channel:
                    parameter_d["display-data-channel"] = make_display_data_channel_description(
                        variable_bound_item._display_data_channel)
                if variable_bound_item._display_data_channel and variable_bound_item._display_data_channel.data_item:
                    parameter_d["data-item"] = make_data_item_description(
                        variable_bound_item._display_data_channel.data_item)
                if variable_bound_item._graphic:
                    parameter_d["graphic"] = make_graphic_description(variable_bound_item._graphic)
            if isinstance(variable_bound_item, BoundDataItem) and variable_bound_item._data_item:
                parameter_d["data-item"] = make_data_item_description(variable_bound_item._data_item)
            if isinstance(variable_bound_item, BoundFilterLikeData):
                if variable_bound_item._display_data_channel:
                    parameter_d["display-data-channel"] = make_display_data_channel_description(
                        variable_bound_item._display_data_channel)
                if variable_bound_item._display_data_channel and variable_bound_item._display_data_channel.data_item:
                    parameter_d["data-item"] = make_data_item_description(
                        variable_bound_item._display_data_channel.data_item)
            if isinstance(variable_bound_item, BoundDataStructure):
                if variable_bound_item._data_structure:
                    parameter_d["data-structure"] = make_data_structure_description(variable_bound_item._data_structure)
                if variable_bound_item._property_name:
                    parameter_d["property-name"] = variable_bound_item._property_name
            if isinstance(variable_bound_item, BoundGraphic):
                if variable_bound_item._graphic:
                    parameter_d["graphic"] = make_graphic_description(variable_bound_item._graphic)
                if variable_bound_item._property_name:
                    parameter_d["property-name"] = variable_bound_item._property_name
            return parameter_d

        class ComputationRecordObject:
            def __init__(self, object_type: str, bound_item: BoundItemBase) -> None:
                self.object_type = object_type
                self.bound_item = bound_item

            def to_dict(self) -> dict[str, typing.Any]:
                return make_object_description(self.object_type, self.bound_item)

        class ComputationRecordParameter:
            def __init__(self, name: str) -> None:
                self.name = name

            def to_dict(self) -> dict[str, typing.Any]:
                raise NotImplementedError()

        class ComputationRecordValueParameter(ComputationRecordParameter):
            def __init__(self, name: str, value_type: ComputationVariableType, value: typing.Any) -> None:
                super().__init__(name)
                self.value = value
                self.value_type = value_type

            def to_dict(self) -> dict[str, typing.Any]:
                return {
                    "parameter_type": "value",
                    "name": self.name,
                    "value_type": _map_variable_type_to_identifier[self.value_type],
                    "value": self.value
                }

        class ComputationRecordObjectParameter(ComputationRecordParameter):
            def __init__(self, name: str, computation_object: ComputationRecordObject) -> None:
                super().__init__(name)
                self.computation_object = computation_object

            def to_dict(self) -> dict[str, typing.Any]:
                return {
                    "parameter_type": "object",
                    "name": self.name,
                    "object": self.computation_object.to_dict()
                }

        class ComputationRecordListParameter(ComputationRecordParameter):
            def __init__(self, name: str, list_objects: typing.Sequence[ComputationRecordObject]) -> None:
                super().__init__(name)
                self.list_objects = list_objects

            def to_dict(self) -> dict[str, typing.Any]:
                return {
                    "parameter_type": "list",
                    "name": self.name,
                    "objects": [o.to_dict() for o in self.list_objects]
                }

        class ComputationRecord:
            def __init__(self, computation_id: str | None, computation_uuid: uuid.UUID, computation_title: str | None, output_name: str | None, parameters: typing.Sequence[ComputationRecordParameter]) -> None:
                self.computation_id = computation_id
                self.computation_uuid = computation_uuid
                self.computation_title = computation_title
                self.output_name = output_name
                self.computation_parameters = list(parameters)

            def to_dict(self) -> dict[str, typing.Any]:
                d = dict[str, typing.Any]()
                if self.computation_id:
                    d["computation_id"] = self.computation_id
                d["computation_uuid"] = str(self.computation_uuid)
                if self.computation_title:
                    d["computation_title"] = self.computation_title
                if self.output_name:
                    d["output_name"] = self.output_name
                d["parameters"] = [parameter.to_dict() for parameter in self.computation_parameters]
                return d

        result = self._get_output(name)
        if result:
            for output_item in result.output_items:
                if isinstance(output_item, DataItem.DataItem):
                    computation_parameters = list[ComputationRecordParameter]()
                    for variable in self.variables:
                        variable_specifier = variable.specifier
                        variable_bound_item = variable.bound_item
                        if variable_specifier and variable_bound_item:
                            if isinstance(variable_bound_item, BoundList):
                                list_items = list[ComputationRecordObject]()
                                bounds_items = variable_bound_item.get_items()
                                specifiers = variable.object_specifiers
                                if len(bounds_items) == len(specifiers):
                                    for bound_item, specifier in zip(bounds_items, specifiers):
                                        if bound_item and specifier:
                                            list_items.append(ComputationRecordObject(specifier.entity_type.entity_id, bound_item))
                                computation_parameters.append(ComputationRecordListParameter(variable.name, list_items))
                            else:
                                computation_parameters.append(ComputationRecordObjectParameter(variable.name, ComputationRecordObject(variable_specifier.entity_type.entity_id, variable_bound_item)))
                        elif variable.value_type:
                            computation_parameters.append(ComputationRecordValueParameter(variable.name, variable.value_type, variable.value))
                        # a window's record holds the mapping that an earlier version records, directly after the source.
                        if variable.name == "src" and self.processing_id in Model.window_processing_ids:
                            if (mapping := Model.get_mapping_for_input_operation(variable.input_operation.operation_id)) is not None:
                                computation_parameters.append(ComputationRecordValueParameter("mapping", ComputationVariableType.STRING, mapping))
                    # the record has the processing id of an earlier version, so it is the same whichever version computed.
                    processing_id = self.processing_id
                    computation_id = Model.reverse_processing_id_update_map.get(processing_id, processing_id) if processing_id else None
                    computation_record = ComputationRecord(computation_id, self.uuid, self.label, result.name, computation_parameters)
                    return computation_record.to_dict()
        return None

    def get_source_metadata(self) -> typing.Optional[Persistence.PersistentDictType]:
        # return the metadata of the first source data item, if it exists
        # the intention of the source metadata is to have a copy of any metadata that helps describe the origin
        # of the data, typically an acquisition.
        for variable in self.variables:
            variable_bound_item = variable.bound_item
            base_items = variable_bound_item.base_items if variable_bound_item else list()
            if base_items and isinstance(base_items[0], DataItem.DataItem):
                data_item = base_items[0]
                metadata = data_item.metadata
                if "source_metadata" in metadata:
                    metadata = metadata["source_metadata"]
                copy_keys = ("hardware_source", "instrument", "scan")
                data_item_d = dict[str, typing.Any]()
                for key in copy_keys:
                    if key in metadata:
                        data_item_d[key] = metadata[key]
                return data_item_d
        return None


class ComputationCanceledException(Exception):
    def __init__(self) -> None:
        super().__init__("Computation Canceled Exception")


class ComputationParameter:
    """Wrap one computation input value together with its input operation metadata."""
    def __init__(self, value: typing.Any, input_operation: ComputationInputOperation | None = None) -> None:
        self.__value = value
        self.__input_operation = input_operation or ComputationInputOperation()

    def __repr__(self) -> str:
        return f"ComputationParameter(value={self.__value}, input_operation={self.__input_operation})"

    @property
    def value(self) -> typing.Any:
        return self.__value

    @property
    def input_operation(self) -> ComputationInputOperation:
        return self.__input_operation

    def normalized_value(self) -> typing.Any:
        value = self.__value
        if isinstance(value, DataAndMetadata.DataAndMetadata):
            return annotated_array.from_data_and_metadata(value, collapse_scalar_axis_groups=True)
        if isinstance(value, DataAndMetadata.ScalarAndMetadata):
            return value
        if numpy.isscalar(value):
            return value.item() if hasattr(value, "item") else value
        return value

    def get_bool(self) -> bool:
        value = self.__value
        if isinstance(value, bool):
            return value
        raise TypeError(f"Expected bool, got {type(value)}")

    def get_int(self) -> int:
        value = self.__value
        if isinstance(value, bool):
            raise TypeError("Expected int, got bool")
        if isinstance(value, int):
            return value
        raise TypeError(f"Expected int, got {type(value)}")

    def get_float(self) -> float:
        value = self.__value
        if isinstance(value, bool):
            raise TypeError("Expected float-compatible value, got bool")
        if isinstance(value, (int, float)):
            return float(value)
        raise TypeError(f"Expected float-compatible value, got {type(value)}")

    def get_str(self) -> str:
        value = self.__value
        if isinstance(value, str):
            return value
        raise TypeError(f"Expected str, got {type(value)}")

    def get_complex(self) -> complex:
        value = self.__value
        if isinstance(value, bool):
            raise TypeError("Expected complex-compatible value, got bool")
        if isinstance(value, (int, float, complex)):
            return complex(value)
        raise TypeError(f"Expected complex-compatible value, got {type(value)}")

    def get_scalar_and_metadata(self) -> DataAndMetadata.ScalarAndMetadata:
        value = self.__value
        if isinstance(value, DataAndMetadata.ScalarAndMetadata):
            return value
        if numpy.isscalar(value):
            scalar_value = value.item() if hasattr(value, "item") else value
            return DataAndMetadata.ScalarAndMetadata.from_value(typing.cast(DataAndMetadata._ScalarDataType, scalar_value))
        raise TypeError(f"Expected ScalarAndMetadata or scalar-compatible value, got {type(value)}")

    def get_annotated_array(self) -> annotated_array.AnnotatedArray:
        value = self.__value
        if isinstance(value, annotated_array.AnnotatedArray):
            return value
        if isinstance(value, DataAndMetadata.DataAndMetadata):
            return annotated_array.from_data_and_metadata(value)
        raise TypeError(f"Expected AnnotatedArray, got {type(value)}")

    def get_region(self) -> Graphics.RegionBase:
        value = self.__value
        if isinstance(value, Graphics.RegionBase):
            return value
        raise TypeError(f"Expected RegionBase, got {type(value)}")

    def get_list(self) -> typing.Sequence[typing.Any]:
        value = self.__value
        if isinstance(value, collections.abc.Sequence) and not isinstance(value, (str, bytes, bytearray)):
            return value
        raise TypeError(f"Expected list, got {type(value)}")

    def get_map(self) -> typing.Mapping[str, typing.Any]:
        value = self.__value
        if isinstance(value, collections.abc.Mapping):
            if not all(isinstance(k, str) for k in value.keys()):
                raise TypeError("Expected string-key mapping")
            return value
        raise TypeError(f"Expected map, got {type(value)}")


class ComputationParameters:
    """Provide access to typed computation parameters.

    The computation parameters should be considered to be a snapshot of the parameters at the time of execution.
    Changes to the underlying computation parameters during execution may not be reflected in this object.

    Typed getters raise KeyError if the key is absent and no default was provided, and TypeError if the value is
    present but not compatible with the requested type.
    """
    def __init__(self, parameter_map: typing.Mapping[str, ComputationParameter]) -> None:
        self.__parameter_map = parameter_map

    @property
    def parameter_map(self) -> typing.Mapping[str, ComputationParameter]:
        return self.__parameter_map

    @property
    def parameter_value_map(self) -> typing.Mapping[str, typing.Any]:
        return {k: v.value for k, v in self.__parameter_map.items()}

    def get_bool(self, key: str, default: bool | None = None) -> bool:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            if default is not None:
                return default
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_bool()

    def get_int(self, key: str, default: int | None = None) -> int:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            if default is not None:
                return default
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_int()

    def get_float(self, key: str, default: float | None = None) -> float:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            if default is not None:
                return default
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_float()

    def get_str(self, key: str, default: str | None = None) -> str:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            if default is not None:
                return default
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_str()

    def get_complex(self, key: str, default: complex | None = None) -> complex:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            if default is not None:
                return default
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_complex()

    def get_scalar_and_metadata(self, key: str, default: typing.Any = None) -> DataAndMetadata.ScalarAndMetadata:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            if default is not None:
                return ComputationParameter(default).get_scalar_and_metadata()
            else:
                raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_scalar_and_metadata()

    def get_annotated_array(self, key: str) -> annotated_array.AnnotatedArray:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_annotated_array()

    def get_region(self, key: str) -> Graphics.RegionBase:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_region()

    def get_list(self, key: str) -> typing.Sequence[typing.Any]:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_list()

    def get_map(self, key: str) -> typing.Mapping[str, typing.Any]:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter.get_map()

    def get_parameter(self, key: str) -> ComputationParameter:
        computation_parameter = self.__parameter_map.get(key)
        if computation_parameter is None:
            raise KeyError(f"Parameter '{key}' not found")
        return computation_parameter

    def get_data_source(self, key: str) -> Facade.DataSource | None:
        computation_parameter = self.__parameter_map.get(key, None)
        return typing.cast("Facade.DataSource | None", computation_parameter.value) if computation_parameter else None

    def get_input_operation(self, key: str) -> ComputationInputOperation:
        computation_parameter = self.__parameter_map.get(key, None)
        return computation_parameter.input_operation if computation_parameter else ComputationInputOperation()

    def normalized_parameters(self) -> ComputationParameters:
        packed_parameter_map = dict[str, ComputationParameter]()
        for key, computation_parameter in self.__parameter_map.items():
            packed_parameter_map[key] = ComputationParameter(
                computation_parameter.normalized_value(),
                computation_parameter.input_operation,
            )
        return ComputationParameters(packed_parameter_map)


class ComputationExecutorContext:
    """Provide utility context for executing computations.

    The context includes access to parameters, a synchronization method, and a progress updater.

    The context does not allow access to the underlying computation is not accessible during execution.

    The sync_execution method should  be called continuously to allow cancellation, scheduling, and pausing. This
    method will raise ComputationCanceledException if the computation execution is cancelled.

    The progress property should be called continuously to update progress of the computation if the computation
    takes more than a few seconds.
    """
    def __init__(self, computation: Computation, computation_parameters: ComputationParameters) -> None:
        self.__computation = computation
        self.__parameters = computation_parameters
        self.__is_canceled = False
        self.__computation_will_close_listener = self.__computation.about_to_close_event.listen(ReferenceCounting.weak_partial(ComputationExecutorContext.__handle_computation_will_close, self))
        self.__computation_stop_listener = self.__computation._stop_computation_event.listen(ReferenceCounting.weak_partial(ComputationExecutorContext.__handle_stop, self))

    def __handle_computation_will_close(self) -> None:
        self.__is_canceled = True

    def sync_execution(self) -> None:
        # executors should call this continuously to allow sync, scheduling, and pausing.
        if self.__is_canceled:
            raise ComputationCanceledException()

    def __handle_stop(self) -> None:
        self.__is_canceled = True

    @property
    def progress(self) -> float:
        return self.__computation.progress or 0.0

    @progress.setter
    def progress(self, value: float) -> None:
        # executors should call this continuously to update progress.
        self.__computation._set_progress(value)

    @property
    def parameters(self) -> ComputationParameters:
        # executors should access their parameters through this object
        return self.__parameters


class ComputationExecutor:

    def __init__(self, computation: Computation) -> None:
        self.__computation: Computation | None = computation
        self.__error_text: str | None = None
        self.__error_stack_trace = str()
        self.__duration: float = 0.0
        self.__timestamp = self.__computation.last_computed_timestamp
        self.__status = ComputationResultStatusEnum.PENDING
        self.__is_aborted = False
        self.__activity_lock = threading.RLock()
        self.__activity: typing.Optional[ComputationActivity] = ComputationActivity(computation)
        self.__activity.state = "computing"
        Activity.append_activity(self.__activity)

        def computation_deleted(computation_executor: ComputationExecutor) -> None:
            computation_executor.__computation = None

        # handle case where computation gets deleted during execute and execute has an error.
        self.__about_to_close_event_listener = self.__computation.about_to_close_event.listen(ReferenceCounting.weak_partial(computation_deleted, self))

    def close(self) -> None:
        self.__about_to_close_event_listener = typing.cast(typing.Any, None)
        if self.__activity:
            Activity.activity_finished(self.__activity)
            self.__activity = None

    def mark_initial_computation_complete(self) -> None:
        if self.__computation:
            self.__computation.is_initial_computation_complete.set()

    @property
    def computation(self) -> typing.Optional[Computation]:
        return self.__computation

    def _execute(self, context: ComputationExecutorContext) -> None: raise NotImplementedError()

    def _commit(self) -> None: raise NotImplementedError()

    def execute(self, context: ComputationExecutorContext) -> None:
        try:
            with Process.audit(f"execute.{self.__computation.processing_id if self.__computation else 'unknown'}"):
                start_time = time.perf_counter()
                self._execute(context)
                self.__status = ComputationResultStatusEnum.SUCCESS
                self.__duration = time.perf_counter() - start_time
                self.__timestamp = DateTime.utcnow()
        except ComputationCanceledException as e:
            self.__status = ComputationResultStatusEnum.CANCELLED
            self.__error_stack_trace = str()
            self.__error_text = None
            self.abort()
        except Exception as e:
            self.__status = ComputationResultStatusEnum.ERROR
            self.__duration = 0.0
            self.__error_stack_trace = "".join(traceback.format_exception(*sys.exc_info()))
            self.__error_text = str(e) or "Unable to evaluate script."  # a stack trace would be too much information right now

    def commit(self) -> None:
        if not self.__error_text and not self.__is_aborted:
            try:
                self._commit()
            finally:
                if self.__activity:
                    Activity.activity_finished(self.__activity)
                    self.__activity = None
        if self.__computation:
            self.__computation.update_status(self.__status, self.__error_text, self.__error_stack_trace, self.__timestamp, self.__duration)

    def abort(self) -> None:
        self.__is_aborted = True
        with self.__activity_lock:
            if self.__activity:
                Activity.activity_finished(self.__activity)
                self.__activity = None

    @property
    def error_text(self) -> str | None:
        return self.__error_text

    @error_text.setter
    def error_text(self, value: str | None) -> None:
        self.__error_text = value

    @property
    def error_stack_trace(self) -> str:
        return self.__error_stack_trace

    @property
    def duration(self) -> float:
        return self.__duration

    @property
    def timestamp(self) -> datetime.datetime | None:
        return self.__timestamp

    @property
    def status(self) -> ComputationResultStatusEnum:
        return self.__status

    @property
    def is_aborted(self) -> bool:
        return self.__is_aborted

    @property
    def _target_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        # used for testing only
        target_output = self.__computation.get_output("target") if self.__computation else None
        if isinstance(target_output, (DataSource, DataItem.DataItem)):
            return target_output.xdata
        return None


class ScriptExpressionComputationExecutor(ComputationExecutor):

    class DataItemTarget:
        def __init__(self) -> None:
            self.__xdata: typing.Optional[DataAndMetadata.DataAndMetadata] = None
            self.data_modified = datetime.datetime.min

        @property
        def xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
            return self.__xdata

        @xdata.setter
        def xdata(self, value: typing.Optional[DataAndMetadata._DataAndMetadataLike]) -> None:
            self.__xdata = DataAndMetadata.promote_ndarray(value) if value is not None else None
            self.data_modified = DateTime.utcnow()

        @property
        def data(self) -> DataAndMetadata._ImageDataType:
            return typing.cast(DataAndMetadata._ImageDataType, None)

        @data.setter
        def data(self, value: DataAndMetadata._ImageDataType) -> None:
            self.xdata = DataAndMetadata.new_data_and_metadata(value)

    def __init__(self, computation: Computation, api: typing.Any) -> None:
        super().__init__(computation)
        assert computation.expression
        expression = computation.expression
        data_item = typing.cast(typing.Optional[DataItem.DataItem], computation.get_output("target"))
        self.__api = api
        self.__expression = expression
        self.__data_item = data_item or DataItem.new_data_item(None)
        self.__xdata: typing.Optional[DataAndMetadata.DataAndMetadata] = None
        self.__data_item_created = False
        if not data_item:
            self.__data_item_created = True
        self.__data_item_target = ScriptExpressionComputationExecutor.DataItemTarget()
        self.__data_item_data_modified = self.__data_item.data_modified or datetime.datetime.min

    def close(self) -> None:
        if self.__data_item_created:
            self.__data_item.close()
            self.__data_item = typing.cast(typing.Any, None)
            self.__data_item_created = False
        super().close()

    def _execute(self, context: ComputationExecutorContext) -> None:
        assert self.__data_item_target is not None
        if self.__expression:
            code_lines = []
            exec_globals = dict(context.parameters.parameter_value_map)
            exec_globals["api"] = self.__api
            exec_globals["target"] = self.__data_item_target
            exec_locals = dict[str, typing.Any]()
            expression_lines = self.__expression.split("\n")
            code_lines.extend(expression_lines)
            code = "\n".join(code_lines)
            compiled = compile(code, "expr", "exec")
            # as with other parts of this application, this can be used to execute arbitrary code. we make the assumption
            # that the user is trusted.
            exec(compiled, exec_globals, exec_locals)

    def _commit(self) -> None:
        # commit the result item clones back into the document. this method is guaranteed to run at
        # periodic and shouldn't do anything too time-consuming.
        data_item_clone_data_modified = self.__data_item_target.data_modified or datetime.datetime.min
        with self.__data_item.data_item_changes(), self.__data_item.data_source_changes():
            # note: use data_modified, but Windows doesn't have high enough time resolution
            # on fast machines, so ensure that any data_modified timestamp is created using
            # DateTime.utcnow() / Schema.utcnow().
            if data_item_clone_data_modified > self.__data_item_data_modified:
                target_xdata = self.__data_item_target.xdata
                computation = self.computation
                if computation and target_xdata:
                    metadata = dict(target_xdata.metadata)
                    if (computation_d := computation.get_computation_metadata("target")):
                        metadata["computation"] = computation_d
                    if source_metadata_d := computation.get_source_metadata():
                        metadata["source_metadata"] = source_metadata_d
                    target_xdata._set_metadata(metadata)
                self.__data_item.set_xdata(target_xdata)
        if self.__data_item_created:
            self.__xdata = self.__data_item.xdata
            self.__data_item.close()
            self.__data_item = typing.cast(typing.Any, None)
            self.__data_item_created = False

    @property
    def _target_xdata(self) -> typing.Optional[DataAndMetadata.DataAndMetadata]:
        return self.__data_item.xdata if self.__data_item else self.__xdata


PersistentDictType = typing.Dict[str, typing.Any]


class ComputationProcessorRequirement(typing.Protocol):
    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool: ...
    def to_dict(self) -> dict[str, typing.Any]: ...


class ComputationProcessorRequirementDatumRank(ComputationProcessorRequirement):
    def __init__(self, values: typing.Sequence[int]) -> None:
        self.values = list(values)

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorRequirementDatumRank:
        return cls(d["values"])

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": "datum_rank",
            "values": self.values
        }

    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        return data_metadata.datum_dimension_count in self.values and data_metadata.collection_dimension_count == 0 and not data_metadata.is_sequence


class ComputationProcessorRequirementDatumCalibrations(ComputationProcessorRequirement):
    def __init__(self, requires_equal: bool) -> None:
        self.requires_equal = requires_equal

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorRequirementDatumCalibrations:
        requires_equal = d.get("units") == "equal"
        return cls(requires_equal)

    def to_dict(self) -> dict[str, typing.Any]:
        d = dict[str, typing.Any]()
        d["type"] = "datum_calibrations"
        if self.requires_equal:
            d["units"] = "equal"
        return d

    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        if self.requires_equal:
            if len(set([calibration.units for calibration in data_metadata.datum_dimensional_calibrations])) != 1:
                return False
        return True


class ComputationProcessorRequirementDimensionality(ComputationProcessorRequirement):
    def __init__(self, min_dimension: typing.Optional[int], max_dimension: typing.Optional[int]) -> None:
        self.min_dimension = min_dimension
        self.max_dimension = max_dimension

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorRequirementDimensionality:
        min_dimension = d.get("min")
        max_dimension = d.get("max")
        return cls(min_dimension, max_dimension)

    def to_dict(self) -> dict[str, typing.Any]:
        d = dict[str, typing.Any]()
        d["type"] = "dimensionality"
        if self.min_dimension is not None:
            d["min"] = self.min_dimension
        if self.max_dimension is not None:
            d["max"] = self.max_dimension
        return d

    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        dimensionality = len(data_metadata.dimensional_shape)
        if self.min_dimension is not None and dimensionality < self.min_dimension:
            return False
        if self.max_dimension is not None and dimensionality > self.max_dimension:
            return False
        return True


class ComputationProcessorRequirementIsRGBType(ComputationProcessorRequirement):
    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        return data_metadata.is_data_rgb_type

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": "is_rgb_type"
        }


class ComputationProcessorRequirementIsSequence(ComputationProcessorRequirement):
    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        return data_metadata.is_sequence

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": "is_sequence"
        }


class ComputationProcessorRequirementIsNavigable(ComputationProcessorRequirement):
    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        return data_metadata.is_sequence or data_metadata.is_collection

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": "is_navigable"
        }


class ComputationProcessorRequirementBooleanOperator(enum.Enum):
    NOT = "not"
    AND = "and"
    OR = "or"


class ComputationProcessorRequirementBoolean(ComputationProcessorRequirement):
    def __init__(self, operator: ComputationProcessorRequirementBooleanOperator, operands: typing.Sequence[ComputationProcessorRequirement]) -> None:
        self.operator = operator
        self.operands = list(operands)

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorRequirementBoolean:
        operator = ComputationProcessorRequirementBooleanOperator(d["operator"])
        operands = [create_computation_processor_requirement(operand) for operand in d["operands"]]
        return cls(operator, operands)

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": "bool",
            "operator": self.operator.value,
            "operands": [operand.to_dict() for operand in self.operands]
        }

    def is_data_metadata_valid(self, data_metadata: DataAndMetadata.DataMetadata) -> bool:
        operator = self.operator
        for operand in self.operands:
            requirement_satisfied = operand.is_data_metadata_valid(data_metadata)
            if operator == ComputationProcessorRequirementBooleanOperator.NOT:
                return not requirement_satisfied
            if operator == ComputationProcessorRequirementBooleanOperator.AND and not requirement_satisfied:
                return False
            if operator == ComputationProcessorRequirementBooleanOperator.OR and requirement_satisfied:
                return True
        else:
            if operator == ComputationProcessorRequirementBooleanOperator.OR:
                return False
        return True


def create_computation_processor_requirement(d: PersistentDictType) -> ComputationProcessorRequirement:
    requirement_type = d.get("type", None)
    if requirement_type == "datum_rank":
        return ComputationProcessorRequirementDatumRank.from_dict(d)
    if requirement_type == "datum_calibrations":
        return ComputationProcessorRequirementDatumCalibrations.from_dict(d)
    if requirement_type == "dimensionality":
        return ComputationProcessorRequirementDimensionality.from_dict(d)
    if requirement_type == "is_rgb_type":
        return ComputationProcessorRequirementIsRGBType()
    if requirement_type == "is_sequence":
        return ComputationProcessorRequirementIsSequence()
    if requirement_type == "is_navigable":
        return ComputationProcessorRequirementIsNavigable()
    if requirement_type == "bool":
        return ComputationProcessorRequirementBoolean.from_dict(d)
    raise ValueError(f"Unknown requirement type: {requirement_type}")


class ComputationProcsesorRegionTypeEnum(enum.Enum):
    POINT = "point"
    LINE = "line"
    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    SPOT = "spot"
    INTERVAL = "interval"
    CHANNEL = "channel"


class ComputationProcessorRegion:
    def __init__(self, region_type: ComputationProcsesorRegionTypeEnum, params: typing.Mapping[str, typing.Any], name: str) -> None:
        self.region_type = region_type
        self.params = dict(params)
        self.name = name

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorRegion:
        region_type = ComputationProcsesorRegionTypeEnum(d["type"])
        params = d.get("params", dict())
        name = d["name"]
        return cls(region_type, params, name)

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": self.region_type.value,
            "params": self.params,
            "name": self.name
        }


class ComputationProcessorInputType(enum.Enum):
    DATA = "data"
    VALUE = "value"
    LIST = "list"
    MAP = "map"


class ComputationProcessorInput:
    def __init__(self, input_type: ComputationProcessorInputType, name: str, label: str | None) -> None:
        self.input_type = input_type
        self.name = name
        self.label = label

    def to_dict(self) -> dict[str, typing.Any]:
        raise NotImplementedError()

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorInput:
        input_type = d["type"]
        match input_type:
            case ComputationProcessorInputType.DATA.value:
                return ComputationProcessorDataInput.from_dict(d)
            case ComputationProcessorInputType.VALUE.value:
                return ComputationProcessorValueInput.from_dict(d)
            case ComputationProcessorInputType.LIST.value:
                return ComputationProcessorListInput.from_dict(d)
            case ComputationProcessorInputType.MAP.value:
                return ComputationProcessorMapInput.from_dict(d)
            case _:
                raise NotImplementedError(f"{input_type} is not a supported input type")


class ComputationProcessorDataInput(ComputationProcessorInput):
    def __init__(self, name: str, label: str | None, data_type: str | None, requirements: typing.Sequence[ComputationProcessorRequirement], regions: typing.Sequence[ComputationProcessorRegion], is_croppable: bool) -> None:
        super().__init__(ComputationProcessorInputType.DATA, name, label)
        self.data_type = data_type
        self.requirements = list(requirements)
        self.regions = list(regions)
        self.is_croppable = is_croppable

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorDataInput:
        name = d["name"]
        label = d.get("label", None)
        data_type = d.get("data_type", None)
        requirements = [create_computation_processor_requirement(requirement_d) for requirement_d in d.get("requirements", list())]
        regions = [ComputationProcessorRegion.from_dict(region_d) for region_d in d.get("regions", list())]
        is_croppable = d.get("croppable", False)
        return cls(name, label, data_type, requirements, regions, is_croppable)

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "type": self.input_type.value,
            "name": self.name,
            "label": self.label,
            "data_type": self.data_type,
            "requirements": [requirement.to_dict() for requirement in self.requirements],
            "regions": [region.to_dict() for region in self.regions],
            "croppable": self.is_croppable
        }

    def needs_update_for_event(self, event_type: BoundDataEventType) -> bool:
        """Determine if the source needs to be updated for the given event type."""
        match self.data_type, self.is_croppable:
            case ("xdata" | "cropped_xdata"), False:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.DATA)
            case ("xdata" | "cropped_xdata"), True:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.DATA, BoundDataEventType.CROP_REGION)
            case ("element_xdata" | "display_xdata" | "cropped_display_xdata" | "transformed_xdata" | "cropped_transformed_xdata" | "display_rgba"), False:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.DISPLAY_DATA)
            case ("element_xdata" | "display_xdata" | "cropped_display_xdata" | "transformed_xdata" | "cropped_transformed_xdata" | "display_rgba"), True:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.DISPLAY_DATA, BoundDataEventType.CROP_REGION)
            case "filter_xdata", False:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.FILTER, BoundDataEventType.DATA)
            case "filter_xdata", True:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.FILTER, BoundDataEventType.DATA, BoundDataEventType.CROP_REGION)
            case "filtered_xdata", False:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.FILTER, BoundDataEventType.DATA)
            case "filtered_xdata", True:
                return event_type in (BoundDataEventType.UNSPECIFIED, BoundDataEventType.FILTER, BoundDataEventType.DATA, BoundDataEventType.CROP_REGION)
            case _:
                return True


class ComputationProcessorVariableType(enum.Enum):
    BOOLEAN = "boolean"
    INTEGER = "integer"
    REAL = "real"
    COMPLEX = "complex"
    STRING = "string"
    REGION_2D = "region-2d"
    REGION_1D = "region-1d"
    REGION_POINT = "region-point"
    REGION_RECTANGLE = "region-rectangle"
    REGION_ELLIPSE = "region-ellipse"
    REGION_LINE = "region-line"
    REGION_INTERVAL = "region-interval"
    REGION_CHANNEL = "region-channel"
    DATA_STRUCTURE = "data-structure"

    @classmethod
    def from_str(cls, value: str) -> ComputationProcessorVariableType | None:
        try:
            return cls(value)
        except ValueError:
            return None


class ComputationProcessorValueInput(ComputationProcessorInput):
    def __init__(self, param_type: ComputationProcessorVariableType, name: str, label: str | None = None, value: typing.Any = None, value_default: typing.Any | None = None, value_min: typing.Any | None = None, value_max: typing.Any | None = None, control_type: str | None = None) -> None:
        super().__init__(ComputationProcessorInputType.VALUE, name, label)
        self.param_type = param_type
        self.value = value
        self.value_default = value_default
        self.value_min = value_min
        self.value_max = value_max
        self.control_type = control_type

    @property
    def variable_type(self) -> ComputationVariableType:
        match self.param_type:
            case ComputationProcessorVariableType.BOOLEAN:
                return ComputationVariableType.BOOLEAN
            case ComputationProcessorVariableType.INTEGER:
                return ComputationVariableType.INTEGRAL
            case ComputationProcessorVariableType.REAL:
                return ComputationVariableType.REAL
            case ComputationProcessorVariableType.COMPLEX:
                return ComputationVariableType.COMPLEX
            case ComputationProcessorVariableType.STRING:
                return ComputationVariableType.STRING
            case ComputationProcessorVariableType.REGION_2D:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_1D:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_POINT:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_RECTANGLE:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_ELLIPSE:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_LINE:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_INTERVAL:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.REGION_CHANNEL:
                return ComputationVariableType.GRAPHIC
            case ComputationProcessorVariableType.DATA_STRUCTURE:
                return ComputationVariableType.STRUCTURE

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorValueInput:
        param_type = ComputationProcessorVariableType(d["value_type"])
        name = d["name"]
        label = d.get("label", None)
        value = d.get("value", None)
        value_default = d.get("value_default", None)
        value_min = d.get("value_min", None)
        value_max = d.get("value_max", None)
        control_type = d.get("control_type", None)
        return cls(param_type, name, label, value, value_default, value_min, value_max, control_type)

    def to_dict(self) -> dict[str, typing.Any]:
        d = {
            "type": self.input_type.value,
            "value_type": self.param_type.value,
            "name": self.name
        }
        if self.value is not None:
            d["value"] = self.value
        if self.label:
            d["label"] = self.label
        if self.value_default is not None:
            d["value_default"] = self.value_default
        if self.value_min is not None:
            d["value_min"] = self.value_min
        if self.value_max is not None:
            d["value_max"] = self.value_max
        if self.control_type:
            d["control_type"] = self.control_type
        return d


class ComputationProcessorListInput(ComputationProcessorInput):
    def __init__(self, name: str, label: str | None, items: typing.Sequence[ComputationProcessorInput]) -> None:
        super().__init__(ComputationProcessorInputType.LIST, name, label)
        self.items = tuple(items)

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorListInput:
        name = d["name"]
        label = d.get("label", None)
        item_d_list = d.get("items", list())
        return cls(name, label, tuple(ComputationProcessorInput.from_dict(item_d) for item_d in item_d_list))

    def to_dict(self) -> dict[str, typing.Any]:
        d = {
            "type": self.input_type.value,
            "name": self.name,
            "items": [item.to_dict() for item in self.items]
        }
        if self.label:
            d["label"] = self.label
        return d


class ComputationProcessorMapInput(ComputationProcessorInput):
    def __init__(self, name: str, label: str | None, item_map: typing.Mapping[str, ComputationProcessorInput]) -> None:
        super().__init__(ComputationProcessorInputType.MAP, name, label)
        self.item_map = dict(item_map)

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorMapInput:
        name = d["name"]
        label = d.get("label", None)
        item_d_map = d.get("item_map", dict())
        return cls(name, label, {key: ComputationProcessorInput.from_dict(item_d) for key, item_d in item_d_map.items()})

    def to_dict(self) -> dict[str, typing.Any]:
        d = {
            "type": self.input_type.value,
            "name": self.name,
            "item_map": {key: item.to_dict() for key, item in self.item_map.items()}
        }
        if self.label:
            d["label"] = self.label
        return d


class ComputationProcessorOutput:
    def __init__(self, name: str, label: str | None, data_type: str) -> None:
        self.name = name
        self.label = label
        self.data_type = data_type

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessorOutput:
        name = d["name"]
        label = d.get("label", None)
        data_type = d.get("data_type", "xdata")
        return cls(name, label, data_type)

    def to_dict(self) -> dict[str, typing.Any]:
        d = {"name": self.name, "data_type": self.data_type}
        if self.label:
            d["label"] = self.label
        return d


class ComputationProcessor:
    _processors: typing.ClassVar[dict[str, ComputationProcessor]] = dict()

    def __init__(
            self,
            expression: typing.Optional[str],
            title: typing.Optional[str],
            inputs: typing.Sequence[ComputationProcessorInput],
            attributes: typing.Mapping[str, typing.Any],
            out_regions: typing.Sequence[ComputationProcessorRegion],
            outputs: typing.Sequence[ComputationProcessorOutput]
    ) -> None:
        self.expression: typing.Optional[str] = expression
        self.title: typing.Optional[str] = title
        self.inputs = list(inputs)
        self.attributes = dict(attributes)
        self.out_regions = list(out_regions)
        self.outputs = list(outputs)
        self.old_built_in = False

    @staticmethod
    def _from_source(d: PersistentDictType) -> ComputationProcessorInput:
        # handle backward compatibility until all clients updated
        input_name = typing.cast(str, d["name"])
        input_label = typing.cast(str | None, d.get("label"))
        if input_name == "src" or "data_item" in input_name:
            return ComputationProcessorDataInput(input_name, input_label, "xdata", tuple(), tuple(), False)
        if "regions" in input_name:
            return ComputationProcessorListInput.from_dict(d)
        if "list" in input_name or "shifts" in input_name:
            return ComputationProcessorListInput.from_dict(d)
        if "graphic" in input_name or "region" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.REGION_2D, input_name, input_label)
        if "gamma" in input_name or "weight" in input_name or "rotation" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.REAL, input_name, input_label)
        if "index" in input_name or input_name.startswith("crop_bounds_") or "spacing" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.INTEGER, input_name, input_label)
        if "enabled" in input_name or "flip" in input_name or "show" in input_name or "crop_to_valid" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.BOOLEAN, input_name, input_label)
        if "str" in input_name or "axes_description" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.STRING, input_name, input_label)
        if "min" in input_name or "max" in input_name or "scale" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.REAL, input_name, input_label)
        if "vector" in input_name:
            return ComputationProcessorValueInput(ComputationProcessorVariableType.COMPLEX, input_name, input_label)
        # a name that matches no guess is read as a data input; a description with such sources only runs its script or class.
        return ComputationProcessorDataInput(input_name, input_label, "xdata", tuple(), tuple(), False)

    @classmethod
    def from_dict(cls, d: PersistentDictType) -> ComputationProcessor:
        expression = d.get("expression", None)
        title = d.get("title", None)
        inputs = [ComputationProcessorInput.from_dict(input_d) for input_d in d.get("inputs", list())]
        if not inputs:
            inputs = [cls._from_source(input_d) for input_d in d.get("sources", list())]
        attributes = d.get("attributes", dict())
        out_regions = [ComputationProcessorRegion.from_dict(region_d) for region_d in d.get("out_regions", list())]
        outputs = [ComputationProcessorOutput.from_dict(source_d) for source_d in d.get("outputs", list())]
        return cls(expression, title, inputs, attributes, out_regions, outputs)

    @classmethod
    def register(cls, processor_id: str, computation_processor: ComputationProcessor) -> None:
        assert processor_id not in ComputationProcessor._processors
        ComputationProcessor._processors[processor_id] = computation_processor

    @classmethod
    def unregister(cls, processor_id: str) -> None:
        del ComputationProcessor._processors[processor_id]

    @classmethod
    def get_processor(cls, processor_id: str) -> "ComputationProcessor | None":
        return cls._processors.get(processor_id)

    def to_dict(self) -> PersistentDictType:
        return {
            "expression": self.expression,
            "title": self.title,
            "inputs": [input.to_dict() for input in self.inputs],
            "attributes": dict(self.attributes),
            "out_regions": [region.to_dict() for region in self.out_regions],
            "outputs": [output.to_dict() for output in self.outputs]
        }

    @property
    def sources(self) -> typing.Sequence[ComputationProcessorDataInput]:
        return [input for input in self.inputs if isinstance(input, ComputationProcessorDataInput)]

    @property
    def parameters(self) -> typing.Sequence[ComputationProcessorValueInput]:
        return [input for input in self.inputs if isinstance(input, ComputationProcessorValueInput)]

    def needs_update_for_event(self, input_key: str, event_type: BoundDataEventType) -> bool:
        for source in self.sources:
            if source.name == input_key:
                return source.needs_update_for_event(event_type)
        return True

    def get_source(self, name: str) -> ComputationProcessorDataInput | None:
        for source in self.sources:
            if source.name == name:
                return source
        return None

    def get_parameter(self, name: str) -> ComputationProcessorValueInput | None:
        for parameter in self.parameters:
            if parameter.name == name:
                return parameter
        return None

    def get_output(self, name: str) -> ComputationProcessorOutput | None:
        for output in self.outputs:
            if output.name == name:
                return output
        return None

    def get_input_label(self, name: str) -> str | None:
        if source := self.get_source(name):
            if source_label := source.label:
                return source_label
        if parameter := self.get_parameter(name):
            if parameter_label := parameter.label:
                return parameter_label
        return None

    def get_output_label(self, name: str) -> str | None:
        if output := self.get_output(name):
            if output_label := output.label:
                return output_label
        return None


class VariantGroup:
    """A named, ordered set of interchangeable processing ids.

    See `Variant Groups` in the processing-operations design document: members fill
    the same pipeline role and are loosely compatible, so the authoring UI can offer
    them as alternatives for a computation, even though their parameter sets differ.
    Membership here is purely a UI/authoring classification; it has no effect on a
    computation's persisted state or execution semantics.
    """

    _groups: typing.ClassVar[dict[str, "VariantGroup"]] = dict()
    _group_by_processing_id: typing.ClassVar[dict[str, "VariantGroup"]] = dict()

    def __init__(self, group_id: str, title: str, processing_ids: typing.Sequence[str]) -> None:
        self.group_id = group_id
        self.title = title
        self.processing_ids = list(processing_ids)

    @classmethod
    def register(cls, variant_group: "VariantGroup") -> None:
        assert variant_group.group_id not in cls._groups
        cls._groups[variant_group.group_id] = variant_group
        for processing_id in variant_group.processing_ids:
            assert processing_id not in cls._group_by_processing_id
            cls._group_by_processing_id[processing_id] = variant_group

    @classmethod
    def unregister(cls, group_id: str) -> None:
        variant_group = cls._groups.pop(group_id)
        for processing_id in variant_group.processing_ids:
            cls._group_by_processing_id.pop(processing_id, None)

    @classmethod
    def group_for_processing_id(cls, processing_id: typing.Optional[str]) -> typing.Optional["VariantGroup"]:
        return cls._group_by_processing_id.get(processing_id) if processing_id else None


# the optional feature which lets new computations and the inspector use the executor path's input operations and iteration.
# it decides only what new computations are and what the inspector offers; a stored computation computes the same either way.
computation_executors_feature_id = "feature.computation_executors"

Feature.FeatureManager().add_feature(Feature.Feature(computation_executors_feature_id, _("Computation input operations and iteration over axis groups."), False))


# return whether the computation executors feature is enabled.
def is_computation_executors_feature_enabled() -> bool:
    return Feature.FeatureManager().is_feature_enabled(computation_executors_feature_id)


@dataclasses.dataclass
class IterationPlanResult:
    error_message: str | None
    axis_group_list: tuple[annotated_array.AxisGroup, ...] | None = None
    axis_index_selector_list_map: typing.Mapping[str, typing.Sequence[bool] | None] | None = None
    # for each axis group the iteration goes over, store whether it is the sequence, the collection, or the datum of its source.
    axis_group_roles: tuple[str, ...] = tuple()

    @property
    def iteration_shape_list(self) -> tuple[tuple[int, ...], ...]:
        """Return the iteration shape list, or an empty tuple if no axis groups are set."""
        if self.axis_group_list is None:
            return tuple()
        return tuple(axis_group.shape for axis_group in self.axis_group_list)

    @property
    def iteration_shape(self) -> tuple[int, ...]:
        """Return the flattened iteration shape, or an empty tuple if no axis groups are set."""
        if self.axis_group_list is None:
            return tuple()
        return tuple(axis.size for axis_group in self.axis_group_list for axis in axis_group.axes)

    @property
    def iteration_calibrations(self) -> tuple[Calibration.Calibration, ...]:
        """Return the flattened iteration calibrations, or an empty tuple if no axis groups are set."""
        if self.axis_group_list is None:
            return tuple()
        calibrations = list[Calibration.Calibration]()
        for axis_group in self.axis_group_list:
            for axis_index, _axis in enumerate(axis_group.axes):
                affine_calibration = axis_group.get_calibration(axis_index)
                calibration = Calibration.Calibration(offset=affine_calibration.offset, scale=affine_calibration.scale, units=affine_calibration.unit) if isinstance(affine_calibration, annotated_array.AffineCalibration) else Calibration.Calibration()
                calibrations.append(calibration)
        return tuple(calibrations)


def _axis_group_from_data_metadata(axis_set_data_metadata: DataAndMetadata.DataMetadata) -> annotated_array.AxisGroup:
    axes = list[annotated_array.Axis]()
    coordinate_calibrations = list[annotated_array.Calibration]()
    for i, size in enumerate(axis_set_data_metadata.data_shape):
        calibration = axis_set_data_metadata.dimensional_calibrations[i]
        affine_calibration = annotated_array.AffineCalibration(calibration.scale, calibration.offset, calibration.units)
        axes.append(annotated_array.Axis(str(i), size))
        coordinate_calibrations.append(affine_calibration)
    return annotated_array.AxisGroup(
        axes=tuple(axes),
        coordinate_calibrations={"calibrated": annotated_array.CoordinateCalibration(calibrations=tuple(coordinate_calibrations))},
        primary_calibration_key="calibrated",
    )


def _check_requirements(data_metadata: DataAndMetadata.DataMetadata, requirements: typing.Sequence[ComputationProcessorRequirement]) -> bool:
    for requirement in requirements:
        if not requirement.is_data_metadata_valid(data_metadata):
            return False
    return True


def _axis_selection_info(data_metadata: DataAndMetadata.DataMetadata, input_operation: ComputationInputOperation, requirements: typing.Sequence[ComputationProcessorRequirement]) -> tuple[typing.Sequence[annotated_array.AxisGroup], typing.Sequence[bool]] | None:
    axis_set_data_metadata_list = get_axis_set_data_metadata_list(data_metadata)
    data_source_axis_group_list = list[annotated_array.AxisGroup]()
    axis_index_selector_list = list()
    for axis_set_key, axis_set_data_metadata in axis_set_data_metadata_list.items():
        is_selected_axis_set = input_operation.axis_set_id == axis_set_key
        if not is_selected_axis_set:
            data_source_axis_group_list.append(_axis_group_from_data_metadata(axis_set_data_metadata))
        else:
            if not _check_requirements(axis_set_data_metadata, requirements):
                return None
        axis_index_selector_list.append(not is_selected_axis_set)
    return data_source_axis_group_list, axis_index_selector_list


def compute_iteration_plan(computation_processor: ComputationProcessor, parameters: ComputationParameters) -> IterationPlanResult:
    """Build a common iteration plan by applying each input operation and validating compatible reduced shapes."""

    # determine the overall iteration shape by getting the iteration shape for each source and ensuring that they
    # are compatible. if not, raise an error. the iteration shape is the shape excluding the axis set selection.
    # to support broadcasting, an iteration shape of a source is compatible with the overall iteration shape if
    # it matches the last dimensions of the overall iteration shape.

    axis_group_list = list[annotated_array.AxisGroup]()
    axis_group_roles = list[str]()
    axis_index_selector_list_map = dict[str, typing.Sequence[bool] | None]()

    for source in computation_processor.sources:
        source_axis_group_list = list[annotated_array.AxisGroup]()
        source_axis_group_roles = list[str]()
        data_source = parameters.get_data_source(source.name)
        input_operation = parameters.get_input_operation(source.name)
        if input_operation.is_display_operation:
            # handle the case of display axis set selection. the element xdata must meet requirements.
            element_xdata = data_source.element_xdata if data_source else None
            element_data_metadata = element_xdata.data_metadata if element_xdata else None
            if not element_data_metadata:
                return IterationPlanResult("Could not determine data shape for display axis set selection.")
            if not _check_requirements(element_data_metadata, source.requirements):
                return IterationPlanResult("Data does not meet computation requirements.")
        elif input_operation.axis_set_id:
            # handle the case of an explicit axis set selection with iteration of remaining axes.
            xdata = data_source.xdata if data_source else None
            data_metadata = xdata.data_metadata if xdata else None
            if not data_metadata:
                return IterationPlanResult("Could not determine data metadata for display axis set selection.")
            axis_selection_info = _axis_selection_info(data_metadata, input_operation, source.requirements)
            if axis_selection_info is None:
                return IterationPlanResult("Data does not meet computation requirements.")
            data_source_axis_group_list, axis_index_selector_list = axis_selection_info
            source_axis_group_list.extend(data_source_axis_group_list)
            source_axis_group_roles = [role for role, is_iterated in zip(get_axis_set_data_metadata_list(data_metadata).keys(), axis_index_selector_list) if is_iterated]
            axis_index_selector_list_map[source.name] = axis_index_selector_list
        else:
            # handle the case where the selected axis set is not specified.
            xdata = data_source.xdata if data_source else None
            data_metadata = xdata.data_metadata if xdata else None
            if not data_metadata:
                return IterationPlanResult("Could not determine data metadata for display axis set selection.")
            accepted = False
            # first check if entire data meets requirements.
            if _check_requirements(data_metadata, source.requirements):
                accepted = True
            # next check if iterable and if using the datum axis set works.
            if is_iterable(source, data_metadata):
                datum_input_operation = ComputationInputOperation.from_operation_id("axes:datum")
                axis_selection_info = _axis_selection_info(data_metadata, datum_input_operation, source.requirements)
                if axis_selection_info is not None:
                    data_source_axis_group_list, axis_index_selector_list = axis_selection_info
                    source_axis_group_list.extend(data_source_axis_group_list)
                    source_axis_group_roles = [role for role, is_iterated in zip(get_axis_set_data_metadata_list(data_metadata).keys(), axis_index_selector_list) if is_iterated]
                    axis_index_selector_list_map[source.name] = axis_index_selector_list
                    accepted = True
            # fail
            if not accepted:
                return IterationPlanResult("Data does not meet computation requirements.")
        # if no iteration shape is established, establish it first.
        if not axis_group_list:
            axis_group_list.extend(source_axis_group_list)
            axis_group_roles.extend(source_axis_group_roles)
        # if the source is longer, but otherwise matches, it becomes the new iteration shape
        if len(source_axis_group_list) > len(axis_group_list) and source_axis_group_list[-len(axis_group_list):] == axis_group_list:
            axis_group_list = source_axis_group_list
            axis_group_roles = source_axis_group_roles
        # if the source is shorter, but otherwise matches, it is compatible, and we keep the existing iteration shape
        elif len(axis_group_list) >= len(source_axis_group_list) and axis_group_list[-len(source_axis_group_list):] == source_axis_group_list:
            pass
        # otherwise, raise an exception as the iteration shapes are incompatible.
        else:
            return IterationPlanResult("Mismatched iteration shapes between sources.")

    return IterationPlanResult(None, tuple(axis_group_list), axis_index_selector_list_map, axis_group_roles=tuple(axis_group_roles))


_ProcessedScalarType: typing.TypeAlias = bool | int | float | complex | str
_ProcessedDataType: typing.TypeAlias = DataAndMetadata.DataAndMetadata | DataAndMetadata.ScalarAndMetadata | DataAndMetadata._ImageDataType | annotated_array.AnnotatedArray | _ProcessedScalarType | None
_ProcessedDataMapType: typing.TypeAlias = typing.Mapping[str, _ProcessedDataType]


def _build_component_parameters_for_iteration_index(computation_processor: ComputationProcessor,
                                                    parameters: ComputationParameters,
                                                    iteration_plan: IterationPlanResult,
                                                    index: tuple[int, ...],
                                                    filter_xdata_map: dict[str, DataAndMetadata.DataAndMetadata | None]) -> ComputationParameters:
    """Build computation parameters for one iteration index by slicing iterable sources and keeping other inputs unchanged."""
    component_parameter_d = dict[str, ComputationParameter]()
    assert iteration_plan.axis_index_selector_list_map is not None
    for source in computation_processor.sources:
        data_source = parameters.get_data_source(source.name)
        assert data_source is not None
        axis_index_selector_list = iteration_plan.axis_index_selector_list_map.get(source.name)
        if axis_index_selector_list:
            axis_set_data_metadata_list = get_axis_set_data_metadata_list(data_source.xdata.data_metadata) if data_source.xdata else dict()
            assert len(axis_index_selector_list) == len(axis_set_data_metadata_list)
            source_slice_list = list[slice | int]()
            indexes_index = 0
            for axis_index_selector, (_axis_set_key, axis_set_data_metadata) in zip(axis_index_selector_list, axis_set_data_metadata_list.items()):
                axis_set_rank = len(axis_set_data_metadata.data_shape)
                if axis_index_selector:
                    source_slice_list.extend(index[indexes_index:indexes_index + axis_set_rank])
                    indexes_index += axis_set_rank
                else:
                    source_slice_list.extend([slice(None)] * axis_set_rank)
            source_index = tuple(source_slice_list)
            source_xdata = data_source.xdata[source_index] if data_source.xdata else None
        elif not parameters.parameter_map[source.name].input_operation.is_display_operation:
            source_xdata = data_source.xdata
        else:
            source_xdata = data_source.element_xdata
        if source_xdata:
            if source.data_type == "xdata":
                if source.is_croppable:
                    source_xdata = data_source._data_source._crop_xdata(source_xdata)
            elif source.data_type == "filtered_xdata":
                filter_xdata = filter_xdata_map.get(source.name)
                if filter_xdata is None:
                    filter_xdata = data_source.filter_xdata
                    filter_xdata_map[source.name] = filter_xdata
                if filter_xdata:
                    if source_xdata.is_data_complex_type:
                        source_xdata = Core.function_fourier_mask(source_xdata, filter_xdata)
                    else:
                        source_xdata = filter_xdata * source_xdata
            else:
                raise ValueError(f"Unsupported source data type: {source.data_type}")
        if source_xdata:
            component_parameter_d[source.name] = ComputationParameter(source_xdata, ComputationInputOperation.from_operation_id("axes:datum"))
    for k, v in parameters.parameter_map.items():
        if k not in component_parameter_d:
            component_parameter_d[k] = v
    return ComputationParameters(component_parameter_d)


class _IteratedProcessingAccumulator:
    """Accumulate per-iteration outputs into final annotated arrays.

    Create once for an iteration plan, call `add_processed_data_map` for each iteration index
    in loop order, then read `annotated_array_map` after the loop completes.
    """
    def __init__(self, iteration_shape_list: tuple[tuple[int, ...], ...], iteration_shape: tuple[int, ...],
                 iteration_calibrations: tuple[Calibration.Calibration, ...]) -> None:
        self.__iteration_shape_list = iteration_shape_list
        self.__iteration_shape = iteration_shape
        self.__iteration_calibrations = iteration_calibrations
        self.__data_map = dict[str, DataAndMetadata._ImageDataType]()
        self.__annotated_array_map = dict[str, annotated_array.AnnotatedArray]()

    @property
    def annotated_array_map(self) -> dict[str, annotated_array.AnnotatedArray]:
        return self.__annotated_array_map

    @staticmethod
    def __to_affine_calibration(calibration: Calibration.Calibration | annotated_array.Calibration) -> annotated_array.AffineCalibration:
        if isinstance(calibration, annotated_array.AffineCalibration):
            return calibration
        if isinstance(calibration, Calibration.Calibration):
            return annotated_array.AffineCalibration(calibration.scale, calibration.offset, calibration.units)
        raise ValueError("Only affine calibrations are supported for iterated processing accumulation.")

    def __make_axis_group(self, shape: tuple[int, ...], calibrations: typing.Sequence[Calibration.Calibration]) -> annotated_array.AxisGroup:
        axes = tuple(annotated_array.Axis(str(i), size) for i, size in enumerate(shape))
        if calibrations:
            coordinate_calibration = annotated_array.CoordinateCalibration(tuple(self.__to_affine_calibration(calibration) for calibration in calibrations))
            return annotated_array.AxisGroup(
                axes=axes,
                coordinate_calibrations={"calibrated": coordinate_calibration},
                primary_calibration_key="calibrated"
            )
        return annotated_array.AxisGroup(axes=axes)

    def __make_iteration_axis_groups(self) -> tuple[annotated_array.AxisGroup, ...]:
        axis_groups = list[annotated_array.AxisGroup]()
        calibration_index = 0
        for shape in self.__iteration_shape_list:
            count = len(shape)
            axis_groups.append(self.__make_axis_group(shape, self.__iteration_calibrations[calibration_index:calibration_index + count]))
            calibration_index += count
        return tuple(axis_groups)

    def __make_result_metadata(self) -> annotated_array.ArrayMetadata:
        # the result is created now, in the local time zone, as the result of any other computation is.
        return annotated_array.ArrayMetadata()

    def __clone_datum_axis_group(self, array_data: annotated_array.AnnotatedArray) -> annotated_array.AxisGroup:
        datum_axis_group = array_data.descriptor.axis_groups[-1]
        if datum_axis_group.primary_calibration_key:
            coordinate_calibration = annotated_array.CoordinateCalibration(tuple(
                self.__to_affine_calibration(datum_axis_group.get_calibration(axis_index))
                for axis_index in range(datum_axis_group.rank)
            ))
            return annotated_array.AxisGroup(
                axes=datum_axis_group.axes,
                coordinate_system_id=datum_axis_group.coordinate_system_id,
                coordinate_calibrations={"calibrated": coordinate_calibration},
                primary_calibration_key="calibrated"
            )
        return annotated_array.AxisGroup(
            axes=datum_axis_group.axes,
            coordinate_system_id=datum_axis_group.coordinate_system_id,
        )

    def __make_intensity_calibrations(self, calibration: Calibration.Calibration | annotated_array.Calibration) -> annotated_array.CalibrationSet:
        return annotated_array.CalibrationSet.from_calibration(self.__to_affine_calibration(calibration), "calibrated")

    def __add_scalar_data(self, key: str, index: tuple[int, ...], scalar_data: DataAndMetadata.ScalarAndMetadata) -> None:
        """Add scalar data to the accumulator."""
        value = scalar_data.value
        if key not in self.__annotated_array_map:
            self.__data_map[key] = numpy.empty(self.__iteration_shape, dtype=numpy.asarray(value).dtype)
            axis_groups = self.__make_iteration_axis_groups() or (annotated_array.AxisGroup(),)
            descriptor = annotated_array.ArrayDescriptor(
                axis_groups=axis_groups,
                intensity_calibrations=self.__make_intensity_calibrations(scalar_data.calibration),
                value_type=annotated_array.infer_value_type(self.__data_map[key].dtype),
            )
            self.__annotated_array_map[key] = annotated_array.AnnotatedArray(self.__data_map[key], descriptor, self.__make_result_metadata())
        self.__data_map[key][index] = value

    def __add_array_data(self, key: str, index: tuple[int, ...], array_data: annotated_array.AnnotatedArray) -> None:
        """Add array data to the accumulator."""
        data = array_data.data
        data_dtype = data.dtype
        datum_axis_group = self.__clone_datum_axis_group(array_data)
        datum_dimension_shape = datum_axis_group.shape
        if key not in self.__annotated_array_map:
            self.__data_map[key] = numpy.empty(self.__iteration_shape + datum_dimension_shape, dtype=data_dtype)
            descriptor = annotated_array.ArrayDescriptor(
                axis_groups=self.__make_iteration_axis_groups() + (datum_axis_group,),
                intensity_calibrations=self.__make_intensity_calibrations(array_data.get_intensity_calibration()),
                value_type=array_data.descriptor.value_type,
            )
            self.__annotated_array_map[key] = annotated_array.AnnotatedArray(self.__data_map[key], descriptor, self.__make_result_metadata())
        self.__data_map[key][index] = data

    def add_processed_data_map(self, index: tuple[int, ...], output_keys: typing.Sequence[str], processed_data_map: _ProcessedDataMapType) -> None:
        for key, processed_data in processed_data_map.items():
            assert key in output_keys
            # Promote to AnnotatedArray for array data, keep as ScalarAndMetadata for scalars
            if isinstance(processed_data, annotated_array.AnnotatedArray):
                self.__add_array_data(key, index, processed_data)
            elif isinstance(processed_data, DataAndMetadata.DataAndMetadata):
                converted_annotated_array = annotated_array.from_data_and_metadata(processed_data)
                self.__add_array_data(key, index, converted_annotated_array)
            elif isinstance(processed_data, DataAndMetadata.ScalarAndMetadata):
                self.__add_scalar_data(key, index, processed_data)
            elif numpy.isscalar(processed_data):
                scalar_data = DataAndMetadata.ScalarAndMetadata.from_value(typing.cast(DataAndMetadata._ScalarDataType, processed_data))
                self.__add_scalar_data(key, index, scalar_data)
            elif hasattr(processed_data, "__array__"):
                array_data = annotated_array.from_data_and_metadata(DataAndMetadata.new_data_and_metadata(numpy.asarray(processed_data)))
                self.__add_array_data(key, index, array_data)
            # else: skip unsupported types


def _run_iterated_processing(computation_processor: ComputationProcessor,
                             parameters: ComputationParameters,
                             execution_context: ComputationExecutorContext,
                             process_fn: typing.Callable[[ComputationParameters], _ProcessedDataMapType],
                             filter_xdata_map: dict[str, DataAndMetadata.DataAndMetadata | None]) -> tuple[dict[str, annotated_array.AnnotatedArray], tuple[str, ...]]:
    """Run iterated processing across the computed iteration shape.

    Return the accumulated outputs, and the role of each iterated axis group in its source.
    """
    iteration_plan = compute_iteration_plan(computation_processor, parameters)
    if iteration_plan.error_message:
        raise ValueError(iteration_plan.error_message)
    output_keys = [output.name for output in computation_processor.outputs]
    iteration_shape_list = iteration_plan.iteration_shape_list
    iteration_shape = iteration_plan.iteration_shape
    iteration_calibrations = iteration_plan.iteration_calibrations
    accumulator = _IteratedProcessingAccumulator(iteration_shape_list, iteration_shape, iteration_calibrations)
    indexes = numpy.ndindex(iteration_shape)
    for i, index in enumerate(indexes):
        execution_context.sync_execution()
        component_parameters = _build_component_parameters_for_iteration_index(computation_processor, parameters, iteration_plan, index, filter_xdata_map)
        processed_data_map = process_fn(component_parameters)
        accumulator.add_processed_data_map(index, output_keys, processed_data_map)
        execution_context.progress = (i + 1) / numpy.prod(iteration_shape, dtype=numpy.int64)
        # don't starve other threads. 10us average sleep.
        if i % 100 == 0:
            time.sleep(0.001)
    return accumulator.annotated_array_map, iteration_plan.axis_group_roles


def _iterated_result_to_xdata(output_annotated_array: annotated_array.AnnotatedArray, axis_group_roles: typing.Sequence[str]) -> DataAndMetadata.DataAndMetadata:
    """Return an iterated result as data and metadata, keeping it a sequence when its source was a sequence.

    An iterated result is an annotated array, and its axis groups do not say which is the sequence, the collection, or the datum.
    Converting a result with two axis groups to data and metadata makes the first a collection and the second the datum. Without
    this function, applying a window to each spectrum of a sequence of spectra gives a collection of spectra rather than a
    sequence of spectra.

    axis_group_roles lists what each iterated axis group was in the source data: "sequence", "collection", or "datum". If the
    first is "sequence", the result is made a sequence: its first axis is the sequence, its last axis group is the datum, and
    any axis groups between them are the collection.
    """
    xdata = annotated_array.to_data_and_metadata(output_annotated_array)
    axis_groups = output_annotated_array.descriptor.axis_groups
    # this is needed only while the computation system produces data and metadata rather than annotated arrays.
    if axis_group_roles and axis_group_roles[0] == "sequence" and len(axis_groups) >= 2 and not xdata.is_sequence:
        collection_rank = sum(axis_group.rank for axis_group in axis_groups[1:-1])
        data_descriptor = DataAndMetadata.DataDescriptor(True, collection_rank, axis_groups[-1].rank)
        return DataAndMetadata.new_data_and_metadata(xdata.data, intensity_calibration=xdata.intensity_calibration,
                                                     dimensional_calibrations=xdata.dimensional_calibrations, metadata=xdata.metadata,
                                                     timestamp=xdata.timestamp, data_descriptor=data_descriptor,
                                                     timezone=xdata.timezone, timezone_offset=xdata.timezone_offset)
    return xdata


class ComputationProcessorExecutor:
    def __init__(self, computation: Facade.Computation, computation_processor: ComputationProcessor) -> None:
        self.__computation = computation
        self.__computation_processor = computation_processor
        self.__annotated_array_map = dict[str, annotated_array.AnnotatedArray]()
        self.__axis_group_roles = tuple[str, ...]()
        self.__filter_xdata_map = dict[str, DataAndMetadata.DataAndMetadata | None]()

    def __process(self, parameters: ComputationParameters) -> _ProcessedDataMapType:
        code_lines = [
            "import numpy",
            "import uuid",
            "from nion.data import xdata_1_0 as xd"
        ]
        exec_globals = dict(parameters.parameter_value_map)
        exec_locals = dict[str, typing.Any]()
        expression = self.__computation_processor.expression
        assert expression
        expression_lines = expression.split("\n")
        code_lines.extend(expression_lines)
        code = "\n".join(code_lines)
        compiled = compile(code, "expr", "exec")
        # as with other parts of this application, this can be used to execute arbitrary code. we make the assumption
        # that the user is trusted.
        exec(compiled, exec_globals, exec_locals)
        result = dict[str, _ProcessedDataType]()
        for output in self.__computation_processor.outputs:
            output_name = output.name
            if output_name in exec_locals:
                result[output_name] = exec_locals[output_name]
        return result

    def execute_task(self, execution_context: ComputationExecutorContext) -> None:
        self.__annotated_array_map, self.__axis_group_roles = _run_iterated_processing(
            self.__computation_processor,
            execution_context.parameters,
            execution_context,
            self.__process,
            self.__filter_xdata_map
        )

    def commit(self) -> None:
        # this is guaranteed to run on the main thread.
        for output in self.__computation_processor.outputs:
            key = output.name
            output_annotated_array = self.__annotated_array_map.get(key, None)
            if output_annotated_array:
                xdata = _iterated_result_to_xdata(output_annotated_array, self.__axis_group_roles)
                self.__computation.set_referenced_xdata(key, xdata)


class _ComputationAPIV1ExecutorHandler:
    def __init__(self, computation: Facade.Computation, executor: computation_api_v1_protocols.Executor, computation_processor: ComputationProcessor) -> None:
        self.__computation = computation
        self.__executor = executor
        self.__computation_processor = computation_processor
        self.__annotated_array_map = dict[str, annotated_array.AnnotatedArray]()
        self.__axis_group_roles = tuple[str, ...]()
        self.__filter_xdata_map = dict[str, DataAndMetadata.DataAndMetadata | None]()

    def __execute_component(self, component_parameters: ComputationParameters) -> _ProcessedDataMapType:
        packed = component_parameters.normalized_parameters()
        return self.__executor.execute(packed)

    def execute_task(self, context: ComputationExecutorContext) -> None:
        self.__annotated_array_map, self.__axis_group_roles = _run_iterated_processing(
            self.__computation_processor,
            context.parameters,
            context,
            self.__execute_component,
            self.__filter_xdata_map
        )

    def commit(self) -> None:
        for key, output_annotated_array in self.__annotated_array_map.items():
            xdata = _iterated_result_to_xdata(output_annotated_array, self.__axis_group_roles)
            self.__computation.set_referenced_xdata(key, xdata)


class RegisteredComputationExecutor(ComputationExecutor):
    def __init__(self, computation: Computation, api: typing.Any) -> None:
        super().__init__(computation)
        processing_id = computation.processing_id
        api_computation = api._new_api_object(computation)
        api_computation.api = api
        computation_processor = computation.computation_processor
        computation_api_v1_executor = _computation_api_v1_executors.get(processing_id, None) if processing_id else None
        self.__computation_handler: _ComputationAPIV1ExecutorHandler | ComputationProcessorExecutor | ComputationHandlerLike | ComputationTaskHandler | None = None
        if computation_api_v1_executor:
            if computation_processor:
                self.__computation_handler = _ComputationAPIV1ExecutorHandler(api_computation, computation_api_v1_executor, computation_processor)
            else:
                self.error_text = "Missing computation processor for computation_api.v1 executor (" + (processing_id or "unknown") + ")."
        elif computation_processor and computation_processor.expression:
            self.__computation_handler = ComputationProcessorExecutor(api_computation, computation_processor)
        else:
            compute_class = _computation_types.get(processing_id) if processing_id else None
            self.__computation_handler = compute_class(api_computation) if compute_class else None
        if not self.__computation_handler:
            self.error_text = "Missing computation (" + (processing_id or "unknown") + ")."

    def _execute(self, context: ComputationExecutorContext) -> None:
        if self.__computation_handler:
            execute_task_method = getattr(self.__computation_handler, "execute_task", None)
            execute_method = getattr(self.__computation_handler, "execute", None)
            if execute_task_method:
                execute_task_method(context)
            elif execute_method:
                execute_method(**context.parameters.parameter_value_map)

    def _commit(self) -> None:
        if self.__computation_handler:
            self.__computation_handler.commit()


class ComputationActivity(Activity.Activity):
    def __init__(self, computation: Computation) -> None:
        super().__init__("computation", computation.label or computation.processing_id or str())
        self.computation = computation
        self.__state = "pending"

    @property
    def state(self) -> str:
        return self.__state

    @state.setter
    def state(self, value: str) -> None:
        self.__state = value
        self.notify_property_changed("state")
        self.notify_property_changed("displayed_title")

    @property
    def displayed_title(self) -> str:
        return self.title + " (" + self.state + ")"


# for computations

class ComputationHandlerLike(typing.Protocol):
    # old style computation handler, still supported but new style with context is preferred.
    def execute(self, **kwargs: typing.Any) -> None: ...
    def commit(self) -> None: ...


class ComputationTaskHandler(typing.Protocol):
    # new style computation handler with context, preferred for new computations.
    def execute_task(self, context: ComputationExecutorContext) -> None: ...
    def commit(self) -> None: ...


# registered computation types
_computation_types: typing.Dict[str, typing.Callable[[_APIComputation], ComputationHandlerLike | ComputationTaskHandler]] = dict()
_computation_api_v1_executors: typing.Dict[str, computation_api_v1_protocols.Executor] = dict()


def register_computation_api_v1_executor(operation_id: str, executor: computation_api_v1_protocols.Executor) -> None:
    if not operation_id:
        raise ValueError("operation_id must not be empty")
    _computation_api_v1_executors[operation_id] = executor


def configure_computation_api_v1() -> None:
    computation_api_v1.configure(register_computation_api_v1_executor)

def register_computation_type(computation_type_id: str, compute_class: typing.Callable[[_APIComputation], ComputationHandlerLike | ComputationTaskHandler]) -> None:
    """Register a computation task handler.

    A computation task handler is used to execute a computation and commit the results to the model.

    The compute_class should be a callable that takes an API computation object and returns either a
    ComputationHandlerLike (old style, deprecated) or ComputationTaskHandler (new style, recommended) instance.
    """
    _computation_types[computation_type_id] = compute_class


configure_computation_api_v1()


# for testing

def xdata_expression(expression: str) -> str:
    return "import numpy\nimport uuid\nfrom nion.data import xdata_1_0 as xd\ntarget.xdata = " + expression


def data_expression(expression: str) -> str:
    return "import numpy\nimport uuid\nfrom nion.data import xdata_1_0 as xd\ntarget.data = " + expression


def evaluate_data(computation: Computation) -> DataAndMetadata.DataAndMetadata:
    api = PlugInManager.api_broker_fn("~1.0", None)
    computation_executor = computation.evaluate(api)
    if computation_executor:
        computation_executor.commit()
        computation_executor.close()
        computation.error_text = computation_executor.error_text
    return typing.cast(DataAndMetadata.DataAndMetadata, computation_executor._target_xdata if computation_executor else None)

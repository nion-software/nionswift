from __future__ import annotations

import collections
import dataclasses
import datetime
import errno
import logging
import os
import pathlib
import re
import threading
import typing
import uuid

import numpy
import numpy.typing

from nion.data import DataAndMetadata
from nion.swift.model import DataHandle
from nion.swift.model import Utility


PersistentDictType = typing.Dict[str, typing.Any]
_NDArray = numpy.typing.NDArray[typing.Any]

# the data which a storage handler reads and writes: a numpy array in memory, or a data handle to data in a file.
StoredData = _NDArray | DataHandle.DataHandle


class StorageHandlerFactoryLike(typing.Protocol):

    def get_storage_handler_type(self) -> str: ...

    def is_matching(self, file_path: str) -> bool: ...

    def make(self, file_path: pathlib.Path) -> StorageHandler: ...

    def make_path(self, file_path: pathlib.Path) -> str: ...

    def get_extension(self) -> str: ...


class StorageHandler(typing.Protocol):
    """
    Protocol for storage handler implementations that manage reading and writing data and properties
    to persistent storage backends.
    """

    def close(self) -> None:
        """Close the storage handler and release any resources."""
        ...

    @property
    def factory(self) -> StorageHandlerFactoryLike:
        """Return the factory that created this storage handler. Used for moving and restoring items."""
        raise NotImplementedError()

    @property
    def storage_handler_type(self) -> str:
        """Return the type identifier for this storage handler."""
        raise NotImplementedError()

    @property
    def reference(self) -> str:
        """Return a unique reference string for this storage handler. Represents the file on disk."""
        raise NotImplementedError()

    @property
    def is_valid(self) -> bool:
        """Return True if the storage handler is valid and usable."""
        raise NotImplementedError()

    def read_properties(self) -> PersistentDictType:
        """Read and return the persistent properties from storage.

        Raises IncompleteDataFileError if the file holds the incomplete mark, as an unfinished write leaves it.
        """
        ...

    def read_data(self) -> StoredData | None:
        """Read and return the data array, or a data handle to it, from storage, or None if not available."""
        ...

    def write_properties(self, properties: PersistentDictType, file_datetime: datetime.datetime) -> None:
        """Write the given properties to storage with the specified file datetime."""
        ...

    def write_data(self, data: StoredData, data_descriptor: DataAndMetadata.DataDescriptor, file_datetime: datetime.datetime) -> None:
        """Write the given data, an array or a data handle, and its descriptor to storage with the specified file datetime."""
        ...

    def reserve_data(self, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, data_descriptor: DataAndMetadata.DataDescriptor, file_datetime: datetime.datetime) -> None:
        """Reserve space for data in storage with the given shape, dtype, descriptor, and file datetime."""
        ...

    def needs_new_file(self, data_shape: typing.Tuple[int, ...], data_dtype: numpy.typing.DTypeLike, *, is_reserve: bool) -> bool:
        """Return whether a write of data of the given shape and dtype, or a reserve of it, needs a new file.

        The storage then writes the data into a new file, which replaces the handler's file.
        """
        ...

    def prepare_move(self) -> None:
        """Close the file of the underlying storage, if the handler keeps it open.

        The file is then free to be copied, deleted or left alone, and the handler opens it again when it is next used.
        """
        ...


@dataclasses.dataclass
class StorageHandlerAttributes:
    """Attributes for organizing within storage system."""
    uuid: uuid.UUID
    created_local: datetime.datetime
    session_id: str | None
    n_bytes: int


class StorageHandlerProvider(typing.Protocol):
    def make_storage_handler(self, attributes: StorageHandlerAttributes) -> StorageHandler: ...


@dataclasses.dataclass
class StorageHandlerImportData:
    storage_handlers: typing.Sequence[StorageHandler]
    uuid_map: typing.Mapping[uuid.UUID, uuid.UUID]
    items: typing.Sequence[PersistentDictType]


class StorageHandlerExportDataItem(typing.Protocol):
    def write_to_dict(self) -> PersistentDictType: ...

    @property
    def data(self) -> _NDArray: raise NotImplementedError()


class StorageHandlerExportItem(typing.Protocol):
    def write_to_dict(self) -> PersistentDictType: ...

    @property
    def data_items(self) -> typing.Sequence[StorageHandlerExportDataItem]: raise NotImplementedError()


class IdleFile(typing.Protocol):
    """A data file which a storage handler keeps open between uses, and which IdleFiles closes once it stays idle."""

    # whether the file is queued as idle. IdleFiles sets it as it queues the file and clears it on the main thread.
    is_queued_idle: bool

    @property
    def is_open(self) -> bool: raise NotImplementedError()


class IdleFileHandler(typing.Protocol):
    """A storage handler whose current file IdleFiles closes once the file stays idle."""

    def close_idle_file_unless_busy(self, file: IdleFile) -> bool:
        """Close the file if it is still idle, unless the handler is in use on another thread; return False if the handler is busy.

        Main thread only. It never waits for the handler.
        """
        raise NotImplementedError()


class IdleFiles:
    """Current data files of storage handlers whose data nobody holds, closed once they stay idle for the delay.

    close_idle_files closes a file which has been idle for the delay, and skips a file whose handler is busy, which stays
    idle for the next pass. The handler opens the file again when it is next used.

    The delay is in the units of the clock, which returns the current time.
    """

    def __init__(self, *, delay: float, clock: typing.Callable[[], float]) -> None:
        self.__delay = delay
        self.__clock = clock
        # the files queued as idle, with their handlers. files are queued from any thread; deque appends and pops are
        # thread safe. the queue is the only path between threads; the rest of the state is confined to the main thread.
        self.__idle_queue: collections.deque[tuple[IdleFileHandler, IdleFile]] = collections.deque()
        # the idle files, oldest first, with their handlers and the time each was first seen idle. main thread only.
        self.__idle_files: dict[IdleFile, tuple[IdleFileHandler, float]] = dict()

    @property
    def _idle_queue_length(self) -> int:
        # the number of queued files not yet taken in. for testing.
        return len(self.__idle_queue)

    def queue_idle(self, handler: IdleFileHandler, file: IdleFile) -> None:
        # may be called on any thread, including from a finalizer. a file which is still queued is not queued again, so
        # that each file is queued at most once however often it is used.
        if not file.is_queued_idle:
            file.is_queued_idle = True
            self.__idle_queue.append((handler, file))

    def close_idle_files(self) -> None:
        # main thread only. take in the queued files, then close the files idle for the delay, oldest first. a file
        # whose handler is in use on another thread is skipped and kept, as the oldest, for the next pass.
        now = self.__clock()
        # take in the queued files without checking them; a file no longer idle is dropped when it comes up to close.
        while self.__idle_queue:
            handler, file = self.__idle_queue.popleft()
            file.is_queued_idle = False
            self.__idle_files.pop(file, None)
            self.__idle_files[file] = (handler, now)
        busy_files = dict[IdleFile, tuple[IdleFileHandler, float]]()
        while oldest_entry := next(iter(self.__idle_files.items()), None):
            file, idle_entry = oldest_entry
            if now - idle_entry[1] < self.__delay:
                break
            self.__idle_files.pop(file)
            if not idle_entry[0].close_idle_file_unless_busy(file):
                busy_files[file] = idle_entry
        # a use queues its file again as it finishes, but one which raises doesn't, so a busy file goes back for a later
        # pass, first, as the oldest.
        self.__idle_files = busy_files | self.__idle_files

    def close(self) -> None:
        # main thread only. the handlers close their own files.
        self.__idle_queue.clear()
        self.__idle_files.clear()


# the paths of the data files which this process has open, with the number of times it has each open, so that
# delete_data_file refuses to delete one on every platform. the lock protects the counts.
_open_data_file_path_counts: dict[str, int] = collections.defaultdict(int)
_open_data_file_paths_lock = threading.Lock()


# the key of a data file's path. this process makes the path of each data file from its project's data folder, so the
# same file always has the same path, up to its case and separators on Windows, and the key doesn't resolve symlinks,
# which on Windows opens the file.
def get_data_file_path_key(path: pathlib.Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def note_data_file_opened(path: pathlib.Path) -> None:
    """Record that this process opened the data file at path. Any thread."""
    with _open_data_file_paths_lock:
        _open_data_file_path_counts[get_data_file_path_key(path)] += 1


def note_data_file_closed(path: pathlib.Path) -> None:
    """Record that this process closed the data file at path, which it had opened. Any thread."""
    path_key = get_data_file_path_key(path)
    with _open_data_file_paths_lock:
        _open_data_file_path_counts[path_key] -= 1
        if _open_data_file_path_counts[path_key] == 0:
            del _open_data_file_path_counts[path_key]


def is_data_file_open(path: pathlib.Path) -> bool:
    """Return whether this process has the data file at path open. Any thread."""
    with _open_data_file_paths_lock:
        return get_data_file_path_key(path) in _open_data_file_path_counts


def get_data_file_generation(properties: typing.Mapping[str, typing.Any]) -> int:
    """Return the generation of the data file whose properties are given, 0 for a file without one."""
    # typing.Any, since the properties are read from JSON.
    generation = properties.get("generation", 0)
    return generation if isinstance(generation, int) and generation > 0 else 0


class IncompleteDataFileError(Exception):
    """Raised when a data file holds the incomplete mark in place of its data item's properties, as an unfinished write leaves it."""


def make_incomplete_data_file_properties() -> dict[str, typing.Any]:
    """Return the properties which mark a new data file incomplete, until its data item's properties replace them."""
    # typing.Any, since the properties are written as JSON. a dict, since the handlers write it.
    return {"incomplete": True}


def check_data_file_properties(properties: typing.Mapping[str, typing.Any], file_path: str) -> None:
    """Raise IncompleteDataFileError if the properties read from the data file at file_path are the incomplete mark."""
    # typing.Any, since the properties are read from JSON.
    if properties.get("incomplete") is True:
        raise IncompleteDataFileError(file_path)


def with_data_file_generation(properties: typing.Mapping[str, typing.Any], generation: int) -> dict[str, typing.Any]:
    """Return a copy of the properties which records the generation, without the key for generation 0."""
    # typing.Any, since the properties are written as JSON. a dict, since Utility.clean_dict takes one.
    properties_copy = dict(properties)
    if generation > 0:
        properties_copy["generation"] = generation
    else:
        properties_copy.pop("generation", None)
    return properties_copy


def make_replacement_data_file_path(file_path: pathlib.Path, generation: int) -> pathlib.Path:
    """Return a path beside the data file for its replacement of the given generation.

    The name is the data file's stem with any generation suffix replaced by the given generation, or by the next higher
    number which no file has.
    """
    stem = re.sub(r"-[0-9]+$", "", file_path.stem)
    suffix_number = generation
    while (replacement_file_path := file_path.with_name(f"{stem}-{suffix_number}{file_path.suffix}")).exists():
        suffix_number += 1
    return replacement_file_path


def delete_data_file(file_path: pathlib.Path, *, reason: str | None = None) -> None:
    """Delete the data file at file_path.

    The reason, if given, goes into the data files log with the delete.

    Raises PermissionError if this process has recorded the path as open, and then doesn't delete the file. Raises OSError
    if the file system refuses.
    """
    if is_data_file_open(file_path):
        raise PermissionError(errno.EACCES, "Data file is open in this process", str(file_path))
    os.remove(file_path)
    # a deleted file needs no retry, and a later file may take its path.
    with _unused_data_file_paths_lock:
        _unused_data_file_paths.discard(file_path)
    if reason is not None:
        Utility.data_files_logger.debug("data file deleted: %s, reason %s", file_path, reason)
    else:
        Utility.data_files_logger.debug("data file deleted: %s", file_path)


def move_data_file(file_path: pathlib.Path, target_file_path: pathlib.Path, *, reason: str) -> None:
    """Move the data file at file_path to target_file_path, making the target's folder if needed.

    The reason goes into the data files log with the move.

    Raises PermissionError if this process has recorded the path as open, and FileExistsError if the target exists, and
    then doesn't move the file. Raises OSError if the file system refuses.
    """
    if is_data_file_open(file_path):
        raise PermissionError(errno.EACCES, "Data file is open in this process", str(file_path))
    if target_file_path.exists():
        raise FileExistsError(errno.EEXIST, "Target of data file move exists", str(target_file_path))
    target_file_path.parent.mkdir(parents=True, exist_ok=True)
    # the check above keeps the rename from replacing a target, which a rename on macOS and Linux does and one on
    # Windows refuses.
    os.rename(file_path, target_file_path)
    # a moved file needs no retry, and a later file may take its path.
    with _unused_data_file_paths_lock:
        _unused_data_file_paths.discard(file_path)
    Utility.data_files_logger.debug("data file moved: %s to %s, reason %s", file_path, target_file_path, reason)


# the data files whose delete was refused. delete_unused_data_files tries again to delete them. the lock protects the set.
_unused_data_file_paths: set[pathlib.Path] = set()
_unused_data_file_paths_lock = threading.Lock()


def delete_unused_data_file(file_path: pathlib.Path, *, reason: str) -> None:
    """Delete a data file which its handler no longer uses, or keep it for delete_unused_data_files if the delete is refused.

    It reports a refused delete on the loader log.
    """
    try:
        delete_data_file(file_path, reason=reason)
    except FileNotFoundError:
        # the file is already gone, as the delete intends.
        pass
    except OSError as e:
        logging.getLogger("loader").warning(f"Unable to delete data file {file_path} ({e}).")
        Utility.data_files_logger.debug("unused data file delete refused: %s, error %s", file_path, e)
        with _unused_data_file_paths_lock:
            _unused_data_file_paths.add(file_path)


def delete_unused_data_files() -> None:
    """Try again to delete the data files whose delete was refused."""
    with _unused_data_file_paths_lock:
        file_paths = sorted(_unused_data_file_paths)
    for file_path in file_paths:
        try:
            delete_data_file(file_path, reason="unused, retried")
        except FileNotFoundError:
            # the file is already gone, as the delete intends.
            with _unused_data_file_paths_lock:
                _unused_data_file_paths.discard(file_path)
        except OSError as e:
            Utility.data_files_logger.debug("unused data file delete refused: %s, error %s", file_path, e)

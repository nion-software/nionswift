"""
    A module for a handle which stands in for the array of a dataset.
"""
from __future__ import annotations

import typing

import numpy
import numpy.typing


_NDArray = numpy.typing.NDArray[typing.Any]


class DataHandle:
    """A handle to a dataset, standing in for its array.

    The dataset is an object with the interface of an h5py dataset, such as an h5py dataset itself. The handle has that
    interface too (shape, dtype, ndim, size, nbytes, len, indexing, assignment by index, iteration, conversion to numpy and
    a lazy astype), and a copy method, which returns the whole array as a numpy array.

    Indexing returns numpy arrays which are copies, so a slice of a handle owns its data and keeps no link to the dataset.
    Assignment by index writes into the dataset. Converting the handle to numpy, or copying it, reads the whole array.

    The handle doesn't have numpy's operators or its other array methods, such as arithmetic, reshape, ravel, T, real
    and flags, and an h5py dataset doesn't either; convert the handle to numpy first.

    Callers reach the data only through the handle, which doesn't expose the dataset.
    """

    # typing.Any, since the dataset is any object with the interface of an h5py dataset, and h5py has no type information.
    def __init__(self, dataset: typing.Any) -> None:
        self.__dataset = dataset

    def __repr__(self) -> str:
        return f"<DataHandle {self.shape} {self.dtype}>"

    # the shape is a tuple, as an array's is, so that it compares equal to an array's shape.
    @property
    def shape(self) -> tuple[int, ...]:
        """Return the shape of the stored array."""
        return tuple(self.__dataset.shape)

    @property
    def dtype(self) -> numpy.dtype[typing.Any]:
        """Return the dtype of the stored array."""
        return typing.cast(numpy.dtype[typing.Any], self.__dataset.dtype)

    @property
    def ndim(self) -> int:
        """Return the number of dimensions of the stored array."""
        return len(self.shape)

    @property
    def size(self) -> int:
        """Return the number of elements of the stored array."""
        return int(numpy.prod(self.shape, dtype=numpy.int64))

    @property
    def nbytes(self) -> int:
        """Return the number of bytes of the stored array."""
        return self.size * self.dtype.itemsize

    # the length of the first axis, raising TypeError for a scalar, as an array and an h5py dataset do.
    def __len__(self) -> int:
        shape = self.shape
        if not shape:
            raise TypeError("Attempt to take len() of a scalar data handle.")
        return shape[0]

    # the key is anything h5py accepts as an index; the result is a numpy array or, for a scalar index, a numpy scalar.
    def __getitem__(self, key: typing.Any) -> typing.Any:
        return self.__dataset[key]

    # the key and value are anything h5py accepts for assignment by index.
    def __setitem__(self, key: typing.Any, value: typing.Any) -> None:
        self.__dataset[key] = value

    # iterate over the first axis; each item is what indexing returns, a numpy array or a numpy scalar.
    def __iter__(self) -> typing.Iterator[typing.Any]:
        for index in range(len(self)):
            yield self[index]

    def __array__(self, dtype: numpy.typing.DTypeLike | None = None, /, copy: bool | None = None) -> _NDArray:
        return typing.cast(_NDArray, self.__dataset.__array__(dtype, copy=copy))

    def astype(self, dtype: numpy.typing.DTypeLike) -> DataHandle | DataHandleAsTypeView:
        """Return a view which reads the data converted to dtype, or this handle if it already has that dtype.

        The view reads only what is indexed, as h5py's astype does.
        """
        new_dtype = numpy.dtype(dtype)
        if new_dtype == self.dtype:
            return self
        return DataHandleAsTypeView(self, new_dtype)

    def copy(self) -> _NDArray:
        """Return the whole array as a numpy array."""
        return self.__array__()

    # read the data which key selects, converted to dtype, for DataHandleAsTypeView. the key is anything h5py accepts as
    # an index; the result is a numpy array or, for a scalar index, a numpy scalar.
    def _get_item_as_type(self, key: typing.Any, dtype: numpy.dtype[typing.Any]) -> typing.Any:
        return self.__dataset.__getitem__(key, new_dtype=dtype)


class DataHandleAsTypeView:
    """A view of a data handle which reads its data converted to another dtype, as an h5py dataset's astype does."""

    def __init__(self, data_handle: DataHandle, dtype: numpy.dtype[typing.Any]) -> None:
        self.__data_handle = data_handle
        self.__dtype = dtype

    @property
    def dtype(self) -> numpy.dtype[typing.Any]:
        """Return the dtype to which the view converts the data."""
        return self.__dtype

    @property
    def shape(self) -> tuple[int, ...]:
        """Return the shape of the stored array."""
        return self.__data_handle.shape

    @property
    def ndim(self) -> int:
        """Return the number of dimensions of the stored array."""
        return self.__data_handle.ndim

    @property
    def size(self) -> int:
        """Return the number of elements of the stored array."""
        return self.__data_handle.size

    # the length of the first axis, raising TypeError for a scalar.
    def __len__(self) -> int:
        return len(self.__data_handle)

    # the key is anything h5py accepts as an index; the result is a numpy array or, for a scalar index, a numpy scalar.
    def __getitem__(self, key: typing.Any) -> typing.Any:
        return self.__data_handle._get_item_as_type(key, self.__dtype)

    def __array__(self, dtype: numpy.typing.DTypeLike | None = None, /, copy: bool | None = None) -> _NDArray:
        return self.__data_handle.__array__(dtype if dtype is not None else self.__dtype, copy=copy)


# the default part_bytes of copy_data.
COPY_PART_BYTES = 128 * 1024 * 1024


# typing.Any, here and in _copy_data_parts, since either argument may be an h5py dataset, which has no type annotations.
def copy_data(destination: typing.Any, source: typing.Any, *, part_bytes: int = COPY_PART_BYTES) -> None:
    """Copy source into destination, which has the same shape, reading at most part_bytes of source, in its dtype, at a time.

    The source may be a data handle, a view of one, an h5py dataset or a numpy array, and the destination any of these
    except a view.
    """
    assert tuple(destination.shape) == tuple(source.shape), f"{destination.shape=} {source.shape=}"
    assert part_bytes > 0, f"{part_bytes=}"
    _copy_data_parts(destination, source, (), tuple(source.shape), numpy.dtype(source.dtype).itemsize, part_bytes)


# copy the part of source at index, of the given shape: whole if it fits in part_bytes, and otherwise in runs along its
# first axis which fit, or index by index along that axis when one index doesn't fit.
def _copy_data_parts(destination: typing.Any, source: typing.Any, index: tuple[int, ...], shape: tuple[int, ...], itemsize: int, part_bytes: int) -> None:
    if not shape or int(numpy.prod(shape, dtype=numpy.int64)) * itemsize <= part_bytes:
        destination[index] = source[index]
        return
    index_bytes = int(numpy.prod(shape[1:], dtype=numpy.int64)) * itemsize
    if index_bytes <= part_bytes:
        run = part_bytes // index_bytes
        for start in range(0, shape[0], run):
            key = index + (slice(start, min(start + run, shape[0])),)
            destination[key] = source[key]
    else:
        for i in range(shape[0]):
            _copy_data_parts(destination, source, index + (i,), shape[1:], itemsize, part_bytes)

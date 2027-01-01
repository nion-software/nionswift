# Time the data panel's grid finding the display item under the pointer while it holds many display items.
#
# Each round presses on, asks for the tool tip of, and drags a file over the display item at each of 20 places spread
# evenly through the grid, as a person does by clicking, hovering and dragging in the data panel. Each event finds the
# display item under the pointer, and a drag also moves the drop highlight to it. At 4 of the places, the round then
# selects every display item, starts a drag from the display item and opens its context menu, as a person does after
# Select All; both gather the selected display items. The time covers the grid's and the data panel's handling of the
# event, but not drawing, since the test user interface draws nothing. The release which follows each press selects the
# display item and is not timed.
#
# The standard case is 20000 display items, with 10 rounds:
#     python data_panel_pointer.py
#
# --display-items and --rounds change the number of display items and of rounds.
import argparse
import contextlib
import cProfile
import datetime
import gc
import importlib.metadata
import os
import platform
import pstats
import statistics
import time
import typing

import numpy

from nion.swift.model import DataItem
from nion.swift.test import TestContext
from nion.ui import CanvasItem
from nion.ui import TestUI
from nion.utils import Geometry

NAME = "data_panel_pointer"

# the revision of the measured work.
REVISION = 2

# the packages whose versions the report lists.
PACKAGES = ("nionswift", "nionui", "niondata", "nionutils")

# the number of places in the grid at which each round measures each event.
PLACE_COUNT = 20

# the number of those places at which each round also starts a drag and opens a context menu with every display item
# selected.
SELECTION_PLACE_COUNT = 4

# the size of the data panel's grid browser, which shows four columns of display items.
GRID_BROWSER_SIZE = Geometry.IntSize(width=344, height=600)


def positive_int(text: str) -> int:
    """Return text as an integer, for an option which must be at least one."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} is not at least 1")
    return value


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the options which each script shares to parser."""
    parser.add_argument("--label", default="", help="a label for the results, such as a branch name")
    parser.add_argument("--profile", action="store_true", help="print the functions taking the most time, which inflates the times")


def time_rounds(arguments: argparse.Namespace, changes: typing.Sequence[tuple[typing.Callable[[], None], typing.Callable[[], None]]]) -> typing.Sequence[typing.Sequence[float]]:
    """Return the times in seconds of each change, one for each round, after the warm-up rounds.

    changes holds, for each change, a function which makes it and a function which finishes it, which is not timed. Each
    round makes each change in turn. With --profile, the rounds run under cProfile and the functions taking the most time
    are printed.
    """
    def handle_change(make_change: typing.Callable[[], None], finish_change: typing.Callable[[], None]) -> float:
        start = time.perf_counter()
        make_change()
        change_time = time.perf_counter() - start
        finish_change()
        return change_time

    for _ in range(arguments.warm_up_rounds):
        for make_change, finish_change in changes:
            handle_change(make_change, finish_change)
    gc.collect()
    profiler = cProfile.Profile() if arguments.profile else None
    if profiler:
        profiler.enable()
    change_times = [list[float]() for _ in changes]
    for _ in range(arguments.rounds):
        for (make_change, finish_change), times in zip(changes, change_times):
            times.append(handle_change(make_change, finish_change))
    if profiler:
        profiler.disable()
        pstats.Stats(profiler).sort_stats("tottime").print_stats(15)
    return change_times


def get_statistics(times: typing.Sequence[float]) -> tuple[float, float, float]:
    """Return the median, 90th percentile and interquartile range of times, in milliseconds."""
    times_ms = sorted(time_s * 1000 for time_s in times)
    quartiles = statistics.quantiles(times_ms, n=4)
    iqr_ms = quartiles[2] - quartiles[0]
    return statistics.median(times_ms), times_ms[int(len(times_ms) * 0.9)], iqr_ms


def get_version(distribution_name: str) -> str:
    """Return the installed version of a distribution."""
    try:
        return importlib.metadata.version(distribution_name)
    except importlib.metadata.PackageNotFoundError:
        # a checkout on the path which is not installed has no version.
        return "not installed"


def print_report(parser: argparse.ArgumentParser, arguments: argparse.Namespace, measurements: typing.Sequence[tuple[str, typing.Sequence[float]]],
                 details: typing.Mapping[str, int | float | str]) -> None:
    """Print the report of a run, then one table row for each measurement unless the run was profiled.

    measurements holds the name of each measurement and its times in seconds. details holds counts which confirm that the
    run measured what it intends.
    """
    date_text = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    options_text = " ".join(f"{name}={value}" for name, value in vars(arguments).items() if name not in ("label", "profile") and value != parser.get_default(name)) or "defaults"
    versions = {distribution_name: get_version(distribution_name) for distribution_name in PACKAGES}
    print(f"{NAME}, revision {REVISION}")
    print(f"date      {date_text}")
    if arguments.label:
        print(f"label     {arguments.label}")
    print(f"machine   {platform.node()}, {platform.platform()}, {os.cpu_count()} processors")
    print(f"software  Python {platform.python_version()}, numpy {numpy.__version__}, " + ", ".join(f"{name} {version}" for name, version in versions.items()))
    print(f"options   {options_text}")
    if details:
        print("details   " + ", ".join(f"{name} {value}" for name, value in details.items()))
    rows = list[str]()
    for measurement_name, times in measurements:
        median_ms, p90_ms, iqr_ms = get_statistics(times)
        print(f"{measurement_name:9} median {median_ms:.3f} ms  p90 {p90_ms:.3f} ms  iqr {iqr_ms:.3f} ms  ({len(times)} samples)")
        rows.append(f"| {date_text} | {platform.node()} | nionswift {versions['nionswift']} | {arguments.label} | {options_text} | {measurement_name} | {len(times)} "
                    f"| {median_ms:.3f} | {p90_ms:.3f} | {iqr_ms:.3f} |")
    if arguments.profile:
        print("The profiler inflates the times, so there are no table rows.")
    else:
        print()
        print("\n".join(rows))


def parse_arguments() -> tuple[argparse.ArgumentParser, argparse.Namespace]:
    """Return the parser and the options from the command line."""
    parser = argparse.ArgumentParser(description="Time the data panel's grid finding the display item under the pointer with many display items.")
    add_common_arguments(parser)
    parser.add_argument("--rounds", type=positive_int, default=10, help="the rounds timed, each pressing, asking for a tool tip and dragging at each place, and starting a drag and opening a context menu at some places")
    parser.add_argument("--warm-up-rounds", type=int, default=1, help="the rounds made before timing")
    parser.add_argument("--display-items", type=positive_int, default=20000, help="the display items in the grid")
    return parser, parser.parse_args()


class DataPanelPointer:
    """A document with many display items, whose data panel's grid handles a press, a tool tip and a drag at each place."""

    def __init__(self, arguments: argparse.Namespace) -> None:
        self.__arguments = arguments
        self.__test_setup: TestContext.TestSetup | None = None
        self.__exit_stack = contextlib.ExitStack()
        self.__places = list[tuple[int, Geometry.IntPoint]]()
        self.__modifiers = CanvasItem.KeyboardModifiers()
        # a drag of a file is one which the data panel can take, so the drag moves the drop highlight.
        self.__mime_data = TestUI.MimeData({"text/uri-list": "file:///data_panel_pointer.png"})
        self.column_count = 0

    def setup(self) -> None:
        arguments = self.__arguments
        self.__test_setup = TestContext.TestSetup()
        test_context = self.__exit_stack.enter_context(TestContext.create_memory_context())
        self.__document_controller = test_context.create_document_controller()
        document_model = self.__document_controller.document_model
        # one transaction writes the project once, rather than once for each item.
        with document_model.transaction_context():
            for item_index in range(arguments.display_items):
                data_item = DataItem.DataItem(numpy.zeros((2, 2), numpy.uint32))
                data_item.title = f"item_{item_index:06d}"
                document_model.append_data_item(data_item)
        self.__document_controller.periodic()
        data_panel = self.__document_controller.find_dock_panel("data-panel")
        assert data_panel, "the document controller has no data panel"
        data_panel._data_grid_canvas_item.layout_immediate(GRID_BROWSER_SIZE)
        self.__grid_canvas_item = data_panel._grid_canvas_item
        canvas_bounds = self.__grid_canvas_item.canvas_bounds
        assert canvas_bounds, "the grid has no layout"
        item_count = len(self.__grid_canvas_item._grid_flow_item_canvas_items)
        assert item_count == arguments.display_items, f"the grid holds {item_count} items, not {arguments.display_items}"
        # each place is the center of the display item in the middle of one of PLACE_COUNT equal parts of the grid.
        for place_index in range(PLACE_COUNT):
            item_index = (2 * place_index + 1) * item_count // (2 * PLACE_COUNT)
            item_rect = self.__grid_canvas_item._get_grid_flow_item_canvas_rect(item_index, canvas_bounds.size)
            assert canvas_bounds.contains_point(item_rect.center), f"the grid's layout does not hold the item at {item_index}"
            self.__places.append((item_index, item_rect.center))
        self.column_count = sum(1 for index in range(item_count) if self.__grid_canvas_item._get_grid_flow_item_canvas_rect(index, canvas_bounds.size).top == 0)

    def get_changes(self) -> typing.Sequence[tuple[str, typing.Callable[[], None], typing.Callable[[], None]]]:
        """Return the name of each event at each place, with a function which makes it and one which finishes it."""
        changes = list[tuple[str, typing.Callable[[], None], typing.Callable[[], None]]]()
        for place_index, (item_index, point) in enumerate(self.__places):
            changes.append(("press", self.__make_press(point), self.__make_press_finish(item_index, point)))
            changes.append(("tool_tip", self.__make_tool_tip(point), lambda: None))
            if place_index % (PLACE_COUNT // SELECTION_PLACE_COUNT) == 0:
                changes.append(("drag", self.__make_drag(point), self.__make_drag_finish_and_select_all(item_index, point)))
                changes.append(("drag_start", self.__make_drag_start(point), self.__make_drag_start_finish(point)))
                changes.append(("context_menu", self.__make_context_menu(item_index), lambda: None))
            else:
                changes.append(("drag", self.__make_drag(point), self.__make_drag_finish(item_index)))
        return changes

    def __make_press(self, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        def press() -> None:
            self.__grid_canvas_item.mouse_pressed(point.x, point.y, self.__modifiers)
        return press

    def __make_press_finish(self, item_index: int, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        def finish_press() -> None:
            # the release selects the display item which the press found.
            self.__grid_canvas_item.mouse_released(point.x, point.y, self.__modifiers)
            selected_indexes = self.__grid_canvas_item._selection.indexes
            assert selected_indexes == {item_index}, f"the press at {point} selected {selected_indexes} instead of {{{item_index}}}"
        return finish_press

    def __make_tool_tip(self, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        def tool_tip() -> None:
            assert self.__grid_canvas_item.handle_tool_tip(point.x, point.y, 0, 0), f"no tool tip at {point}"
        return tool_tip

    def __make_drag(self, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        def drag() -> None:
            self.__grid_canvas_item.drag_move(self.__mime_data, point.x, point.y)
        return drag

    def __make_drag_finish(self, item_index: int) -> typing.Callable[[], None]:
        def finish_drag() -> None:
            drop_index = self.__grid_canvas_item._drop_index
            assert drop_index == item_index, f"the drag marked {drop_index} instead of {item_index}"
        return finish_drag

    def __make_drag_finish_and_select_all(self, item_index: int, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        finish_drag = self.__make_drag_finish(item_index)

        def finish_drag_and_select_all() -> None:
            # the drag start which follows begins with every display item selected and the mouse pressed at point.
            finish_drag()
            assert self.__grid_canvas_item.handle_select_all(), "the data panel's grid does not select every display item"
            self.__grid_canvas_item.mouse_pressed(point.x, point.y, self.__modifiers)
        return finish_drag_and_select_all

    def __make_drag_start(self, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        def drag_start() -> None:
            # a move of more than 8px from the press starts a drag.
            self.__grid_canvas_item.mouse_position_changed(point.x + 20, point.y, self.__modifiers)
        return drag_start

    def __make_drag_start_finish(self, point: Geometry.IntPoint) -> typing.Callable[[], None]:
        def finish_drag_start() -> None:
            # after a drag starts, the grid ignores the release, so every display item stays selected.
            self.__grid_canvas_item.mouse_released(point.x + 20, point.y, self.__modifiers)
            selected_count = len(self.__grid_canvas_item._selection.indexes)
            assert selected_count == self.__arguments.display_items, f"the drag at {point} did not start, and the release selected {selected_count} items"
        return finish_drag_start

    def __make_context_menu(self, item_index: int) -> typing.Callable[[], None]:
        def context_menu() -> None:
            grid_flow_item_canvas_item = self.__grid_canvas_item._grid_flow_item_canvas_items[item_index]
            assert grid_flow_item_canvas_item.context_menu_event(5, 5, 0, 0), f"no context menu for the item at {item_index}"
        return context_menu

    def teardown(self) -> None:
        self.__grid_canvas_item.drag_leave()
        self.__exit_stack.close()
        self.__test_setup = None


def main() -> None:
    parser, arguments = parse_arguments()
    data_panel_pointer = DataPanelPointer(arguments)
    data_panel_pointer.setup()
    try:
        changes = data_panel_pointer.get_changes()
        change_times = time_rounds(arguments, [(make_change, finish_change) for _, make_change, finish_change in changes])
    finally:
        data_panel_pointer.teardown()
    measurements = list[tuple[str, typing.Sequence[float]]]()
    for measurement_name in ("press", "tool_tip", "drag", "drag_start", "context_menu"):
        measurements.append((measurement_name, [time_s for (name, _, _), times in zip(changes, change_times) if name == measurement_name for time_s in times]))
    print_report(parser, arguments, measurements, {"column_count": data_panel_pointer.column_count, "place_count": PLACE_COUNT, "selection_place_count": SELECTION_PLACE_COUNT})


if __name__ == "__main__":
    main()

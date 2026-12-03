"""Diagnostic which ranks the commands recorded in Nion Swift's command logs, from most to least used.

It reads every command log under a directory, normally the Logs directory in the application's data location, and
prints the actions, where people invoked them, how long they ran, the undoable changes made outside an action, undo and
redo, and how long each panel was open. The logs are those of real use, so the report depends on who used the machine
and how; it prints no table rows.

Copy this file anywhere and import it from the Nion Swift console:

    import sys, pathlib
    sys.path.insert(0, r"<the directory holding this file>")
    import rank_commands
    rank_commands.rank_commands(pathlib.Path(_window.ui.get_data_location()) / "Logs")

Or run it with File > Scripts..., which calls script_main, or from a command prompt with the Logs directory:

    python rank_commands.py <the Logs directory>
"""

from __future__ import annotations

# standard libraries
import argparse
import collections
import datetime
import importlib.metadata
import os
import pathlib
import platform
import re
import statistics
import typing

NAME = "rank_commands"

# the revision of what the diagnostic reads and reports.
REVISION = 1

# the packages whose versions the report lists.
PACKAGES = ("nionswift", "nionswift-instrumentation", "nionui", "niondata", "nionutils")

# an action line ends with "# action <action_id>: <action summary>", followed by " (from <origin>)" or
# " (from <origin> <origin id>)" when the log records where a person invoked the action. a log written before origins
# were recorded has no suffix. the suffix is matched only with the origin words Swift writes, so that a summary which
# ends in parentheses of its own, such as "Start Playing (Ronchigram)", is read whole.
# an undoable change ends with "# change <command id>: <title>", or "# change: <title>" for a command with no id, followed by
# " (in action <action id>)" when an action made the change, or by " (from <origin>)" or " (from <origin> <origin id>)",
# as an action line has, when the log records where a person made the change. a log written before command ids were
# recorded has "# undo commit '<title>'" in its place.
# undo and redo end with "# undo <command id>: <title>" and "# redo <command id>: <title>", or ": <title>" with no id; in a
# log written before command ids, with "# undo '<title>'" and "# redo '<title>'".
# when an action returns, or raises, "# action end <action id> (<seconds> s)" follows, giving how long it ran. a log written
# before durations were recorded has no end lines. ACTION_PATTERN doesn't match an end line, since "end" is followed by a
# space where an action id is followed by a colon.
# a project window writes "# window opened with panels: <panel ids>" once it is shown, and "# window closed with panels: <panel ids>"
# when it is about to close, listing the ids of its open panels, sorted and separated by ", ", or nothing after the colon when none is
# open. in between, it writes "# panel opened: <panel id>" and "# panel closed: <panel id>" as a panel opens or closes. a log written
# before panels were recorded has none of these lines.
ORIGIN_SUFFIX = r" \(from (?P<origin>menu|context menu|toolbar|key|panel|dialog|window)(?: (?P<origin_id>[^\s()]+))?\)"
ACTION_PATTERN = re.compile(r" - # action (?P<action_id>[^:\s]+): (?P<summary>.*?)(?:" + ORIGIN_SUFFIX + r")?$")
CHANGE_PATTERN = re.compile(r" - # change(?: (?P<command_id>[^:\s]+))?: (?P<title>.*?)(?: \(in action (?P<action_id>[^\s()]+)\)|" + ORIGIN_SUFFIX + r")?$")
ACTION_END_PATTERN = re.compile(r" - # action end (?P<action_id>\S+) \((?P<seconds>[0-9]+(?:\.[0-9]+)?) s\)$")
UNDO_COMMIT_PATTERN = re.compile(r" - # undo commit '(?P<title>.*)'$")
UNDO_REDO_PATTERN = re.compile(r" - # (?P<kind>undo|redo)(?: '| [^:\s]+: |: )")
WINDOW_PANELS_PATTERN = re.compile(r" - # window (?P<kind>opened|closed) with panels:(?: (?P<panel_ids>.+))?$")
PANEL_PATTERN = re.compile(r" - # panel (?P<kind>opened|closed): (?P<panel_id>.+)$")
SHUTDOWN_PATTERN = re.compile(r" - # application shutdown$")

# the time at the start of every line, in the format of the logging module's asctime. it is parsed only where a panel's open interval
# starts or ends, since parsing every line of every log would slow the scan.
LINE_TIME_PATTERN = re.compile(r"^(?P<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) ")
LINE_TIME_FORMAT = "%Y-%m-%d %H:%M:%S,%f"

# the origin under which an action line without an origin is counted
NO_ORIGIN = "none (code, or a log written before origins)"

# the origin under which a change without an origin is counted
NO_CHANGE_ORIGIN = "none (code, a part of the window which records no origin yet, or a log written before origins)"

# the number of actions, or of changes, listed for each origin
ENTRIES_PER_ORIGIN = 10


def get_version(distribution_name: str) -> str:
    """Return the installed version of a distribution."""
    try:
        return importlib.metadata.version(distribution_name)
    except importlib.metadata.PackageNotFoundError:
        # a checkout on the path which is not installed has no version.
        return "not installed"


def get_header_lines() -> typing.Sequence[str]:
    """Return the lines which identify a report: what it measured, when, on which machine and with which software."""
    versions = ", ".join(f"{name} {get_version(name)}" for name in PACKAGES)
    return [f"{NAME}, revision {REVISION}",
            f"date      {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"machine   {platform.node()}, {platform.platform()}, {os.cpu_count()} processors",
            f"software  Python {platform.python_version()}, {versions}",
            ""]


# the time of a line, from the text LINE_TIME_PATTERN matched
def parse_line_time(line_time_text: str) -> datetime.datetime:
    return datetime.datetime.strptime(line_time_text, LINE_TIME_FORMAT)


# the length of seconds as hours and minutes, e.g. "1:05", rounded to the nearest minute
def format_hours_minutes(seconds: float) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}:{minutes:02d}"


# the origin a matched action or change line names, e.g. "panel inspector-panel", or no_origin when it names none
def origin_of(match: re.Match[str], no_origin: str) -> str:
    return " ".join(filter(None, (match["origin"], match["origin_id"]))) or no_origin


# end one interval of a panel's open time at the line time end_time_text, adding its length to panel_open_seconds. when the panel is open in several windows, the
# interval of any one of them is ended, since the total doesn't depend on which. a panel with no interval open is left alone. the
# open times are a list, rather than a sequence, since the interval ended is removed from them.
def close_panel(panel_open_times: typing.MutableMapping[str, list[datetime.datetime]], panel_open_seconds: typing.MutableMapping[str, float],
                panel_id: str, end_time_text: str) -> None:
    if open_times := panel_open_times.get(panel_id):
        panel_open_seconds[panel_id] = panel_open_seconds.get(panel_id, 0.0) + (parse_line_time(end_time_text) - open_times.pop()).total_seconds()


# end every interval of every panel's open time, in every window, at the line time end_time_text
def close_all_panels(panel_open_times: typing.MutableMapping[str, list[datetime.datetime]], panel_open_seconds: typing.MutableMapping[str, float],
                     end_time_text: str) -> None:
    for panel_id in panel_open_times:
        while panel_open_times[panel_id]:
            close_panel(panel_open_times, panel_open_seconds, panel_id, end_time_text)


def rank_commands(log_dir_path: pathlib.Path) -> None:
    """Print the logged actions and undoable changes in the log files in log_dir_path, most used first."""
    for header_line in get_header_lines():
        print(header_line)
    action_counts = collections.Counter[str]()
    action_summaries = collections.defaultdict[str, collections.Counter[str]](collections.Counter)
    origin_counts = collections.Counter[str]()
    origin_action_counts = collections.defaultdict[str, collections.Counter[str]](collections.Counter)
    change_counts = collections.Counter[str]()
    change_titles = collections.defaultdict[str, collections.Counter[str]](collections.Counter)
    change_origin_counts = collections.Counter[str]()
    origin_change_counts = collections.defaultdict[str, collections.Counter[str]](collections.Counter)
    changes_in_actions = 0
    old_form_changes = 0
    undo_redo_counts = collections.Counter[str]()
    action_durations = collections.defaultdict[str, list[float]](list)
    panel_open_counts = collections.Counter[str]()
    panel_close_counts = collections.Counter[str]()
    panel_open_seconds = collections.defaultdict[str, float](float)

    # the purge in Swift matches "commands*.log*" recursively, so this reads the same set of files
    log_file_paths = sorted(log_dir_path.rglob("commands*.log*"))
    for log_file_path in log_file_paths:
        # the times at which each panel was opened and is still open, one for each window with it open, by panel id. each log file
        # is counted on its own, so a panel still open at its end is closed at the time of its last line.
        panel_open_times = collections.defaultdict[str, list[datetime.datetime]](list)
        line_time_text: str | None = None

        with log_file_path.open(encoding="utf-8", errors="replace") as log_file:
            for line in log_file:
                line = line.rstrip("\r\n")
                if time_match := LINE_TIME_PATTERN.search(line):
                    line_time_text = time_match["time"]
                if line_time_text and (match := WINDOW_PANELS_PATTERN.search(line)):
                    panel_ids = [panel_id for panel_id in (match["panel_ids"] or str()).split(", ") if panel_id]
                    if panel_ids and match["kind"] == "opened":
                        line_time = parse_line_time(line_time_text)
                        for panel_id in panel_ids:
                            panel_open_times[panel_id].append(line_time)
                    else:
                        for panel_id in panel_ids:
                            close_panel(panel_open_times, panel_open_seconds, panel_id, line_time_text)
                elif line_time_text and (match := PANEL_PATTERN.search(line)):
                    if match["kind"] == "opened":
                        panel_open_counts[match["panel_id"]] += 1
                        panel_open_times[match["panel_id"]].append(parse_line_time(line_time_text))
                    else:
                        panel_close_counts[match["panel_id"]] += 1
                        close_panel(panel_open_times, panel_open_seconds, match["panel_id"], line_time_text)
                elif line_time_text and SHUTDOWN_PATTERN.search(line):
                    close_all_panels(panel_open_times, panel_open_seconds, line_time_text)
                elif match := ACTION_END_PATTERN.search(line):
                    action_durations[match["action_id"]].append(float(match["seconds"]))
                elif match := ACTION_PATTERN.search(line):
                    action_counts[match["action_id"]] += 1
                    action_summaries[match["action_id"]][match["summary"]] += 1
                    origin = origin_of(match, NO_ORIGIN)
                    origin_counts[origin] += 1
                    origin_action_counts[origin][match["action_id"]] += 1
                elif match := CHANGE_PATTERN.search(line):
                    # the action's own line counts a change the action made
                    if match["action_id"]:
                        changes_in_actions += 1
                    else:
                        # a change is counted by its command id, which is the same in every language, or by its title when it has none
                        change_key = match["command_id"] or match["title"]
                        change_counts[change_key] += 1
                        change_titles[change_key][match["title"]] += 1
                        change_origin = origin_of(match, NO_CHANGE_ORIGIN)
                        change_origin_counts[change_origin] += 1
                        origin_change_counts[change_origin][change_key] += 1
                elif match := UNDO_COMMIT_PATTERN.search(line):
                    # an old log doesn't say which changes an action made, so all of them are counted
                    old_form_changes += 1
                    change_counts[match["title"]] += 1
                    change_titles[match["title"]][match["title"]] += 1
                    change_origin_counts[NO_CHANGE_ORIGIN] += 1
                    origin_change_counts[NO_CHANGE_ORIGIN][match["title"]] += 1
                elif match := UNDO_REDO_PATTERN.search(line):
                    undo_redo_counts[match["kind"]] += 1

        # a log with panels still open at its end, such as one cut short by a crash, closes them at its last line
        if line_time_text:
            close_all_panels(panel_open_times, panel_open_seconds, line_time_text)

    print(f"Scanned {len(log_file_paths)} log files in {log_dir_path}")

    # limit, when given, is the number of most used keys to list
    def print_ranking(heading: str, counts: typing.Mapping[str, int], describe: typing.Callable[[str], str], limit: int | None = None) -> None:
        print("")
        print(f"{heading} ({sum(counts.values())} total, {len(counts)} distinct)")
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
        width = len(str(ranked[0][1])) if ranked else 1
        for rank, (key, count) in enumerate(ranked, start=1):
            print(f"{rank:4d}. {count:{width}d}  {describe(key)}")

    # an action's summary can carry details such as a device name, so show the most common summary for each action
    def describe_action(action_id: str) -> str:
        summaries = action_summaries[action_id]
        summary = summaries.most_common(1)[0][0]
        variants = f" (+{len(summaries) - 1} variants)" if len(summaries) > 1 else ""
        return f"{action_id}: {summary}{variants}"

    print_ranking("Actions (menus, key shortcuts, toolbar)", action_counts, describe_action)
    print_ranking("Action origins (where a person invoked an action, and which panel or dialog)", origin_counts, str)
    for origin in sorted(origin_counts, key=lambda origin: (-origin_counts[origin], origin)):
        print_ranking(f"Most used actions from {origin}", origin_action_counts[origin], describe_action, ENTRIES_PER_ORIGIN)

    # a change counted by its command id shows its most common title, which can differ between languages
    def describe_change(change_key: str) -> str:
        titles = change_titles[change_key]
        title = titles.most_common(1)[0][0]
        if title == change_key:
            return title
        variants = f" (+{len(titles) - 1} variants)" if len(titles) > 1 else ""
        return f"{change_key}: {title}{variants}"

    # the durations of each action with end lines, the action with the longest median first. an action which waits for a
    # dialog, such as a file dialog, includes the time a person spends in it, so it ranks high without being slow.
    print("")
    print(f"Action durations in seconds, until return or raise, longest median first, including time spent in dialogs the action waits for ({sum(len(durations) for durations in action_durations.values())} total, {len(action_durations)} distinct)")
    medians = {action_id: statistics.median(durations) for action_id, durations in action_durations.items()}
    for rank, action_id in enumerate(sorted(medians, key=lambda action_id: (-medians[action_id], action_id)), start=1):
        durations = action_durations[action_id]
        print(f"{rank:4d}. count {len(durations)}, median {medians[action_id]:.3f}, longest {max(durations):.3f}  {describe_action(action_id) if action_id in action_summaries else action_id}")

    print_ranking("Undoable changes not made by an action (includes edits made with the mouse or the inspector)", change_counts, describe_change)
    print(f"Changes made in an action, left out since the action's line counts them: {changes_in_actions}")
    if old_form_changes:
        print(f"Changes from logs written before command ids, counted by title and including those made in an action: {old_form_changes}")
    print_ranking("Change origins (where a person made a change not made by an action, and which panel or dialog)", change_origin_counts, str)
    for change_origin in sorted(change_origin_counts, key=lambda change_origin: (-change_origin_counts[change_origin], change_origin)):
        print_ranking(f"Most made changes from {change_origin}", origin_change_counts[change_origin], describe_change, ENTRIES_PER_ORIGIN)
    print("")
    print(f"Undo {undo_redo_counts['undo']}, redo {undo_redo_counts['redo']}")

    # each panel's time open, summed over the windows with it open, and how often it was opened and closed, the panel open longest first
    panel_ids = sorted(set(panel_open_seconds) | set(panel_open_counts) | set(panel_close_counts), key=lambda panel_id: (-panel_open_seconds[panel_id], panel_id))
    print("")
    print(f"Panels, longest open first: time open in hours and minutes, summed over windows, and times opened and closed ({len(panel_ids)} distinct)")
    open_times_text = {panel_id: format_hours_minutes(panel_open_seconds[panel_id]) for panel_id in panel_ids}
    width = max((len(text) for text in open_times_text.values()), default=1)
    for rank, panel_id in enumerate(panel_ids, start=1):
        print(f"{rank:4d}. {open_times_text[panel_id]:>{width}}, opened {panel_open_counts[panel_id]}, closed {panel_close_counts[panel_id]}  {panel_id}")


def script_main(api_broker: typing.Any) -> None:  # the Run Script dialog passes an untyped broker
    api = api_broker.get_api(version="1", ui_version="1")
    rank_commands(pathlib.Path(api.application.data_location) / "Logs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rank the commands recorded in Nion Swift's command logs.")
    parser.add_argument("log_dir_path", type=pathlib.Path, help="the directory holding the command logs, such as the Logs directory in the data location")
    rank_commands(parser.parse_args().log_dir_path)

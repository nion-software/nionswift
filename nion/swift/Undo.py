from __future__ import annotations

import abc
import contextlib
import gettext
import typing

# local libraries
from nion.swift.model import CommandHistory
from nion.ui import Window


_ = gettext.gettext

# the id of the action which is running, if any. actions run and changes are committed only on the main thread, so a
# plain variable holds it. work which runs while an action waits in a modal dialog is also written as made by the action.
_running_action_id: str | None = None


@contextlib.contextmanager
def running_action(action_id: str) -> typing.Iterator[None]:
    """Write the changes committed while the context is entered to the command log as made by the action.

    On leaving, the action which was running before is restored, so an action nested in another restores its caller.
    """
    global _running_action_id
    previous_action_id = _running_action_id
    _running_action_id = action_id
    try:
        yield
    finally:
        _running_action_id = previous_action_id


class UndoableCommand(abc.ABC):

    def __init__(self, title: str, *, command_id: typing.Optional[str] = None, is_mergeable: bool = False) -> None:
        self.__old_modified_state = None
        self.__new_modified_state = None
        self.__title = title
        self.__command_id = command_id
        self.__is_mergeable = is_mergeable

    def close(self) -> None:
        self.__old_modified_state = None
        self.__new_modified_state = None

    @property
    def title(self) -> str:
        return self.__title

    @property
    def command_id(self) -> typing.Optional[str]:
        return self.__command_id

    @property
    def is_mergeable(self) -> bool:
        return self.__is_mergeable

    @property
    def is_redo_valid(self) -> bool:
        return self._compare_modified_states(self.__old_modified_state, self._get_modified_state())

    @property
    def is_undo_valid(self) -> bool:
        return self._compare_modified_states(self.__new_modified_state, self._get_modified_state())

    def _compare_modified_states(self, state1: typing.Any, state2: typing.Any) -> bool:
        # override to allow the undo command to track state; but only use part of the state for comparison
        return bool(state1 == state2)

    def initialize(self, modified_state: typing.Any = None) -> None:
        self.__old_modified_state = modified_state if modified_state else self._get_modified_state()

    @property
    def _old_modified_state(self) -> typing.Any:
        return self.__old_modified_state

    def commit(self, was_merge: bool = False, *, invoked_from: Window.ActionOrigin | None = None, invoked_from_id: str | None = None) -> None:
        """Record the state after the change, and record the change in the command history, which writes it to the command log, unless it
        was merged into the previous command.

        The command log line is "# change <command id>: <title>", or "# change: <title>" for a command with no id. When the change
        is committed while an action runs, the line ends with " (in action <action id>)", since the action's own line gives its
        origin. Otherwise, when invoked_from names where a person made the change, the line ends with " (from <origin>)", the
        same text an action line has, e.g. " (from panel inspector-panel)", with invoked_from_id naming the panel or dialog.
        """
        if not was_merge:
            CommandHistory.record(CommandHistory.CommandHistoryEntryKind.CHANGE, self.title, identifier=self.command_id or None,
                                  invoked_from=invoked_from, invoked_from_id=invoked_from_id, action_id=_running_action_id)
        self.__new_modified_state = self._get_modified_state()

    def perform(self) -> None:
        self._perform()

    def undo(self) -> None:
        # the command log line is "# undo <command id>: <title>", or "# undo: <title>" for a command with no id; redo's is the same with "redo".
        CommandHistory.record(CommandHistory.CommandHistoryEntryKind.UNDO, self.title, identifier=self.command_id or None)
        self._undo()
        self._set_modified_state(self.__old_modified_state)
        self.__is_mergeable = False

    def redo(self) -> None:
        CommandHistory.record(CommandHistory.CommandHistoryEntryKind.REDO, self.title, identifier=self.command_id or None)
        self._redo()
        self._set_modified_state(self.__new_modified_state)

    def can_merge(self, command: UndoableCommand) -> bool:
        """Return whether the command can be merged into this one, which is the previous command on the undo stack.

        Both commands must be mergeable, of the same class, and have the same, non-empty command id. A subclass whose
        commands can change different objects under the same command id also compares the object.
        """
        return self.is_mergeable and command.is_mergeable and type(command) is type(self) and bool(self.command_id) and self.command_id == command.command_id

    def merge(self, command: UndoableCommand) -> None:
        assert self.command_id and self.command_id == command.command_id
        self._merge(command)
        self.__new_modified_state = self._get_modified_state()

    def _merge(self, command: UndoableCommand) -> None:
        pass

    @abc.abstractmethod
    def _get_modified_state(self) -> typing.Any:
        pass

    @abc.abstractmethod
    def _set_modified_state(self, modified_state: typing.Any) -> None:
        pass

    def _perform(self) -> None:
        pass

    @abc.abstractmethod
    def _undo(self) -> None:
        pass

    def _redo(self) -> None:
        self._undo()


class UndoStack:

    def __init__(self) -> None:
        # undo/redo stack. next item is at the end.
        self.__undo_stack: typing.List[UndoableCommand] = list()
        self.__redo_stack: typing.List[UndoableCommand] = list()

        # whether the next pushed command may merge into the last one. end_merge clears it for one push.
        self.__is_merge_allowed = True

    def close(self) -> None:
        self.clear()

    @property
    def can_redo(self) -> bool:
        return len(self.__redo_stack) > 0 and self.__redo_stack[-1].is_redo_valid

    @property
    def can_undo(self) -> bool:
        return len(self.__undo_stack) > 0 and self.__undo_stack[-1].is_undo_valid

    @property
    def last_command(self) -> typing.Optional[UndoableCommand]:
        return self.__undo_stack[-1] if self.__undo_stack else None

    def pop_command(self) -> None:
        self.__undo_stack.pop().close() if self.__undo_stack else None

    def validate(self) -> None:
        if len(self.__undo_stack) > 0 and not self.__undo_stack[-1].is_undo_valid:
            self.clear()

    @property
    def undo_title(self) -> str:
        if self.can_undo:
            return _("Undo") + " " + self.__undo_stack[-1].title
        return _("Undo")

    @property
    def redo_title(self) -> str:
        if self.can_redo:
            return _("Redo") + " " + self.__redo_stack[-1].title
        return _("Redo")

    @property
    def _undo_count(self) -> int:
        return len(self.__undo_stack)  # for testing

    @property
    def _redo_count(self) -> int:
        return len(self.__redo_stack)  # for testing

    def clear(self) -> None:
        while len(self.__redo_stack) > 0:
            self.__redo_stack.pop().close()
        while (len(self.__undo_stack)) > 0:
            self.__undo_stack.pop().close()

    def undo(self) -> None:
        assert len(self.__undo_stack) > 0
        undo_command = self.__undo_stack.pop()
        undo_command.undo()
        self.__redo_stack.append(undo_command)

    def redo(self) -> None:
        assert len(self.__redo_stack) > 0
        undo_command = self.__redo_stack.pop()
        undo_command.redo()
        self.__undo_stack.append(undo_command)

    def end_merge(self) -> None:
        """Keep the next pushed command from merging into the last one."""
        self.__is_merge_allowed = False

    def push(self, undo_command: UndoableCommand, *, invoked_from: Window.ActionOrigin | None = None, invoked_from_id: str | None = None) -> None:
        """Push the command, which has been performed, merging it into the previous command when it can, unless end_merge was called.

        invoked_from and invoked_from_id name where a person made the change, for the command log; both are None for a change made by code.
        """
        assert undo_command
        last_undo_command = self.__undo_stack[-1] if self.__undo_stack else None
        is_merge_allowed = self.__is_merge_allowed
        self.__is_merge_allowed = True
        if is_merge_allowed and last_undo_command and last_undo_command.can_merge(undo_command):
            undo_command.commit(was_merge=True, invoked_from=invoked_from, invoked_from_id=invoked_from_id)
            last_undo_command.merge(undo_command)
            undo_command.close()
        else:
            undo_command.commit(invoked_from=invoked_from, invoked_from_id=invoked_from_id)
            self.__undo_stack.append(undo_command)
        while len(self.__redo_stack) > 0:
            self.__redo_stack.pop().close()

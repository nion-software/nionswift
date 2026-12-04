# Nion Swift Output Panel Log Messages

The Output panel shows the messages logged at INFO or above, along with standard output and standard error, which `script_output.md` describes. This document describes how log messages reach the panels. The code is `OutputLogHandler` in `nion/swift/Application.py` and `OutputPanel` in `nion/swift/Panel.py`.

## How it works

The application attaches one handler to the root logger when it initializes, and removes it when it deinitializes. The handler formats each message as text, followed by the traceback or stack which the record carries, and passes it to the Output panels. Every document window creates an Output panel, whether or not the panel is shown.

While no document window is open, the handler keeps the messages, and the Output panel of the next window to open shows them first. So the first window shows the messages of startup, including those logged while a dialog such as the choose-project dialog waits before any window opens, and a window which opens after the others have closed shows the messages logged in between. A window which opens while another is open shows only new messages.

A panel takes the kept messages and starts listening in one step, under the handler's lock, and stops listening under the same lock, so that a message logged on another thread meanwhile is not lost or shown twice.

## Decisions

The handler keeps text rather than log records, since a record keeps its arguments and its exception's frames alive.

The handler keeps messages only while no window is open, since an open window's Output panel shows each message as it is logged. The handler is part of Nion Swift, since most nionui applications have no Output panel.

The kept messages have no limit. Once a panel shows them, they stay in its text, which has no limit either, so a limit on the kept messages would bound only the messages logged while no window is open.

# standard libraries
import pathlib
import sys
import tempfile
import textwrap
import threading
import time
import types
import typing
import unittest
import unittest.mock

# third party libraries
import numpy

# local libraries
from nion.swift import ConsoleDialog
from nion.swift import Facade
from nion.swift import ScriptsDialog
from nion.swift.model import DataItem
from nion.swift.model import Profile
from nion.swift.test import TestContext
from nion.ui import CanvasItem
from nion.ui import Declarative
from nion.ui import ListCanvasItem
from nion.ui import TestUI
from nion.ui import UserInterface
from nion.utils import Converter
from nion.utils import Geometry


Facade.initialize()


class TestScriptsDialogClass(unittest.TestCase):

    def setUp(self):
        TestContext.begin_leaks()
        self._test_setup = TestContext.TestSetup(set_global=True)
        self._test_setup.app.workspace_dir = str()

    def tearDown(self):
        self._test_setup = typing.cast(typing.Any, None)
        TestContext.end_leaks(self)

    def test_interactive_script_can_read_display_xdata(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_controller.document_model.append_data_item(DataItem.DataItem(numpy.ones((4, 6))))
            results = list()

            # an interactive script runs on its own thread and the API queues each call to the main thread.
            def script() -> None:
                api = ScriptsDialog.InteractiveScriptAPIBroker(None).get_api("~1.0")
                results.append(api.library.data_items[0].display.xdata.data_shape)

            script_thread = threading.Thread(target=script, daemon=True)
            script_thread.start()
            start_time = time.time()
            while script_thread.is_alive() and time.time() - start_time < 10.0:
                document_controller.periodic()
                time.sleep(0.01)
            self.assertEqual([(4, 6)], results)

    def test_interactive_script_shows_a_dialog_with_a_value_bound_through_a_converter(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()

            class DialogHandler(Declarative.Handler):
                def __init__(self) -> None:
                    super().__init__()
                    self.value = 3
                    self.integer_converter = Converter.IntegerToStringConverter()
                    self.line_edit: UserInterface.LineEditWidget | None = None

            handler = DialogHandler()

            # an interactive script runs on its own thread and the API queues each call to the main thread.
            def script() -> None:
                api = ScriptsDialog.InteractiveScriptAPIBroker(None).get_api("~1.0")
                u = Declarative.DeclarativeUI()
                line_edit = u.create_line_edit(text="@binding(value, converter=integer_converter)", name="line_edit")
                api.show(u.create_modeless_dialog(line_edit, title="Dialog"), handler)

            script_thread = threading.Thread(target=script, daemon=True)
            script_thread.start()
            start_time = time.time()
            while script_thread.is_alive() and time.time() - start_time < 10.0:
                document_controller.periodic()
                time.sleep(0.01)
            self.assertEqual("3", handler.line_edit.text if handler.line_edit else None)

    def test_interactive_script_setting_data_through_data_ref_changes_data_on_main_thread(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller_with_application()
            document_model = document_controller.document_model
            data_item = DataItem.DataItem(numpy.zeros((4, 6)))
            document_model.append_data_item(data_item)

            # listeners such as display updates expect data changes on the main thread.
            data_changed_threads = list()
            data_changed_listener = data_item.data_changed_event.listen(lambda: data_changed_threads.append(threading.current_thread()))

            # an interactive script runs on its own thread and the API queues each call to the main thread.
            def script() -> None:
                api = ScriptsDialog.InteractiveScriptAPIBroker(None).get_api("~1.0")
                with api.library.data_ref_for_data_item(api.library.data_items[0]) as data_ref:
                    data_ref.data = numpy.ones((4, 6))

            script_thread = threading.Thread(target=script, daemon=True)
            script_thread.start()
            start_time = time.time()
            while script_thread.is_alive() and time.time() - start_time < 10.0:
                document_controller.periodic()
                time.sleep(0.01)
            self.assertTrue(numpy.array_equal(numpy.ones((4, 6)), data_item.data))
            self.assertTrue(data_changed_threads)
            self.assertEqual({threading.main_thread()}, set(data_changed_threads))

    def test_script_print_breaks_lines_like_built_in_print(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            script_path = pathlib.Path(directory_str) / "print_script.py"
            script_path.write_text("print(\"x\", end=\"\")\nprint(\"y\")\nprint()\nprint(\"z\")\n")
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                expected_text = "xy\n\nz"
                start_time = time.time()
                while output_widget.text != expected_text and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                self.assertEqual(expected_text, output_widget.text)
            finally:
                dialog.close()

    def test_script_output_written_to_stdout_keeps_its_line_breaks(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            script_path = pathlib.Path(directory_str) / "stdout_script.py"
            script_path.write_text("import sys\nsys.stdout.write(\"x\")\nsys.stdout.write(\"y\\n\")\nsys.stdout.write(\"z\\n\")\n")
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                expected_text = "xy\nz"
                start_time = time.time()
                while output_widget.text != expected_text and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                self.assertEqual(expected_text, output_widget.text)
            finally:
                dialog.close()

    def test_script_started_from_console_shows_output_written_to_stdout(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            directory = pathlib.Path(directory_str)
            started_path = directory / "started"
            continue_path = directory / "continue"
            script_path = directory / "stdout_script.py"
            # the script writes only after the console command has returned, which is when the console stops capturing output.
            script_path.write_text(f"import pathlib, sys, time\n"
                                   f"pathlib.Path({str(started_path)!r}).touch()\n"
                                   f"start_time = time.time()\n"
                                   f"while not pathlib.Path({str(continue_path)!r}).exists() and time.time() - start_time < 10.0:\n"
                                   f"    time.sleep(0.01)\n"
                                   f"sys.stdout.write(\"x\\n\")\n")

            def wait_until_script_started() -> None:
                start_time = time.time()
                while not started_path.exists() and time.time() - start_time < 10.0:
                    time.sleep(0.01)

            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            console = ConsoleDialog.ConsoleWidgetStateController({"dialog": dialog, "wait_until_script_started": wait_until_script_started})
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                console.interpret_command(f"dialog.run_script(); wait_until_script_started()")
                continue_path.touch()
                start_time = time.time()
                while output_widget.text != "x" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                self.assertEqual("x", output_widget.text)
            finally:
                dialog.close()
                console.close()

    def test_script_started_from_console_leaves_stdout_and_stderr_as_they_were(self):
        # the streams are restored only once every redirection has ended, so this also fails when an earlier test leaves
        # a redirection which has not ended.
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            directory = pathlib.Path(directory_str)
            started_path = directory / "started"
            continue_path = directory / "continue"
            script_path = directory / "stdout_script.py"
            # the script runs on past the end of the console command, so that the two redirections overlap.
            script_path.write_text(f"import pathlib, sys, time\n"
                                   f"pathlib.Path({str(started_path)!r}).touch()\n"
                                   f"start_time = time.time()\n"
                                   f"while not pathlib.Path({str(continue_path)!r}).exists() and time.time() - start_time < 10.0:\n"
                                   f"    time.sleep(0.01)\n"
                                   f"sys.stdout.write(\"x\\n\")\n")

            def wait_until_script_started() -> None:
                start_time = time.time()
                while not started_path.exists() and time.time() - start_time < 10.0:
                    time.sleep(0.01)

            stdout, stderr = sys.stdout, sys.stderr
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            console = ConsoleDialog.ConsoleWidgetStateController({"dialog": dialog, "wait_until_script_started": wait_until_script_started})
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                console.interpret_command(f"dialog.run_script(); wait_until_script_started()")
                continue_path.touch()
                start_time = time.time()
                while output_widget.text != "x" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
            finally:
                dialog.close()
                console.close()
            self.assertIs(stdout, sys.stdout)
            self.assertIs(stderr, sys.stderr)

    def test_script_shows_output_written_to_stdout_by_thread_started_with_its_context(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            script_path = pathlib.Path(directory_str) / "thread_script.py"
            script_path.write_text("import contextvars, sys, threading\n"
                                   "thread = threading.Thread(target=contextvars.copy_context().run, args=(sys.stdout.write, \"x\\n\"))\n"
                                   "thread.start()\n"
                                   "thread.join()\n")
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                start_time = time.time()
                while output_widget.text != "x" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                self.assertEqual("x", output_widget.text)
            finally:
                dialog.close()

    def test_output_panel_shows_output_written_outside_a_running_script_and_not_the_script_output(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            output_panel = document_controller.find_dock_panel("output-panel")
            assert output_panel
            output_panel_widget = typing.cast(UserInterface.TextEditWidget, output_panel.widget)
            directory = pathlib.Path(directory_str)
            started_path = directory / "started"
            continue_path = directory / "continue"
            script_path = directory / "stdout_script.py"
            # the script writes while the main thread writes outside it.
            script_path.write_text(f"import pathlib, sys, time\n"
                                   f"sys.stdout.write(\"written by the script\\n\")\n"
                                   f"pathlib.Path({str(started_path)!r}).touch()\n"
                                   f"start_time = time.time()\n"
                                   f"while not pathlib.Path({str(continue_path)!r}).exists() and time.time() - start_time < 10.0:\n"
                                   f"    time.sleep(0.01)\n")
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                start_time = time.time()
                while not started_path.exists() and time.time() - start_time < 10.0:
                    time.sleep(0.01)
                print("printed outside the script")
                sys.stderr.write("written to stderr outside the script\n")
                continue_path.touch()
                start_time = time.time()
                while output_widget.text != "written by the script" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                document_controller.periodic()
                output_panel_text = output_panel_widget.text or str()
                self.assertEqual("written by the script", output_widget.text)
                self.assertIn("printed outside the script", output_panel_text)
                self.assertIn("written to stderr outside the script", output_panel_text)
                self.assertNotIn("written by the script", output_panel_text)
            finally:
                dialog.close()

    def test_script_calling_run_script_through_its_api_shows_the_output_of_the_script_it_runs(self):
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            # the API given to the script queues each call to the application's window.
            app = self._test_setup.app
            document_model = profile_context.create_document_model(auto_close=False)
            app._set_profile_for_test(profile_context.profile)
            document_controller = app.create_document_controller(document_model, "library")
            directory = pathlib.Path(directory_str)
            inner_script_path = directory / "inner_script.py"
            inner_script_path.write_text("import sys\nsys.stdout.write(\"written by the inner script\\n\")\n")
            script_path = directory / "outer_script.py"
            script_path.write_text(f"def script_main(api_broker):\n"
                                   f"    api_broker.get_api(\"~1.0\").run_script(file_path={str(inner_script_path)!r})\n")
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                start_time = time.time()
                while output_widget.text != "written by the inner script" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                self.assertEqual("written by the inner script", output_widget.text)
            finally:
                dialog.close()
                document_controller.close()
                app._set_profile_for_test(None)

    def test_script_shows_output_written_to_stdout_by_its_thread_after_the_script_finishes(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            directory = pathlib.Path(directory_str)
            continue_path = directory / "continue"
            script_path = directory / "thread_script.py"
            script_path.write_text(f"import contextvars, pathlib, sys, threading, time\n"
                                   f"def write_later():\n"
                                   f"    start_time = time.time()\n"
                                   f"    while not pathlib.Path({str(continue_path)!r}).exists() and time.time() - start_time < 10.0:\n"
                                   f"        time.sleep(0.01)\n"
                                   f"    sys.stdout.write(\"x\\n\")\n"
                                   f"threading.Thread(target=contextvars.copy_context().run, args=(write_later,), daemon=True).start()\n")

            # the dialog shows a Finished label once the script returns.
            def is_finished() -> bool:
                widgets: list[UserInterface.Widget] = [dialog.content]
                while widgets:
                    widget = widgets.pop()
                    if isinstance(widget, UserInterface.LabelWidget) and widget.text == "Finished":
                        return True
                    widgets.extend(widget._contained_widgets)
                return False

            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                start_time = time.time()
                while not is_finished() and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                continue_path.touch()
                start_time = time.time()
                while output_widget.text != "x" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                self.assertEqual("x", output_widget.text)
            finally:
                dialog.close()

    def test_script_run_again_does_not_show_output_of_a_thread_of_the_earlier_run(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            directory = pathlib.Path(directory_str)
            first_run_path = directory / "first_run"
            continue_path = directory / "continue"
            written_path = directory / "written"
            script_path = directory / "thread_script.py"
            # the first run starts a thread which writes during the second run. the second run writes on its own.
            script_path.write_text(f"import contextvars, pathlib, sys, threading, time\n"
                                   f"def write_later():\n"
                                   f"    start_time = time.time()\n"
                                   f"    while not pathlib.Path({str(continue_path)!r}).exists() and time.time() - start_time < 10.0:\n"
                                   f"        time.sleep(0.01)\n"
                                   f"    print(\"printed by the first run\")\n"
                                   f"    sys.stdout.write(\"written by the first run\\n\")\n"
                                   f"    pathlib.Path({str(written_path)!r}).touch()\n"
                                   f"if not pathlib.Path({str(first_run_path)!r}).exists():\n"
                                   f"    pathlib.Path({str(first_run_path)!r}).touch()\n"
                                   f"    threading.Thread(target=contextvars.copy_context().run, args=(write_later,), daemon=True).start()\n"
                                   f"else:\n"
                                   f"    sys.stdout.write(\"second\\n\")\n")

            # the dialog shows a Run Again button once the script returns.
            def find_run_again_button() -> UserInterface.PushButtonWidget | None:
                widgets: list[UserInterface.Widget] = [dialog.content]
                while widgets:
                    widget = widgets.pop()
                    if isinstance(widget, UserInterface.PushButtonWidget) and widget.text == "Run Again":
                        return widget
                    widgets.extend(widget._contained_widgets)
                return None

            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                output_widget = typing.cast(UserInterface.TextEditWidget, dialog.content.find_widget_by_id("output"))
                dialog.run_script()
                start_time = time.time()
                while not (run_again_button := find_run_again_button()) and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                assert run_again_button and run_again_button.on_clicked
                run_again_button.on_clicked()
                start_time = time.time()
                while output_widget.text != "second" and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                continue_path.touch()
                start_time = time.time()
                while not written_path.exists() and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                document_controller.periodic()
                self.assertEqual("second", output_widget.text)
            finally:
                dialog.close()

    def test_script_thread_output_after_the_dialog_closes_goes_to_the_output_panel(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            output_panel = document_controller.find_dock_panel("output-panel")
            assert output_panel
            output_panel_widget = typing.cast(UserInterface.TextEditWidget, output_panel.widget)
            directory = pathlib.Path(directory_str)
            continue_path = directory / "continue"
            written_path = directory / "written"
            script_path = directory / "thread_script.py"
            script_path.write_text(f"import contextvars, pathlib, sys, threading, time\n"
                                   f"def write_later():\n"
                                   f"    start_time = time.time()\n"
                                   f"    while not pathlib.Path({str(continue_path)!r}).exists() and time.time() - start_time < 10.0:\n"
                                   f"        time.sleep(0.01)\n"
                                   f"    print(\"printed after the dialog closed\")\n"
                                   f"    sys.stdout.write(\"written after the dialog closed\\n\")\n"
                                   f"    pathlib.Path({str(written_path)!r}).touch()\n"
                                   f"threading.Thread(target=contextvars.copy_context().run, args=(write_later,), daemon=True).start()\n")

            # the dialog shows a Finished label once the script returns.
            def is_finished() -> bool:
                widgets: list[UserInterface.Widget] = [dialog.content]
                while widgets:
                    widget = widgets.pop()
                    if isinstance(widget, UserInterface.LabelWidget) and widget.text == "Finished":
                        return True
                    widgets.extend(widget._contained_widgets)
                return False

            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
            try:
                dialog.run_script()
                start_time = time.time()
                while not is_finished() and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
            finally:
                dialog.close()
            continue_path.touch()
            start_time = time.time()
            while not written_path.exists() and time.time() - start_time < 10.0:
                time.sleep(0.01)
            document_controller.periodic()
            output_panel_text = output_panel_widget.text or str()
            self.assertIn("printed after the dialog closed", output_panel_text)
            self.assertIn("written after the dialog closed", output_panel_text)

    def test_script_thread_asking_for_input_after_the_dialog_closes_is_cancelled(self):
        # the script starts a thread which outlives it and asks for input only after the dialog has closed.
        script = textwrap.dedent("""
            import threading
            import scripts_dialog_test_support as support

            def ask_for_input_after_close():
                support.dialog_closed.wait(10.0)
                try:
                    input("question")
                except Exception as exception:
                    support.exceptions.append(exception)
                finally:
                    support.finished.set()

            threading.Thread(target=ask_for_input_after_close, daemon=True).start()
            """)
        support = types.ModuleType("scripts_dialog_test_support")
        support.dialog_closed = threading.Event()
        support.finished = threading.Event()
        support.exceptions = list()
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            sys.modules[support.__name__] = support
            try:
                script_path = pathlib.Path(directory_str) / "input_after_close.py"
                script_path.write_text(script)
                dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
                try:
                    dialog.run_script()
                finally:
                    dialog.close()
                support.dialog_closed.set()
                start_time = time.time()
                while not support.finished.is_set() and time.time() - start_time < 10.0:
                    time.sleep(0.01)
                # the window's tasks run without error, since the closed dialog queued no prompt.
                document_controller.periodic()
                self.assertEqual([ScriptsDialog.ScriptCancelException], [type(exception) for exception in support.exceptions])
            finally:
                support.dialog_closed.set()
                del sys.modules[support.__name__]

    def test_script_thread_printing_to_the_dialog_after_it_closes_prints_to_the_output_panel(self):
        # the script starts a thread which outlives it and prints through the dialog only after the dialog has closed.
        script = textwrap.dedent("""
            import threading
            import scripts_dialog_test_support as support

            def script_main(api_broker):
                interactive = api_broker.get_interactive(version="~1.0")

                def print_after_close():
                    support.dialog_closed.wait(10.0)
                    interactive.print("printed after the dialog closed")
                    support.finished.set()

                threading.Thread(target=print_after_close, daemon=True).start()
            """)
        support = types.ModuleType("scripts_dialog_test_support")
        support.dialog_closed = threading.Event()
        support.finished = threading.Event()
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            output_panel = document_controller.find_dock_panel("output-panel")
            assert output_panel
            output_panel_widget = typing.cast(UserInterface.TextEditWidget, output_panel.widget)
            sys.modules[support.__name__] = support
            try:
                script_path = pathlib.Path(directory_str) / "print_after_close.py"
                script_path.write_text(script)
                dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
                try:
                    dialog.run_script()
                finally:
                    dialog.close()
                support.dialog_closed.set()
                start_time = time.time()
                while not support.finished.is_set() and time.time() - start_time < 10.0:
                    time.sleep(0.01)
                document_controller.periodic()
                self.assertIn("printed after the dialog closed", output_panel_widget.text or str())
            finally:
                support.dialog_closed.set()
                del sys.modules[support.__name__]

    def test_closing_dialog_interrupts_api_calls_waiting_for_the_main_thread(self):
        # the script waits for its thread, which makes API calls until stopped, so that closing the dialog finds a call
        # waiting for the main thread while the main thread waits for the script.
        script = textwrap.dedent("""
            import threading
            import scripts_dialog_test_support as support

            def script_main(api_broker):
                api = api_broker.get_api("~1.0")

                def make_api_calls():
                    try:
                        while not support.stop.is_set():
                            api.create_calibration(0.0, 1.0, "nm")
                            support.making_calls.set()
                    except Exception as exception:
                        support.exceptions.append(exception)
                    finally:
                        support.finished.set()

                thread = threading.Thread(target=make_api_calls, daemon=True)
                thread.start()
                thread.join(5.0)
            """)
        support = types.ModuleType("scripts_dialog_test_support")
        support.stop = threading.Event()
        support.making_calls = threading.Event()
        support.finished = threading.Event()
        support.exceptions = list()
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            # the API given to the script queues each call to the application's window.
            app = self._test_setup.app
            sys.modules[support.__name__] = support
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                script_path = pathlib.Path(directory_str) / "api_calls.py"
                script_path.write_text(script)
                dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
                try:
                    dialog.run_script()
                    start_time = time.time()
                    while not support.making_calls.is_set() and time.time() - start_time < 10.0:
                        document_controller.periodic()
                        time.sleep(0.01)
                    dialog.close()
                    self.assertEqual([ScriptsDialog.ScriptCancelException], [type(exception) for exception in support.exceptions])
                finally:
                    # stop the thread, and run the API call awaited by it if the close did not interrupt that call.
                    support.stop.set()
                    start_time = time.time()
                    while not support.finished.is_set() and time.time() - start_time < 10.0:
                        document_controller.periodic()
                        time.sleep(0.01)
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)
                del sys.modules[support.__name__]

    def test_script_thread_api_call_after_the_dialog_closes_runs(self):
        # the script starts a thread which outlives it and makes an API call only after the dialog has closed.
        script = textwrap.dedent("""
            import threading
            import scripts_dialog_test_support as support

            def script_main(api_broker):
                api = api_broker.get_api("~1.0")

                def make_api_call_after_close():
                    support.dialog_closed.wait(10.0)
                    try:
                        support.results.append(api.create_calibration(0.0, 1.0, "nm"))
                    except Exception as exception:
                        support.exceptions.append(exception)
                    finally:
                        support.finished.set()

                threading.Thread(target=make_api_call_after_close, daemon=True).start()
            """)
        support = types.ModuleType("scripts_dialog_test_support")
        support.dialog_closed = threading.Event()
        support.finished = threading.Event()
        support.results = list()
        support.exceptions = list()
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            # the API given to the script queues each call to the application's window.
            app = self._test_setup.app
            sys.modules[support.__name__] = support
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                script_path = pathlib.Path(directory_str) / "api_call_after_close.py"
                script_path.write_text(script)
                dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path)))
                try:
                    dialog.run_script()
                    dialog.close()
                    support.dialog_closed.set()
                    start_time = time.time()
                    while not support.finished.is_set() and time.time() - start_time < 10.0:
                        document_controller.periodic()
                        time.sleep(0.01)
                    self.assertEqual([], support.exceptions)
                    self.assertEqual(1, len(support.results))
                finally:
                    support.dialog_closed.set()
                    start_time = time.time()
                    while not support.finished.is_set() and time.time() - start_time < 10.0:
                        document_controller.periodic()
                        time.sleep(0.01)
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)
                del sys.modules[support.__name__]

    def test_tabify_moves_run_script_dialogs_into_tabs_and_break_moves_them_back(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            directory = pathlib.Path(directory_str)
            script_paths = [directory / "first.py", directory / "second.py", directory / "third.py"]
            for script_path in script_paths:
                script_path.write_text(f"print({script_path.stem!r})\n")

            def find_widgets(root: UserInterface.Widget, predicate: typing.Callable[[UserInterface.Widget], bool]) -> list[UserInterface.Widget]:
                found: list[UserInterface.Widget] = list()
                widgets = [root]
                while widgets:
                    widget = widgets.pop(0)
                    if predicate(widget):
                        found.append(widget)
                    widgets.extend(widget._contained_widgets)
                return found

            def output_texts(root: UserInterface.Widget) -> list[str]:
                return [typing.cast(UserInterface.TextEditWidget, widget).text or str() for widget in find_widgets(root, lambda widget: widget.widget_id == "output")]

            def finished_count(root: UserInterface.Widget) -> int:
                return len(find_widgets(root, lambda widget: isinstance(widget, UserInterface.LabelWidget) and widget.text == "Finished"))

            def find_close_buttons(root: UserInterface.Widget) -> list[UserInterface.PushButtonWidget]:
                return typing.cast(list[UserInterface.PushButtonWidget], find_widgets(root, lambda widget: isinstance(widget, UserInterface.PushButtonWidget) and widget.text == "Close"))

            def wait_until(condition: typing.Callable[[], bool]) -> None:
                start_time = time.time()
                while not condition() and time.time() - start_time < 10.0:
                    document_controller.periodic()
                    time.sleep(0.01)
                document_controller.periodic()

            dialogs = [ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, str(script_path))) for script_path in script_paths]
            run_dialogs: list[ScriptsDialog.RunScriptDialog] = list()
            tabs_window: ScriptsDialog.RunScriptTabsWindow | None = None
            try:
                for dialog in dialogs:
                    dialog.run_script()
                sessions = [dialog.session for dialog in dialogs]
                wait_until(lambda: all(finished_count(dialog.content) == 1 for dialog in dialogs))
                # the sessions, with their output and prompts, move into tabs as the dialogs close.
                tabs_window = ScriptsDialog.tabify_run_script_dialogs(document_controller)
                self.assertEqual(sessions, list(tabs_window.sessions))
                self.assertEqual([None, None, None], [dialog.session for dialog in dialogs])
                self.assertNotIn(dialogs[0], document_controller._dialogs)
                self.assertEqual(["first", "second", "third"], output_texts(tabs_window.content))
                self.assertEqual(3, finished_count(tabs_window.content))
                # closing a session with the Close of its Finished prompt removes its tab.
                tab_widget = find_widgets(tabs_window.content, lambda widget: isinstance(widget, UserInterface.TabWidget))[0]
                close_button = find_close_buttons(tab_widget)[0]
                assert close_button.on_clicked
                close_button.on_clicked()
                wait_until(lambda: len(output_texts(typing.cast(ScriptsDialog.RunScriptTabsWindow, tabs_window).content)) == 2)
                self.assertEqual(sessions[1:], list(tabs_window.sessions))
                self.assertTrue(typing.cast(ScriptsDialog.RunScriptUISession, sessions[0]).is_closed)
                self.assertEqual(["second", "third"], output_texts(tabs_window.content))
                # breaking moves each session into a dialog of its own and closes the tabs window.
                run_dialogs = tabs_window.break_tabs()
                self.assertEqual(sessions[1:], [run_dialog.session for run_dialog in run_dialogs])
                self.assertEqual(["second", "third"], [run_dialog.title for run_dialog in run_dialogs])
                self.assertEqual([["second"], ["third"]], [output_texts(run_dialog.content) for run_dialog in run_dialogs])
                self.assertEqual([1, 1], [finished_count(run_dialog.content) for run_dialog in run_dialogs])
                self.assertNotIn(tabs_window, document_controller._dialogs)
                tabs_window = None
            finally:
                for run_dialog in run_dialogs:
                    run_dialog.request_close()
                if tabs_window:
                    tabs_window.request_close()
                for dialog in dialogs:
                    if dialog.session:
                        dialog.request_close()

    def test_tabify_and_break_keep_the_window_in_place(self):
        # a window reads its position as the top left of its content, which is below the top left of its frame where it
        # is shown, by the height of its title bar.
        frame_offset = Geometry.IntPoint(x=1, y=30)
        frame_positions: dict[UserInterface.Window, Geometry.IntPoint] = dict()

        def show(window: UserInterface.Window, size: Geometry.IntSize | None = None, position: Geometry.IntPoint | None = None) -> None:
            if position is not None:
                frame_positions[window] = position

        def position(window: UserInterface.Window) -> Geometry.IntPoint:
            return frame_positions.get(window, Geometry.IntPoint()) + frame_offset

        with TestContext.create_memory_context() as test_context, \
                unittest.mock.patch.object(TestUI.DocumentWindow, "show", show), \
                unittest.mock.patch.object(TestUI.DocumentWindow, "position", property(position)):
            document_controller = test_context.create_document_controller()
            dialog = ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, "script.py"))
            dialog.show(position=Geometry.IntPoint(x=200, y=100))
            run_dialogs = [dialog]
            for _ in range(3):
                tabs_window = ScriptsDialog.tabify_run_script_dialogs(document_controller, run_dialogs[0].frame_position)
                self.assertEqual(Geometry.IntPoint(x=200, y=100), frame_positions[tabs_window._document_window])
                run_dialogs = tabs_window.break_tabs()
                self.assertEqual(Geometry.IntPoint(x=200, y=100), frame_positions[run_dialogs[0]._document_window])
            for run_dialog in run_dialogs:
                run_dialog.request_close()

    def test_close_button_of_the_tabs_window_closes_only_the_script_of_the_current_tab(self):
        with TestContext.create_memory_context() as test_context:
            document_controller = test_context.create_document_controller()
            dialogs = [ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, f"script{index}.py")) for index in range(3)]
            sessions = [dialog.session for dialog in dialogs]
            tabs_window = ScriptsDialog.tabify_run_script_dialogs(document_controller)
            try:
                def find_widget(predicate: typing.Callable[[UserInterface.Widget], bool]) -> UserInterface.Widget:
                    widgets: list[UserInterface.Widget] = [tabs_window.content]
                    while widgets:
                        widget = widgets.pop(0)
                        if predicate(widget):
                            return widget
                        widgets.extend(widget._contained_widgets)
                    raise AssertionError("no widget")

                def find_tab_widget() -> UserInterface.TabWidget:
                    return typing.cast(UserInterface.TabWidget, find_widget(lambda widget: isinstance(widget, UserInterface.TabWidget)))

                close_button = typing.cast(UserInterface.PushButtonWidget, find_widget(lambda widget: isinstance(widget, UserInterface.PushButtonWidget) and widget.text == "Close Tab"))
                assert close_button.on_clicked
                find_tab_widget().current_index = 1
                close_button.on_clicked()
                # the close runs once the click has been handled, and the tabs are rebuilt once the close has run.
                document_controller.periodic()
                document_controller.periodic()
                self.assertEqual([sessions[0], sessions[2]], list(tabs_window.sessions))
                self.assertTrue(typing.cast(ScriptsDialog.RunScriptUISession, sessions[1]).is_closed)
                self.assertFalse(typing.cast(ScriptsDialog.RunScriptUISession, sessions[0]).is_closed)
                self.assertEqual(2, len(find_tab_widget().children))
                # the tab which took the place of the closed tab is current.
                self.assertEqual(1, find_tab_widget().current_index)
                # closing the last tab closes the window.
                close_button.on_clicked()
                document_controller.periodic()
                document_controller.periodic()
                close_button.on_clicked()
                document_controller.periodic()
                self.assertTrue(all(typing.cast(ScriptsDialog.RunScriptUISession, session).is_closed for session in sessions))
                self.assertNotIn(tabs_window, document_controller._dialogs)
            finally:
                if tabs_window in document_controller._dialogs:
                    tabs_window.request_close()

    def test_running_a_script_while_the_tabs_window_is_open_adds_a_tab(self):
        with TestContext.create_memory_context() as test_context, tempfile.TemporaryDirectory() as directory_str:
            document_controller = test_context.create_document_controller()
            script_path = pathlib.Path(directory_str) / "added.py"
            script_path.write_text("print('added')\n")
            ScriptsDialog.RunScriptDialog(document_controller, ScriptsDialog.RunScriptUISession(document_controller, "script0.py"))
            tabs_window = ScriptsDialog.tabify_run_script_dialogs(document_controller)
            scripts_dialog = ScriptsDialog.ScriptsDialog(document_controller)
            try:
                self.assertIs(tabs_window, scripts_dialog.run_script(str(script_path)))
                self.assertEqual(2, len(tabs_window.sessions))
                session = typing.cast(ScriptsDialog.RunScriptUISession, tabs_window.sessions[1])
                self.assertEqual(str(script_path), session.runner.script_path)
                self.assertFalse(any(isinstance(dialog, ScriptsDialog.RunScriptDialog) for dialog in document_controller._dialogs))
            finally:
                scripts_dialog.close_window()
                if tabs_window in document_controller._dialogs:
                    tabs_window.request_close()

    def test_removing_script_releases_its_undelete_log(self):
        # the leak check at the end of the test fails if the undelete log of the removed script is not released.
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            app = self._test_setup.app
            directory = pathlib.Path(directory_str)
            (directory / "script.py").write_text("print('hay')\n")
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                profile_context.profile.append_script_item(Profile.FileScriptItem(directory / "script.py"))
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                try:
                    dialog = ScriptsDialog.RunScriptDialog(document_controller)
                    try:
                        remove_button = typing.cast(UserInterface.PushButtonWidget, dialog.content.find_widget_by_id("remove"))
                        assert remove_button.on_clicked
                        dialog.scripts_list_widget.set_selected_index(0)
                        remove_button.on_clicked()
                        self.assertEqual([], dialog.scripts_list_widget.items)
                    finally:
                        dialog.close()
                finally:
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)

    def test_removing_script_while_filtered_keeps_scripts_the_filter_hides(self):
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            app = self._test_setup.app
            directory = pathlib.Path(directory_str)
            (directory / "needle.py").write_text("print('hay')\n")
            (directory / "other.py").write_text("print('hay')\n")
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                profile_context.profile.append_script_item(Profile.FileScriptItem(directory / "needle.py"))
                profile_context.profile.append_script_item(Profile.FileScriptItem(directory / "other.py"))
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                try:
                    dialog = ScriptsDialog.RunScriptDialog(document_controller)
                    try:
                        filter_widget = typing.cast(UserInterface.LineEditWidget, dialog.content.find_widget_by_id("filter"))
                        remove_button = typing.cast(UserInterface.PushButtonWidget, dialog.content.find_widget_by_id("remove"))
                        assert filter_widget.on_text_edited and remove_button.on_clicked
                        filter_widget.on_text_edited("needle")
                        dialog.scripts_list_widget.set_selected_index(0)
                        remove_button.on_clicked()
                        filter_widget.on_text_edited(str())
                        self.assertEqual(["other.py"], [item.basename for item in dialog.scripts_list_widget.items])
                    finally:
                        dialog.close()
                finally:
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)

    def test_favourite_folder_shows_subfolders_that_open_only_when_including_subfolders(self):
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            app = self._test_setup.app
            directory = pathlib.Path(directory_str)
            (directory / "top.py").write_text("print('hay')\n")
            (directory / "sub" / "inner").mkdir(parents=True)
            (directory / "sub" / "sub.py").write_text("print('hay')\n")
            (directory / "sub" / "inner" / "inner.py").write_text("print('hay')\n")
            (directory / "__pycache__").mkdir()
            # folders without scripts at any depth are not shown, while one with scripts only in a subfolder is.
            (directory / "empty").mkdir()
            (directory / "empty" / "notes.txt").write_text("hay\n")
            (directory / "nested_empty" / "inner").mkdir(parents=True)
            (directory / "nested_empty" / "inner" / "notes.txt").write_text("hay\n")
            (directory / "package").mkdir()
            (directory / "package" / "__init__.py").write_text("print('hay')\n")
            (directory / "outer" / "deep").mkdir(parents=True)
            (directory / "outer" / "deep" / "deep.py").write_text("print('hay')\n")
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                profile_context.profile.append_script_item(Profile.FolderScriptItem(directory, is_closed=False))
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                try:
                    dialog = ScriptsDialog.ScriptsDialog(document_controller)
                    try:
                        list_widget = dialog.favourites_list_widget
                        dialog.favourites_include_subfolders = False
                        self.assertEqual([directory.name, "top.py"], [item.basename for item in list_widget.items])
                        dialog.favourites_include_subfolders = True
                        self.assertEqual([directory.name, "outer", "sub", "top.py"], [item.basename for item in list_widget.items])
                        # open the subfolder by clicking its triangle.
                        sub_item = list_widget.items[2]
                        dialog.favourites_delegate.mouse_pressed_in_item(2, Geometry.IntPoint(x=sub_item.indent + 1, y=0), CanvasItem.KeyboardModifiers())
                        self.assertEqual([directory.name, "outer", "sub", "inner", "sub.py", "top.py"], [item.basename for item in list_widget.items])
                        self.assertEqual([0, 1, 1, 2, 2, 1], [item.indent_level for item in list_widget.items])
                        # the subfolder stays open when the list is updated, and when subfolders are hidden and shown.
                        dialog.favourites_include_subfolders = False
                        dialog.favourites_include_subfolders = True
                        self.assertEqual([directory.name, "outer", "sub", "inner", "sub.py", "top.py"], [item.basename for item in list_widget.items])
                    finally:
                        dialog.favourites_include_subfolders = False
                        dialog.close_window()
                finally:
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)

    def test_favourites_filter_finds_scripts_in_closed_subfolders_only_when_including_subfolders(self):
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            app = self._test_setup.app
            directory = pathlib.Path(directory_str)
            (directory / "top.py").write_text("print('hay')\n")
            (directory / "sub" / "inner").mkdir(parents=True)
            (directory / "sub" / "sub.py").write_text("print('hay')\n")
            (directory / "sub" / "inner" / "inner.py").write_text("print('needle')\n")
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                profile_context.profile.append_script_item(Profile.FolderScriptItem(directory))
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                try:
                    dialog = ScriptsDialog.ScriptsDialog(document_controller)
                    try:
                        list_widget = dialog.favourites_list_widget
                        dialog.favourites_include_subfolders = False
                        dialog.handle_favourites_filter_text_edited(list_widget, "needle")
                        self.assertEqual([], list(list_widget.items))
                        dialog.favourites_include_subfolders = True
                        self.assertEqual([directory.name, "sub", "inner", "inner.py"], [item.basename for item in list_widget.items])
                        # clearing the filter shows the subfolders closed again, as they were not opened.
                        dialog.handle_favourites_filter_text_edited(list_widget, str())
                        self.assertEqual([directory.name], [item.basename for item in list_widget.items])
                    finally:
                        dialog.favourites_include_subfolders = False
                        dialog.close_window()
                finally:
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)

    def test_subfolder_within_two_favourite_folders_opens_separately_in_each(self):
        with TestContext.MemoryProfileContext() as profile_context, tempfile.TemporaryDirectory() as directory_str:
            app = self._test_setup.app
            outer = pathlib.Path(directory_str) / "outer"
            (outer / "inner" / "lib").mkdir(parents=True)
            (outer / "inner" / "lib" / "deep.py").write_text("print('hay')\n")
            try:
                document_model = profile_context.create_document_model(auto_close=False)
                # the inner folder is a favourite of its own as well as a subfolder of the outer favourite.
                profile_context.profile.append_script_item(Profile.FolderScriptItem(outer, is_closed=False))
                profile_context.profile.append_script_item(Profile.FolderScriptItem(outer / "inner", is_closed=False))
                app._set_profile_for_test(profile_context.profile)
                document_controller = app.create_document_controller(document_model, "library")
                try:
                    dialog = ScriptsDialog.ScriptsDialog(document_controller)
                    try:
                        list_widget = dialog.favourites_list_widget
                        dialog.favourites_include_subfolders = True

                        def toggle(index: int) -> None:
                            item = list_widget.items[index]
                            dialog.favourites_delegate.mouse_pressed_in_item(index, Geometry.IntPoint(x=item.indent + 1, y=0), CanvasItem.KeyboardModifiers())

                        def shown() -> list[tuple[int, str]]:
                            return [(item.indent_level, item.basename) for item in list_widget.items]

                        self.assertEqual([(0, "inner"), (1, "lib"), (0, "outer"), (1, "inner")], shown())
                        # open the lib subfolder within the outer favourite.
                        toggle(3)
                        toggle(4)
                        self.assertEqual([(0, "inner"), (1, "lib"), (0, "outer"), (1, "inner"), (2, "lib"), (3, "deep.py")], shown())
                        # opening the lib subfolder of the inner favourite leaves the one within the outer favourite open.
                        toggle(1)
                        self.assertEqual([(0, "inner"), (1, "lib"), (2, "deep.py"), (0, "outer"), (1, "inner"), (2, "lib"), (3, "deep.py")], shown())
                        # closing the lib subfolder within the outer favourite leaves the one of the inner favourite open.
                        toggle(5)
                        self.assertEqual([(0, "inner"), (1, "lib"), (2, "deep.py"), (0, "outer"), (1, "inner"), (2, "lib")], shown())
                        # with the lib subfolder within the outer favourite selected, closing the one of the inner
                        # favourite keeps the selection on the same item without scrolling the list to it.
                        list_widget.set_selected_index(5)
                        with unittest.mock.patch.object(ListCanvasItem.ListCanvasItem, "make_selection_visible") as make_selection_visible:
                            toggle(1)
                        self.assertEqual([(0, "inner"), (1, "lib"), (0, "outer"), (1, "inner"), (2, "lib")], shown())
                        self.assertEqual({4}, dialog.favourites_selection.indexes)
                        make_selection_visible.assert_not_called()
                    finally:
                        dialog.favourites_include_subfolders = False
                        dialog.close_window()
                finally:
                    document_controller.close()
            finally:
                app._set_profile_for_test(None)


if __name__ == '__main__':
    unittest.main()

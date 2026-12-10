import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import queue_timing
from queue_timing import summarize


def histogram(n, draws, submits):
    return (f"\x1b[2m2026-01-01T12:00:00\x1b[0m framewaits: per frame over {n} frames, "
            f"draws and dispatches recorded: {draws}; ExecuteCommandLists begun: {submits}")


def wrapped(line, width=100):
    return [line[i:i + width] for i in range(0, len(line), width)]


class QueueTests(unittest.TestCase):
    def test_weighted_tail_and_truncated_bins(self):
        tail = "1 " + "0 " * 46 + "3"
        lines = [
            histogram(2, tail, tail),
            histogram(6, "1", "1 1"),
            "2026-01-01T12:00:01 framewaits: per frame over 2 frames: its calls as ms inside: "
            "ExecuteCommandLists 11 (1); the present 3 (1)",
        ]
        result = summarize(lines, "2026", "2027")
        self.assertEqual(result["approx_pct_submits_from_ms_47"], 30)
        self.assertEqual(result["execute_ms"], 11)
        self.assertEqual(result["duration_frames"]["execute_ms"], 2)
        self.assertIsNone(result["event_wait_ms"])

    def test_empty_side_and_exclusive_end(self):
        lines = [histogram(2, "", "0.2")]
        self.assertIsNone(summarize(lines, "2026", "2027")["approx_pct_records_from_ms_47"])
        with self.assertRaises(ValueError):
            summarize(lines, "2026", "2026-01-01T12:00:00")

    def test_a_zoned_interval_is_moved_to_utc(self):
        # frame_report takes these bounds; the same ones must select the same lines here.
        lines = [histogram(2, "1", "1")]  # at 12:00:00 UTC
        for start, end in (
            ("2026-01-01T09:00:00-03:00", "2026-01-01T09:00:01-03:00"),
            ("2026-01-01T12:00:00Z", "2026-01-01T12:00:01Z"),
            ("2026-01-01T13:00:00+01:00", "2026-01-01T13:00:00.5+01:00"),
        ):
            with self.subTest(start=start, end=end):
                self.assertEqual(summarize(lines, start, end)["histogram_frames"], 2)
        with self.assertRaises(ValueError):
            summarize(lines, "2026-01-01T12:00:00-03:00", "2026-01-01T12:00:01-03:00")

    def test_changed_layout(self):
        with self.assertRaises(ValueError):
            summarize([histogram(2, "1 " * 49, "0")], "2026", "2027")

    def test_wrapped_lines_are_joined_and_the_error_record_is_not(self):
        # Windows PowerShell 5.1 redirection writes a native program's first stderr line as
        # "larp.exe : <text>", wraps every line at the console width, and formats that first line as an
        # error record ("At line:1 char:...") before the rest of the output.
        tail = "1 " + "0 " * 46 + "3"
        physical = [
            "larp.exe : \x1b[2m2026-01-01T11:59:59\x1b[0m  INFO larp: build dev, console series-x",
            "At line:1 char:103",
            "+ & larp.exe ...",
            "    + CategoryInfo          : NotSpecified: (2026-01-01T11:59:59:String) [], RemoteException",
            "    + FullyQualifiedErrorId : NativeCommandError",
            " ",
        ]
        physical += wrapped(histogram(2, tail, tail))
        # A -File pipeline formats the record after the whole output instead.
        physical += ["At C:\\Users\\someone\\run.ps1:2 char:1", "+ & larp.exe ..."]
        result = summarize(physical, "2026", "2027")
        self.assertEqual(result["histogram_frames"], 2)
        self.assertEqual(result["approx_pct_submits_from_ms_47"], 75)

    def test_a_byte_order_mark_in_the_middle_does_not_hide_a_line(self):
        lines = [histogram(2, "1", "1"), "\ufeff" + histogram(3, "1", "1")]
        self.assertEqual(summarize(lines, "2026", "2027")["histogram_frames"], 5)

    def test_cli_reads_a_truncated_utf16_log(self):
        # Cutting the last UTF-16 code unit leaves a replacement character inside the last number.
        text = histogram(2, "1", "3") + "\r\n"
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "run.log"
            log.write_bytes(b"\xff\xfe" + text.encode("utf-16-le")[:-3])
            result = subprocess.run(
                [sys.executable, queue_timing.__file__, log, "2026-01-01T00:00:00", "2026-01-02T00:00:00"],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["histogram_frames"], 2)

    def test_cli_reads_a_log_whatever_its_byte_order_mark(self):
        # The launchers log through Windows PowerShell's Tee-Object, which writes UTF-16 LE with a mark.
        tail = "1 " + "0 " * 46 + "3"
        text = histogram(2, tail, tail) + "\r\n"
        logs = {
            "utf-8": text.encode("utf-8"),
            "utf-8 with a mark": b"\xef\xbb\xbf" + text.encode("utf-8"),
            "utf-16 le": b"\xff\xfe" + text.encode("utf-16-le"),
            "utf-16 be": b"\xfe\xff" + text.encode("utf-16-be"),
        }
        for name, data in logs.items():
            with self.subTest(log=name), tempfile.TemporaryDirectory() as folder:
                log = Path(folder) / "run.log"
                log.write_bytes(data)
                result = subprocess.run(
                    [sys.executable, queue_timing.__file__, log, "2026-01-01T00:00:00", "2026-01-02T00:00:00"],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                summary = json.loads(result.stdout)
                self.assertEqual(summary["histogram_frames"], 2)
                self.assertEqual(summary["approx_pct_submits_from_ms_47"], 75)


if __name__ == "__main__":
    unittest.main()

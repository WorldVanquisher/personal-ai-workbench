"""`rc.exiting_or_gone` reads /proc/PID/stat. A real process cannot be held in each state long enough to test the
branches (the state X, and PF_EXITING before the process is a zombie), so the text of the stat file is injected:
the live process of this test run stands for the recorded worker, and only what the kernel says about it changes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402

sys.path.insert(0, helpers.SWARM)
import rc  # noqa: E402
import wtlock  # noqa: E402

PF_EXITING = 0x4


def stat_text(state, flags, comm="python3"):
    """/proc/PID/stat as the kernel writes it: pid (comm) state ppid pgrp session tty_nr tpgid flags minflt ..."""
    after_comm = [state, "1", "2", "3", "4", "5", str(flags), "70", "80", "90"]
    return "%d (%s) %s\n" % (os.getpid(), comm, " ".join(after_comm))


class ExitingOrGoneStat(unittest.TestCase):
    def check(self, text_or_error, **kw):
        def read_stat(pid):
            self.assertEqual(pid, os.getpid())
            if isinstance(text_or_error, Exception):
                raise text_or_error
            return text_or_error
        return rc.exiting_or_gone(os.getpid(), wtlock.proc_start(os.getpid()), read_stat=read_stat, **kw)

    def test_an_ordinary_process_is_not_exiting(self):
        for state in ("R", "S", "D", "T", "t", "I"):
            with self.subTest(state=state):
                self.assertFalse(self.check(stat_text(state, 0x400000)))

    def test_a_zombie_is_exiting(self):
        self.assertTrue(self.check(stat_text("Z", 0)))

    def test_a_dead_process_state_is_exiting(self):
        self.assertTrue(self.check(stat_text("X", 0)))

    def test_pf_exiting_alone_is_exiting_even_while_the_state_is_still_running(self):
        for state in ("R", "S"):
            with self.subTest(state=state):
                self.assertTrue(self.check(stat_text(state, PF_EXITING)))
        self.assertTrue(self.check(stat_text("S", 0x400000 | PF_EXITING | 0x40)))

    def test_only_the_flag_bit_counts_not_the_neighbours(self):
        for flags in (0x1, 0x2, 0x8, 0x40, 0x400000, 0x7fffffff & ~PF_EXITING):
            with self.subTest(flags=hex(flags)):
                self.assertFalse(self.check(stat_text("S", flags)))

    def test_the_flags_are_the_seventh_field_after_the_name(self):
        # the six fields before it hold the bit too; the 8th and later must not be read as the flags
        text = "%d (python3) S %d %d %d %d %d 0 %d %d\n" % (os.getpid(), PF_EXITING, PF_EXITING, PF_EXITING,
                                                             PF_EXITING, PF_EXITING, PF_EXITING, PF_EXITING)
        self.assertFalse(self.check(text))

    def test_a_name_with_spaces_and_parentheses_does_not_shift_the_fields(self):
        for comm in ("a b", "x) S 1 2 3 4 5 4 (y", "(("):
            with self.subTest(comm=comm):
                self.assertTrue(self.check(stat_text("S", PF_EXITING, comm)))
                self.assertFalse(self.check(stat_text("S", 0, comm)))

    def test_an_unreadable_or_odd_stat_falls_back_to_whether_the_pid_is_alive(self):
        for bad in (OSError("gone"), FileNotFoundError(), "no brackets at all", "1 (x) S 1 2\n", "1 (x) S 1 2 3 4 5 zz\n"):
            with self.subTest(bad=repr(bad)):
                self.assertFalse(self.check(bad))  # this process is alive

    def test_a_pid_that_is_not_there_is_gone_without_reading_anything(self):
        def read_stat(pid):
            raise AssertionError("read the stat of a pid that is gone")
        self.assertTrue(rc.exiting_or_gone(os.getpid(), "not-the-start-time-of-this-process", read_stat=read_stat))


if __name__ == "__main__":
    unittest.main()

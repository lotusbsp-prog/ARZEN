import sys
import unittest

from arzen.config import Settings
from arzen.hotkey import (MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN,
                          HotkeyError, HotkeyListener, parse_hotkey, single_instance)


class ParseHotkeyTest(unittest.TestCase):
    def test_default(self):
        self.assertEqual(parse_hotkey(Settings().hotkey),
                         (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("A")))

    def test_variants(self):
        self.assertEqual(parse_hotkey("Ctrl + Shift + Space"),
                         (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x20))
        self.assertEqual(parse_hotkey("win+alt+f12")[1], 0x7B)
        self.assertEqual(parse_hotkey("win+alt+f12")[0] & MOD_WIN, MOD_WIN)
        self.assertEqual(parse_hotkey("alt+`")[1], 0xC0)
        self.assertEqual(parse_hotkey("ctrl+alt+1")[1], ord("1"))

    def test_errors(self):
        for bad in ["", "a", "ctrl+", "hyper+a", "ctrl+alt+없는키"]:
            with self.assertRaises(HotkeyError, msg=bad):
                parse_hotkey(bad)

    @unittest.skipIf(sys.platform == "win32", "Windows가 아닐 때의 동작")
    def test_non_windows(self):
        listener = HotkeyListener("ctrl+alt+a", lambda: None)
        self.assertFalse(listener.start())
        self.assertTrue(single_instance())
        listener.stop()  # 등록 안 됐어도 안전


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import programming_quote as quote


class QuoteTests(unittest.TestCase):
    def test_collection(self):
        entries = quote.load_quotes()
        self.assertGreaterEqual(len(entries), 250)
        self.assertEqual(len({entry[1] for entry in entries}), 50)
        self.assertEqual(len({entry[0] for entry in entries}), len(entries))

    def test_rotation_preserves_other_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "README.md"
            file.write_text("before\n" + quote.START + "\n" + quote.END + "\nafter\n",
                            encoding="utf-8")
            with patch.object(quote, "README", file):
                quote.update_quote()
                first = file.read_text(encoding="utf-8")
                quote.update_quote()
                second = file.read_text(encoding="utf-8")
            self.assertNotEqual(first, second)
            self.assertTrue(second.startswith("before\n"))
            self.assertTrue(second.endswith("\nafter\n"))
            self.assertIn("— <b>", second)
            self.assertIn("Quote collection</a>", second)

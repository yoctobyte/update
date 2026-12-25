"""The repository is public: a ticket must not carry contact details."""
import re
import unittest
from pathlib import Path

TICKETS = Path(__file__).parent.parent / "docs" / "tickets"


class Tickets(unittest.TestCase):
    def test_tickets(self):
        files = [p for p in TICKETS.rglob("*.md") if p.name != "README.md"]
        self.assertTrue(files)
        names = [p.name for p in files]
        self.assertEqual(len(names), len(set(names)), "a ticket is in two folders")
        for p in files:
            with self.subTest(p.name):
                text = p.read_text(encoding="utf-8")
                self.assertIn(p.parent.name, ("open", "done", "rejected"))
                self.assertRegex(p.name, r"^(bug|feature|chore|decide)-[a-z0-9-]+\.md$")
                self.assertRegex(text, r"\A# .+\n\n- Opened: \d{4}-\d\d-\d\d")
                self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.\w")
                self.assertNotRegex(text, r"(?<!\d)(?:\+31|0)[ -]?6(?:[ -]?\d){8}")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Rotate the profile quotation without scanning repositories."""
import os
import random
from html import escape
from pathlib import Path

README = Path(os.getenv("QUOTE_README", "README.md"))
QUOTES = Path(__file__).with_name("programming_quotes.txt")
START = "<!--START_SECTION:programming-quote-->"
END = "<!--END_SECTION:programming-quote-->"


def load_quotes():
    entries = [line.split("\t") for line in QUOTES.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    if (len(entries) < 2 or any(len(entry) != 4 or not all(entry) for entry in entries)
            or len({entry[0] for entry in entries}) != len(entries)):
        raise RuntimeError("Expected a nonempty collection of unique attributed quotes")
    return entries


def update_quote():
    entries = load_quotes()
    old = README.read_text(encoding="utf-8")
    if old.count(START) != 1 or old.count(END) != 1:
        raise RuntimeError("Missing or duplicate README quote markers")
    first, last = old.index(START) + len(START), old.index(END)
    if first >= last:
        raise RuntimeError("Reversed README quote markers")
    current = old[first:last]
    candidates = [entry for entry in entries if escape(entry[0]) not in current]
    quote, author, source, url = random.choice(candidates or entries)
    section = ('\n<p align="center">\n'
               f'  <i>"{escape(quote)}"</i><br/>\n'
               f'  <sub>— <b>{escape(author)}</b> · {escape(source)} · '
               f'<a href="{escape(url)}">Quote collection</a></sub>\n'
               '</p>\n')
    README.write_text(old[:first] + section + old[last:], encoding="utf-8")


if __name__ == "__main__":
    update_quote()

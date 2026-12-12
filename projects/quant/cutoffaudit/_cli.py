"""Keep caller paths and data out of command-line diagnostics."""

import argparse
from typing import NoReturn


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise ValueError("Invalid arguments")

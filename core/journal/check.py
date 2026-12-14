"""Validate a journal explicitly selected by the caller."""
import argparse
from . import loader
from .parser.printer import print_errors


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("filename")
    _, errors, _ = loader.load_file(args.parse_args().filename)
    if errors:
        print_errors(errors)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

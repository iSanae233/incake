"""Identify legacy encrypted inputs without launching a keyring agent."""
from pathlib import Path


def is_encrypted_file(path):
    file = Path(path)
    if file.suffix.lower() == ".gpg":
        return True
    if file.suffix.lower() == ".asc":
        with file.open("rb") as stream:
            return b"-----BEGIN PGP MESSAGE-----" in stream.read(1024)
    return False


def read_encrypted_file(path):
    raise ValueError("Encrypted journal requires a separately configured reader")

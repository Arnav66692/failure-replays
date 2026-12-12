"""Download only the official M4 files required for the requested evaluation phase."""

import argparse
import hashlib
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from m4_fit import REVISION, TRAIN_HASH, digest

# Git object IDs come from the pinned tree. CSV digests also check RAR extraction.
BLOBS = {
    "238.rar": (
        "Point Forecasts/submission-238.rar",
        "8e7f1499f217e02062275312e0630fa32275792f",
    ),
    "118.rar": (
        "Point Forecasts/submission-118.rar",
        "6dd646d81ada6a3fc04a9469429eee1009422c63",
    ),
    "train.csv": (
        "Dataset/Train/Hourly-train.csv",
        "8c30294d79ac2b2f4c71b2769b74057d86143fbf",
    ),
    "test.csv": (
        "Dataset/Test/Hourly-test.csv",
        "34fa4fbedbba8263e12d52f321a01235c23404d3",
    ),
    "ranks.xlsx": (
        "Evaluation and Ranks.xlsx",
        "6872d701afb0af8878d5559fd63243216b6317cd",
    ),
    "naive2.rar": (
        "Point Forecasts/submission-Naive2.rar",
        "959c91094c71f1991651fa34ebd5ade2f1c1063e",
    ),
    "snaive.rar": (
        "Point Forecasts/submission-sNaive.rar",
        "0c7c5ba64b810d5bc40c94cc93c92d9d9bd0fbfa",
    ),
}
CSV_HASHES = {
    "238.csv": "ceea2178a662c9078c9f5d5acbfa450bcf49438d92f3b2f5479b1b8784988c3c",
    "118.csv": "676d530a3f28171433930c2e5b6e031041507f447ee91764cd2a222cc6ae58df",
    "test.csv": "71a57fccb15e534d973626ada4fb87febf789e9317715b7cc6dd3b5f90db6f42",
    "train.csv": TRAIN_HASH,
    "naive2.csv": "f9610c625d6dee654ec458dcd07fb39373d065efc33b4f17d94c50b2aef00ef9",
    "snaive.csv": "0ac595794fb07630e3de817d983cec7cd745b64442128a315e77d99c7c8e239e",
}


def check_blob(name, content):
    # Recreate Git's blob identifier from bytes and length.
    header = f"blob {len(content)}\0".encode()
    if (
        hashlib.sha1(header + content, usedforsecurity=False).hexdigest()
        != BLOBS[name][1]
    ):
        raise ValueError(f"{name} differs from the pinned M4 archive")


def check_csv(path):
    if digest(path) != CSV_HASHES[path.name]:
        raise ValueError(f"{path.name} has an unexpected checksum")


def unpack(archive, source):
    output = archive.with_suffix(".csv")
    if not output.exists():
        tool = shutil.which("bsdtar")
        if tool is None:
            raise RuntimeError("bsdtar is needed to read official forecast archives")
        member = Path(source).with_suffix(".csv").name
        content = subprocess.check_output([tool, "-xOf", str(archive), member])
        if hashlib.sha256(content).hexdigest() != CSV_HASHES[output.name]:
            raise ValueError(f"unexpected {member} content")
        with output.open("xb") as stream:
            stream.write(content)
    check_csv(output)


def fetch(folder, train_only):
    folder.mkdir(parents=True, exist_ok=True)
    for name, (source, _) in BLOBS.items():
        if train_only and name != "train.csv":
            continue
        path = folder / name
        if path.exists():
            check_blob(name, path.read_bytes())
        else:
            url = f"https://raw.githubusercontent.com/Mcompetitions/M4-methods/{REVISION}/{quote(source)}"
            with urlopen(url, timeout=90) as stream:
                content = stream.read()
            check_blob(name, content)
            with path.open("xb") as stream:
                stream.write(content)
        if path.suffix == ".rar":
            unpack(path, source)
        print(name, digest(path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--train-only", action="store_true")
    args = parser.parse_args()
    fetch(args.folder, args.train_only)

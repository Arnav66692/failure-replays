"""Fetch only fixed public data, never store raw observations in the deliverable."""

import hashlib
from pathlib import Path
from urllib.request import urlopen

SOURCES = {
    "gaia": (
        (
            "https://raw.githubusercontent.com/astropy/astroquery/"
            "6d9da23081aaa72549e665c18f330bdbda86ed14/astroquery/gaia/tests/data/"
            "1710099405832VAL-result.vot"
        ),
        "bb5b768d625bf7efcd0cdf929b9e062ac6916ebffd28762955ea4ce792438788",
    ),
    "tess": (
        (
            "https://raw.githubusercontent.com/lightkurve/lightkurve/"
            "f762d52b09f0e928b691e4a5700dcb849fcbcb27/tests/data/"
            "test-lc-tess-pimen-100-cadences.fits"
        ),
        "7577c14d6eef06d5c09c0f3d9521e8e756eea584bcc91ac407fd3d090e5979a1",
    ),
}


def load(cache, product, *, fetch=False):
    url, digest = SOURCES[product]
    path = Path(cache) / digest
    if path.exists():
        data = path.read_bytes()
    elif fetch:
        with urlopen(url, timeout=30) as response:
            data = response.read(1024 * 1024)
    else:
        raise FileNotFoundError(f"Missing {product} snapshot. Use --fetch once.")
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected {product} snapshot digest")
    if fetch and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return data

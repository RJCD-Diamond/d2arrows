import re
from datetime import UTC, datetime
from pathlib import Path

_PATTERN = re.compile(r"^([a-zA-Z]+)(\d+)-(\d+)$")


def split_instrument_session(instrument_session: str) -> tuple[str, int, int]:
    """
    Split instrument_session like:
        cm12345-1
        cy45322-2
        mx93438-5

    Returns:
        (prefix, id_number, suffix_number)

    Raises:
        ValueError if the format is invalid.
    """
    match = _PATTERN.fullmatch(instrument_session.strip())
    if not match:
        raise ValueError(
            f"Invalid format: {instrument_session!r} - must be like: cm12345-1"
        )

    proposal_code, proposal_number, visit_number = match.groups()
    return proposal_code, int(proposal_number), int(visit_number)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def get_filenumber_from_filepath(filepath: str) -> int:
    """Try to get a filenumber from the filepath
    Raises if it doesn't fine a filenumber

    """
    filename = Path(filepath).stem

    matches = re.findall(r"\d+", filename)

    if not matches:
        raise ValueError(f"No number found in filename: {filename}")

    return int(matches[-1])


def get_instrument_session_from_filepath(filepath: str) -> str:
    """
    Extract the INSTRUMENT_SESSION component from a file path.

    Expects: /dls/BEAMLINE/data/YEAR/INSTRUMENT_SESSION/...

    Returns the instrument session string, e.g. "cm12345-1"

    Raises if the path doesn't find a instrument sesh.
    """
    parts = Path(filepath).parts

    # Regex for each relevant path segment
    beamline_re = re.compile(r"^[a-zA-Z]\d+(-\d+)?$")
    year_re = re.compile(r"^\d{4}$")
    session_re = re.compile(r"^[a-zA-Z]{2}\d+-\d+$")

    # Find 'dls' as an anchor, then walk forward from there
    try:
        dls_index = next(i for i, p in enumerate(parts) if p.lower() == "dls")
    except StopIteration as e:
        raise ValueError(f"Path does not contain a 'dls' root: {filepath!r}") from e

    try:
        beamline = parts[dls_index + 1]
        data_segment = parts[dls_index + 2]
        year = parts[dls_index + 3]
        instrument_session = parts[dls_index + 4]
    except IndexError as e:
        raise ValueError(
            f"Path is too short to contain expected structure: {filepath!r}, {e}"  # noqa
        ) from e

    if not beamline_re.match(beamline):
        raise ValueError(f"Unexpected BEAMLINE format: {beamline!r}")

    if data_segment.lower() != "data":
        raise ValueError(f"Expected 'data' segment, got: {data_segment!r}")

    if not year_re.match(year):
        raise ValueError(f"Unexpected YEAR format: {year!r}")

    if not session_re.match(instrument_session):
        raise ValueError(
            f"Unexpected INSTRUMENT_SESSION format: {instrument_session!r}"
        )

    return instrument_session

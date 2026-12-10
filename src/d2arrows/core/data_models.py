import base64
import binascii
import io
from typing import TYPE_CHECKING, Literal, Self

import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator

from d2arrows.utils import (
    get_filenumber_from_filepath,
    get_instrument_session_from_filepath,
)

PLOT_TYPES = Literal["scatter", "line", "line+markers"]
IMAGE_PLOT_TYPES = Literal["heatmap", "contour", "contourf"]
DATA_TYPES = Literal["pxrd", "gr", "fq", "sq", "iq"]

if TYPE_CHECKING:
    from pathlib import Path

    import numpy as np


class XYEData(BaseModel):
    """A single 1D trace: x, y and optional y errors."""

    title: str
    x: list[float]
    y: list[float]
    e: list[float] | None = None
    filepath: str | None = None

    @model_validator(mode="after")
    def _check_lengths(self) -> Self:
        if not self.x:
            raise ValueError("x must contain at least one point")
        if len(self.x) != len(self.y):
            raise ValueError(
                f"x and y must be the same length (got {len(self.x)} and {len(self.y)})"
            )
        if self.e is not None and len(self.e) != len(self.x):
            raise ValueError(
                f"e must be the same length as x (got {len(self.e)} and {len(self.x)})"
            )
        return self


class WorkflowInfo(BaseModel):
    name: str
    instrument_session: str  # also called namespace in workflows syntax
    uid: str

    @property
    def workflow_url(self) -> str:

        return f"https://workflows.diamond.ac.uk/workflows/{self.instrument_session}/{self.instrument_session}:{self.name}:{self.uid}"


class PlotMetadata(BaseModel):
    """Provenance shared by every plot type (1D and 2D).

    Axis labels live on each plot class, since which axes exist depends on it.
    """

    filepath: str | None = None
    # explicit override for get_filenumber() - usually left unset and derived
    # from filepath instead
    filenumber: int | None = None
    # explicit override for get_instrument_session() - usually left unset and
    # derived from filepath instead
    instrument_session: str | None = None
    data_type: DATA_TYPES | str | None = None
    # replace an existing plot that has the same title rather than adding a
    # new one - useful for live scans that push repeated updates of one trace
    upsert: bool = False
    workflow_info: WorkflowInfo | None = None

    def get_instrument_session(self) -> str | None:
        """Return instrument session if its not none, otherwise
        try and determine it from the filepath"""

        if self.instrument_session is not None:
            return self.instrument_session
        elif self.filepath is not None:
            try:
                return get_instrument_session_from_filepath(self.filepath)
            except ValueError:
                # filepath doesn't match the expected /dls/BEAMLINE/data/YEAR/SESSION
                # shape - not every plot has a Diamond-style path, so this is
                # expected rather than exceptional
                return None
        else:
            return None

    def get_filenumber(self) -> int | None:
        if self.filenumber is not None:
            return self.filenumber
        elif self.filepath is not None:
            try:
                return get_filenumber_from_filepath(self.filepath)
            except ValueError:
                # there is no filenumber in the filepath or no
                return None
        else:
            return None


class DataPlot(XYEData, PlotMetadata):
    """An :class:`XYEData` trace plus everything needed to plot and locate it.

    This is what actually gets drawn - as opposed to ``XYEData``, which is
    just the numbers.
    """

    # axis labels for the frontend, e.g. "2θ / °" and "Intensity / counts"
    x_label: str | None = None
    y_label: str | None = "Intensity (Arb. Units)"
    plot_type: PLOT_TYPES = Field(default="line")


class FittedDataPlot(DataPlot):
    """A :class:`DataPlot` with a fit: a calculated curve sharing ``x`` with
    the observed data, plus the difference, background and reflection-marker
    curves conventionally drawn alongside it (as in a Rietveld refinement
    plot)."""

    calc: list[float]
    diff: list[float] | None = None
    background: list[float] | float | None = None
    markers: list[float] | None = None

    @property
    def obs(self):
        return self.y

    @property
    def difference(self) -> list[float]:
        """returns obs-calc"""
        if self.diff is not None:
            return self.diff
        else:
            difference = np.array(self.y) - np.array(self.calc)
            return difference.tolist()


NPY_TYPE = "application/x-npy"
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", NPY_TYPE}

_FORMAT_INFO = {  # fmt -> (Pillow format, content type, extension)
    "png": ("PNG", "image/png", ".png"),
    "jpeg": ("JPEG", "image/jpeg", ".jpg"),
    "webp": ("WEBP", "image/webp", ".webp"),
}

ALLOWED_IMAGE_EXPORT_TYPES = Literal["png", "jpeg", "webp", "npy", "jpg"]

MAX_BYTES = 10 * 1024 * 1024  # 10 MB decoded


def _fit_dtype(
    arr: "np.ndarray", allow_16bit: bool, fmt: str, clip: bool = False
) -> "np.ndarray":
    """Cast an integer array to uint8 (or uint16 if allowed).

    Lossless when every value fits; otherwise raise, or saturate if clip=True.
    """
    import numpy as np

    if arr.dtype == np.uint8 or (allow_16bit and arr.dtype == np.uint16):
        return arr
    limit = "uint16 (0-65535)" if allow_16bit else "uint8 (0-255)"
    if not np.issubdtype(arr.dtype, np.integer):
        raise ValueError(
            f"dtype {arr.dtype} can't be stored as {fmt} (max {limit}); "
            "scale/convert it yourself or use fmt='npy'"
        )
    lo, hi = (int(arr.min()), int(arr.max())) if arr.size else (0, 0)
    if clip and (lo < 0 or hi > (65535 if allow_16bit else 255)):
        top = 65535 if allow_16bit else 255
        return np.clip(arr, 0, top).astype(np.uint16 if allow_16bit else np.uint8)
    if lo >= 0 and hi <= 255:
        return arr.astype(np.uint8)
    if allow_16bit and lo >= 0 and hi <= 65535:
        return arr.astype(np.uint16)
    raise ValueError(
        f"{arr.dtype} values range {lo}..{hi}, which doesn't fit {fmt} "
        f"(max {limit}); use fmt='npy' to keep the data exactly, "
        "or clip=True to saturate out-of-range values"
    )


class ImageData(BaseModel):
    filename: str = Field(..., examples=["photo.jpg"])
    content_type: str = Field(..., examples=["image/jpeg"])
    data: str = Field(..., description="Base64-encoded image bytes")
    caption: str | None = None

    @field_validator("content_type")
    @classmethod
    def check_type(cls, v: str) -> str:
        if v not in ALLOWED_TYPES:
            raise ValueError(f"unsupported content_type {v!r}")
        return v

    @field_validator("data")
    @classmethod
    def check_base64(cls, v: str) -> str:
        # Strip an optional data-URL prefix like "data:image/png;base64,"
        if v.startswith("data:") and "," in v:
            v = v.split(",", 1)[1]
        try:
            raw = base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError("data is not valid base64") from e
        if len(raw) > MAX_BYTES:
            raise ValueError(f"image exceeds {MAX_BYTES} bytes")
        return v

    def to_bytes(self) -> bytes:
        return base64.b64decode(self.data)

    @classmethod
    def from_file(
        cls, path: str, content_type: str, caption: str | None = None
    ) -> "ImageData":
        from pathlib import Path

        p = Path(path)
        return cls(
            filename=p.name,
            content_type=content_type,
            data=base64.b64encode(p.read_bytes()).decode("ascii"),
            caption=caption,
        )

    @classmethod
    def from_array(
        cls,
        arr: "np.ndarray",
        fmt: ALLOWED_IMAGE_EXPORT_TYPES = "png",
        filename: str | None = None,
        caption: str | None = None,
        quality: int = 90,
        clip: bool = False,
    ) -> "ImageData":
        """Build a payload from a NumPy array.

        fmt="png"  lossless; uint8 (gray/RGB/RGBA) or uint16 grayscale.
        fmt="jpeg" / "webp"  lossy; uint8 only.
        Other integer dtypes (uint32, int64...) are cast down losslessly when every
        value fits; to_array() then returns the smaller dtype.
        clip=True saturates out-of-range integers to the format max (e.g. detector
        mask values of 2**32-1 become 65535) instead of raising.
        fmt="npy"  exact dtype and shape preserved (floats, uint32, 3D stacks...).
        """
        import numpy as np

        arr = np.asarray(arr)
        buf = io.BytesIO()

        if fmt == "npy":
            np.save(buf, arr, allow_pickle=False)
            content_type, ext = NPY_TYPE, ".npy"
        else:
            from PIL import Image

            if fmt not in _FORMAT_INFO:
                raise ValueError(f"unknown fmt {fmt!r}")
            pil_fmt, content_type, ext = _FORMAT_INFO[fmt]

            if arr.ndim == 3 and arr.shape[2] == 1:
                arr = arr[:, :, 0]
            ok_shape = arr.ndim == 2 or (arr.ndim == 3 and arr.shape[2] in (3, 4))
            if not ok_shape:
                raise ValueError(f"shape {arr.shape} is not an image; use fmt='npy'")
            arr = _fit_dtype(
                arr, allow_16bit=(fmt == "png" and arr.ndim == 2), fmt=fmt, clip=clip
            )
            img = Image.fromarray(np.ascontiguousarray(arr))
            if fmt == "jpeg" and img.mode == "RGBA":
                raise ValueError("JPEG has no alpha channel; use png or drop alpha")
            save_kwargs = {"quality": quality} if fmt in ("jpeg", "webp") else {}
            img.save(buf, format=pil_fmt, **save_kwargs)

        return cls(
            filename=filename or f"image{ext}",
            content_type=content_type,
            data=base64.b64encode(buf.getvalue()).decode("ascii"),
            caption=caption,
        )

    def to_file(
        self, path: "str | Path", overwrite: bool = True, clip: bool = False
    ) -> "Path":
        """Write the image to a full file path, e.g. "out/frame_001.png".

        The extension picks the format (.png, .jpg/.jpeg, .webp, .npy). If it matches
        the payload's format the bytes are written unchanged; otherwise the data is
        converted (same rules as from_array; clip is passed through).
        Parent directories are created if needed.
        """
        from pathlib import Path

        dest = Path(path)
        ext = dest.suffix.lower()

        format = ext.replace(".", "")

        if (format not in ALLOWED_IMAGE_EXPORT_TYPES) or (
            format not in _FORMAT_INFO.keys()
        ):
            raise ValueError(
                f"{str(path)!r} needs a file extension, "
                "one of: {ALLOWED_IMAGE_EXPORT_TYPES}"
            )
        if dest.is_dir():
            raise IsADirectoryError(dest)
        if dest.exists() and not overwrite:
            raise FileExistsError(dest)

        fmt = format
        target_type = NPY_TYPE if fmt == "npy" else _FORMAT_INFO[fmt][1]
        if target_type == self.content_type:
            raw = self.to_bytes()
        else:
            raw = type(self).from_array(self.to_array(), fmt=fmt, clip=clip).to_bytes()  # type: ignore

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        return dest

    def to_array(self) -> "np.ndarray":
        """Decode the payload back into a NumPy array."""
        import numpy as np

        raw = io.BytesIO(self.to_bytes())
        if self.content_type == NPY_TYPE:
            return np.load(raw, allow_pickle=False)
        from PIL import Image

        with Image.open(raw) as img:
            return np.asarray(img)


# class UploadResult(BaseModel):
#     filename: str
#     size_bytes: int
#     saved_to: str


class ImagePlot(PlotMetadata):
    """A 2D intensity map: an :class:`ImageData` plus the axes it sits on.

    ``image`` holds the intensities (z) with shape (len(y), len(x)): rows run
    along y and columns along x. For example a stack of diffraction patterns
    has x = 2θ, y = temperature and z = intensity. Leave ``x`` or ``y`` unset
    to plot against pixel index.
    """

    title: str
    image: ImageData
    x: list[float] | None = None
    y: list[float] | None = None
    # axis labels, e.g. "2θ / °", "Temperature / K" and "Intensity / counts"
    x_label: str | None = None
    y_label: str | None = None
    z_label: str | None = "Intensity (Arb. Units)"
    plot_type: IMAGE_PLOT_TYPES = "heatmap"

    @model_validator(mode="after")
    def _check_axes(self) -> Self:
        arr = self.image.to_array()
        if arr.ndim not in (2, 3):
            raise ValueError(f"image must be 2D, got shape {arr.shape}")
        n_rows, n_cols = arr.shape[:2]
        if self.x is not None and len(self.x) != n_cols:
            raise ValueError(
                f"x must have one value per image column (got {len(self.x)}, "
                f"image has {n_cols} columns)"
            )
        if self.y is not None and len(self.y) != n_rows:
            raise ValueError(
                f"y must have one value per image row (got {len(self.y)}, "
                f"image has {n_rows} rows)"
            )
        return self

    @classmethod
    def from_arrays(
        cls,
        z: np.ndarray,
        x: "np.ndarray | list[float] | None" = None,
        y: "np.ndarray | list[float] | None" = None,
        title: str = "image",
        fmt: ALLOWED_IMAGE_EXPORT_TYPES = "npy",
        **kwargs,
    ) -> "ImagePlot":
        """Build from NumPy arrays; z has shape (len(y), len(x)).

        fmt="npy" (default) keeps float intensities exactly; "png" is much
        smaller but only takes integers that fit uint8/uint16.
        Other keyword arguments (x_label, y_label, z_label, plot_type...) are
        passed through.
        """

        return cls(
            title=title,
            image=ImageData.from_array(z, fmt=fmt),
            x=None if x is None else np.asarray(x, dtype=float).tolist(),
            y=None if y is None else np.asarray(y, dtype=float).tolist(),
            **kwargs,
        )

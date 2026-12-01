"""Artwork intake: an uploaded SVG, PDF, PNG or JPG becomes clean, measurable artwork.

Uploads are untrusted client files, and nothing here reads anything outside the file itself:
- the type comes from the file's first bytes, and its name must agree;
- SVG is sanitised in pipeline._intake: no DTD reaches the parser (Illustrator's plain namespace entities are expanded
  by us); scripts, event handlers, foreign elements and every external reference are stripped;
- the native parsers run in child processes with a timeout, a memory cap (a Windows job object; on macOS, which
  refuses every rlimit, a supervisor process (pipeline._supervise) reads the child's memory footprint every
  MEMORY_POLL_S and kills it past the cap;
  RLIMIT_AS elsewhere), a size cap on their reply and no keys in their environment: resvg (a deep <use> chain
  overflows its stack on Windows; a filter
  over a huge region asks for gigabytes) and MuPDF (a 1.5 KB PDF can keep it busy for minutes; a 2 KB one can hold a
  625 MP inline picture);
- raster sizes are checked from headers before a pixel is decoded (decompression bombs): uploads, images embedded in
  an SVG, and every image, soft mask, JPX codestream and inline picture on a PDF's page 1, as one running total;
- a picture inside an SVG or PDF makes it raster artwork, because CLAUDE.md composites only from real vector files.
  A PDF page that is mostly one picture (a scan, even under an invisible OCR layer) is that picture.

Pure file and pixel work: no registry, no studio, no network, no spend.
"""
from __future__ import annotations

import functools
import io
import json
import os
import re
import subprocess
import sys
import signal
import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from ._intake import (  # noqa: F401  (re-exported: callers import intake names from pipeline.artwork)
    BAD_IMAGE, BAD_PDF, BAD_SVG, BG_KEPT, BG_REMOVED, BOM, CORNER_TOLERANCE, EMBEDDED_PICTURE, EMPTY, INK_SAMPLE_PIXELS,
    JPEG_MAGIC, KMEANS_SAMPLE, LIVE_TEXT, MAX_COLOURS, MAX_ENTITY_CHARS, MAX_ENTITY_NAME_CHARS, MAX_PIXELS,
    MAX_RENDER_ZOOM, MAX_SVG_DEPTH, MAX_SVG_ELEMENTS, MAX_SVG_ENTITIES, MAX_UPLOAD_BYTES, MERGE_DE, MIN_PPI, MIN_SHARE,
    MISMATCH, NO_ART, PDF_LOCKED, PDF_PAD, PDF_PAGES, PDF_RASTER_COVER, PDF_SLOW, PICTURE_PX, PNG_MAGIC, PREVIEW_PX,
    RASTER_WIDTH, SOLID_ALPHA, TOO_BIG, TOO_MANY_PIXELS, WRONG_TYPE, ArtworkError, clean_svg, open_image, png_pixels,
    svg_has_picture,
)
from .colour import de2000, hex_to_rgb, rgb_to_hex, srgb_to_lab

RENDER_BOX = (RASTER_WIDTH, 4 * RASTER_WIDTH)  # resvg fits the art inside 1200 x 4800 (at most 5.76 MP)
RENDER_TIMEOUT_S = 60
PDF_TIMEOUT_S = 30
# remove_background records the colour it cleared in the image's info under this key; ink_profile drops any ink this
# close to it (an enclosed counter, the inside of an "O", keeps the background colour but is no ink: final review M5)
REMOVED_BACKGROUND = "csc_removed_background"
BACKGROUND_INK_DE = 8.0  # ΔE2000; or within CORNER_TOLERANCE on every channel
# Each child's memory cap: committed memory on Windows (job object) and with RLIMIT_AS; on macOS the physical
# footprint, memory the child has touched. Ordinary work peaks far below (see the task report).
CHILD_MEMORY_MB = 1024
# macOS has no working process memory limit (setrlimit refuses RLIMIT_AS, RLIMIT_DATA and RLIMIT_RSS), so a supervisor
# process (pipeline._supervise) reads the child's footprint this often and kills it past the cap. It is a frequent
# check, not a hard wall: a child can overshoot by what it touches in one interval (about 100 MB measured) before it is
# stopped. The supervisor does nothing else, so work in the studio can't stall its checks.
MEMORY_POLL_S = 0.01
LIBPROC_PATH = "/usr/lib/libSystem.B.dylib"  # exports proc_pid_rusage (checked on macOS 26.6; libproc is in libSystem)
REPLY_SLACK_BYTES = 16 * 1024 * 1024  # room in a child's reply for the preview PNG and the header


def _reply_cap() -> int:
    """What a child may send back: a raster at MAX_PIXELS, at most 4 bytes a pixel as PNG, plus REPLY_SLACK_BYTES.
    Sized from the pixel limit, so an honest photo scan's PNG (a 33.7 MP photo makes 73.6 MB) still fits."""
    return 4 * MAX_PIXELS + REPLY_SLACK_BYTES


def _memory_guard(fn):
    """Running out of memory anywhere in intake is a plain refusal, not a crash."""
    @functools.wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except MemoryError:
            raise ArtworkError(TOO_MANY_PIXELS) from None
        except cv2.error as e:  # OpenCV reports its own allocation failures
            if "memory" in str(e).lower():
                raise ArtworkError(TOO_MANY_PIXELS) from None
            raise
    return guarded


# --- sniff --------------------------------------------------------------------------------------

EXTENSIONS = {"svg": "svg", "pdf": "pdf", "png": "png", "jpg": "jpeg", "jpeg": "jpeg"}
# Possessive quantifiers and disjoint alternatives: a hostile file can't make these backtrack for hours
# (test_hostile_text_cannot_stall_the_parsers).
_PROLOG_ITEM = re.compile(r"\s*+(?:<\?.*?\?>|<!--.*?-->|<!DOCTYPE(?:[^\[>]++|\[[^\]]*+\])*+>)", re.S | re.I)
_SVG_START = re.compile(r"\s*+<(?:[A-Za-z_][\w.-]*+:)?svg[\s/>]")


def _starts_with_svg(text: str) -> bool:
    """Whether the first element, after the prolog and comments, is svg."""
    text = text.removeprefix(BOM)
    pos = 0
    while (m := _PROLOG_ITEM.match(text, pos)) and m.end() > pos:
        pos = m.end()
    return _SVG_START.match(text, pos) is not None


def _looks_like_svg(data: bytes) -> bool:
    try:
        return _starts_with_svg(data.decode("utf-8"))
    except UnicodeDecodeError:
        return False


def _svg_in_another_encoding(data: bytes) -> bool:
    """An SVG in UTF-16 or UTF-32 (by its byte-order mark) or in an 8-bit encoding: an SVG we can't accept, not a
    misnamed file."""
    if data[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        encoding = "utf-32"
    elif data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encoding = "utf-16"
    else:
        encoding = "latin-1"
    try:
        return _starts_with_svg(data.decode(encoding))
    except UnicodeDecodeError:
        return False


def _content_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(PNG_MAGIC):
        return "png"
    if data.startswith(JPEG_MAGIC):
        return "jpeg"
    return "svg" if _looks_like_svg(data) else None


def sniff(data: bytes, filename: str) -> str:
    """"svg", "pdf", "png" or "jpeg", from the first bytes; the file name's extension must agree."""
    if not data:
        raise ArtworkError(EMPTY)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ArtworkError(TOO_BIG)
    name = re.split(r"[\\/]", filename or "")[-1]
    claimed = EXTENSIONS.get(name.rsplit(".", 1)[1].lower()) if "." in name else None
    if claimed is None:
        raise ArtworkError(WRONG_TYPE)
    content = _content_type(data)
    if content != claimed:
        if claimed == "svg" and content is None and _svg_in_another_encoding(data):
            raise ArtworkError(BAD_SVG)
        raise ArtworkError(MISMATCH)
    return claimed


# --- child processes ----------------------------------------------------------------------------

# A child gets only what Python and the font lookup need: never the keys python-dotenv put in os.environ.
_CHILD_ENV_KEYS = ("SYSTEMROOT", "WINDIR", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME",
                   "XDG_DATA_DIRS", "PATH", "TEMP", "TMP")
_REPO = str(Path(__file__).resolve().parent.parent)
# Every child starts with this. It caps the process's committed memory: on Windows a job object (jobs nest on Windows
# 8+), and a child that can't be capped exits at once with code 70, which the parent reports like a crash (BAD_SVG or
# BAD_PDF), so no child ever reads a file uncapped. On macOS a supervisor process caps it instead (pipeline._supervise:
# the file is sent only once the child's footprint can be read). Elsewhere RLIMIT_AS, best-effort. Then the real stdout carries only
# our reply, and anything a library prints goes to stderr.
_CHILD_PRELUDE = '''\
import os, sys
if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes
        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]
        class _Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateJobObjectW.restype = wintypes.HANDLE
        _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        _k32.GetCurrentProcess.restype = wintypes.HANDLE
        _job, _limits = _k32.CreateJobObjectW(None, None), _Extended()
        _limits.BasicLimitInformation.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        _limits.ProcessMemoryLimit = __CAP__
        _capped = bool(_job and _k32.SetInformationJobObject(_job, 9, ctypes.byref(_limits), ctypes.sizeof(_limits))
                       and _k32.AssignProcessToJobObject(_job, _k32.GetCurrentProcess()))
    except Exception:
        _capped = False
    if not _capped:
        sys.stderr.write("memory cap not applied; refusing to run\\n")
        sys.stderr.flush()
        os._exit(70)
elif sys.platform != "darwin":  # macOS refuses every rlimit; there the parent watches the footprint (_run_child)
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (__CAP__, __CAP__))
    except Exception:
        sys.stderr.write("memory cap not applied\\n")
out = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)
sys.stdout = sys.stderr
'''
_RENDER_CHILD = (
    "import resvg_py\n"
    "svg = sys.stdin.buffer.read().decode('utf-8')\n"
    "out.write(bytes(resvg_py.svg_to_bytes(svg_string=svg, width=int(sys.argv[1]), height=int(sys.argv[2]))))\n"
    "out.flush()\n"
)
_PDF_CHILD = (
    "sys.path.insert(0, sys.argv[1])\n"
    "from pipeline._pdf_child import main\n"
    "main(sys.stdin.buffer.read(), sys.argv[2], out)\n"
)
_PIPE_CHUNK = 1 << 16
_ERR_TAIL = 8192  # how much of a child's stderr is kept: enough to tell an allocation failure from a crash


@dataclass
class _ChildRun:
    returncode: int
    out: bytearray  # the reply, at most _reply_cap() bytes
    err: bytes  # the end of stderr
    overflow: bool  # the child tried to send more than _reply_cap() bytes and was stopped
    memory_killed: bool = False  # macOS: the supervisor saw its footprint pass the cap and killed it
    uncapped: bool = False  # macOS: the supervisor couldn't watch it, so it was killed (before getting the file, if
    #                         that was at the first reading); reported like a crash

    def out_of_memory(self) -> bool:
        """Python (MemoryError) and Rust ("memory allocation of N bytes failed") both say so on stderr; on macOS
        the supervisor's kill past the cap says so too (that child never gets to print anything)."""
        return self.memory_killed or b"MemoryError" in self.err or b"memory allocation of" in self.err


_SUPERVISOR = ("import sys\nsys.path.insert(0, sys.argv[1])\nfrom pipeline import _supervise\n"
               "sys.exit(_supervise.main(sys.argv[2:]))\n")


SUPERVISOR_GRACE_S = 5  # the supervisor's own deadline is the parent's timeout plus this, for when the studio dies


def _child_command(code: str, args: list[str], timeout: float) -> list[str]:
    """The command for one intake child. On macOS it runs under the memory supervisor (pipeline._supervise), which
    caps it, watches that this process is still its parent, and has its own deadline; elsewhere the prelude caps it
    from the inside."""
    prelude = _CHILD_PRELUDE.replace("__CAP__", str(CHILD_MEMORY_MB * 1024 * 1024))
    child = [sys.executable, "-I", "-c", prelude + code, *args]
    if sys.platform != "darwin":
        return child
    return [sys.executable, "-I", "-c", _SUPERVISOR, _REPO, str(CHILD_MEMORY_MB * 1024 * 1024), str(MEMORY_POLL_S),
            LIBPROC_PATH, str(os.getpid()), str(timeout + SUPERVISOR_GRACE_S), "--", *child]


def _run_child(code: str, args: list[str], data: bytes, timeout: float) -> _ChildRun:
    """Run `code` (after the prelude) in a child Python: -I keeps PYTHON* variables and the current folder out of it.

    Its stdout is read up to _reply_cap() bytes (past that the child is killed), the end of its stderr is kept, and
    the whole run is bounded by `timeout` (TimeoutExpired after the child is killed). If the studio itself dies
    mid-call, the child is orphaned until its own work or its memory cap ends it; that is accepted (on macOS the
    supervisor sees its parent go and kills the child).

    On macOS the child runs under pipeline._supervise in its own process group: the supervisor sends the file only
    after its first footprint reading, kills the child past CHILD_MEMORY_MB (memory_killed, exit KILLED_FOR_MEMORY)
    and kills it when it can't watch it (uncapped, exit UNWATCHABLE). Every kill here (timeout, reply overflow)
    takes the whole group, so no child outlives its supervisor."""
    from . import _supervise
    env = {k: os.environ[k] for k in _CHILD_ENV_KEYS if k in os.environ}
    out, err, overflow, cap = bytearray(), bytearray(), threading.Event(), _reply_cap()
    supervised = sys.platform == "darwin"
    with subprocess.Popen(_child_command(code, args, timeout), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, start_new_session=supervised) as proc:

        def kill() -> None:
            if not supervised:
                proc.kill()
                return
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # the supervisor and its child, never only the supervisor
            except (ProcessLookupError, PermissionError):
                pass

        def read_out() -> None:
            while chunk := proc.stdout.read1(_PIPE_CHUNK):
                if len(out) + len(chunk) > cap:
                    overflow.set()
                    kill()
                    return
                out.extend(chunk)

        def read_err() -> None:
            while chunk := proc.stderr.read1(_PIPE_CHUNK):
                err.extend(chunk)
                del err[:-_ERR_TAIL]

        def write_in() -> None:
            try:
                proc.stdin.write(data)
                proc.stdin.close()
            except OSError:  # the child ended early; its exit code tells the story
                pass

        workers = [threading.Thread(target=fn, daemon=True) for fn in (read_out, read_err, write_in)]
        for worker in workers:
            worker.start()
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            kill()
            proc.wait()
            raise
        finally:
            if supervised:  # a supervisor that died on its own (an outside kill) must not leave its child running
                kill()
            for worker in workers:
                worker.join()
    code_ = proc.returncode
    return _ChildRun(code_, out, bytes(err), overflow.is_set(),
                     supervised and code_ == _supervise.KILLED_FOR_MEMORY,
                     supervised and code_ == _supervise.UNWATCHABLE)


# --- SVG rendering ------------------------------------------------------------------------------

def _render(svg: bytes) -> Image.Image:
    """resvg in a child process, fitting the art inside RENDER_BOX: ordinary and wide art comes out exactly
    RASTER_WIDTH wide, and art taller than 4:1 is scaled to 4800 px tall. A render that runs out of memory under the
    child's cap is TOO_MANY_PIXELS; any other failure is BAD_SVG."""
    try:
        run = _run_child(_RENDER_CHILD, [str(RENDER_BOX[0]), str(RENDER_BOX[1])], svg, RENDER_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise ArtworkError(BAD_SVG) from None
    if run.overflow or (run.returncode != 0 and run.out_of_memory()):
        raise ArtworkError(TOO_MANY_PIXELS)
    if run.returncode != 0 or png_pixels(run.out) is None:
        raise ArtworkError(BAD_SVG)
    if png_pixels(run.out) > MAX_PIXELS:
        raise ArtworkError(TOO_MANY_PIXELS)
    return Image.open(io.BytesIO(run.out), formats=["PNG"]).convert("RGBA")


def _crop_to_ink(rgba: Image.Image) -> Image.Image:
    box = rgba.getchannel("A").getbbox()
    if box is None:
        raise ArtworkError(NO_ART)
    return rgba.crop(box)


@_memory_guard
def rasterize_svg(svg_path: Path) -> tuple[Image.Image, list[str]]:
    """The SVG fitted to RENDER_BOX (RASTER_WIDTH wide unless taller than 4:1), RGBA, cropped to its ink. A solid
    background (four opaque corners that agree) is removed. The file is sanitised again first, so resvg only ever
    sees clean SVG; that pass's warnings are clean_svg's to report, not repeated here."""
    cleaned, _ = clean_svg(Path(svg_path).read_bytes())
    rgba = _render(cleaned)
    notes = []
    cleared = remove_background(rgba)
    if cleared is not None:
        rgba = cleared
        notes.append(BG_REMOVED)
    return _crop_to_ink(rgba), notes


# --- raster -------------------------------------------------------------------------------------

_BAND_ROWS = 256  # the ring fade runs in bands of rows, so its float maths never spans the whole image


@_memory_guard
def remove_background(rgba: Image.Image) -> Image.Image | None:
    """The image with a uniform background made transparent, or None when the four corners are not opaque or do not
    agree. The 1-px ring touching the cleared area fades with its colour distance to the background, so no ring of
    background colour is left. Works in uint8 masks; no float copy of the whole image."""
    rgba = rgba if rgba.mode == "RGBA" else rgba.convert("RGBA")
    w, h = rgba.size
    k = min(5, h, w)
    boxes = [(0, 0, k, k), (w - k, 0, w, k), (0, h - k, k, h), (w - k, h - k, w, h)]
    medians = np.array([np.median(np.asarray(rgba.crop(b)).reshape(-1, 4), axis=0) for b in boxes])
    if (medians[:, 3] < 255).any():
        return None
    rgb_medians = medians[:, :3]
    if (rgb_medians.max(axis=0) - rgb_medians.min(axis=0) > CORNER_TOLERANCE).any():
        return None
    background = rgb_medians.mean(axis=0).astype(np.float32)

    rgb = np.array(rgba.convert("RGB"))  # writable: floodFill takes an input-output image even with MASK_ONLY
    mask = np.zeros((h + 2, w + 2), np.uint8)
    flags = 8 | cv2.FLOODFILL_FIXED_RANGE | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
    diff = (CORNER_TOLERANCE,) * 3
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if not mask[y + 1, x + 1]:
            cv2.floodFill(rgb, mask, (x, y), (0, 0, 0), diff, diff, flags)
    filled = mask[1:-1, 1:-1]  # 255 where the background was cleared
    ring = cv2.dilate(filled, np.ones((3, 3), np.uint8))
    cv2.subtract(ring, filled, dst=ring)  # 255 on the 1-px ring only

    alpha = np.array(rgba.getchannel("A"))
    cv2.bitwise_and(alpha, cv2.bitwise_not(filled), dst=alpha)
    for y0 in range(0, h, _BAND_ROWS):
        on_ring = ring[y0:y0 + _BAND_ROWS] > 0
        if not on_ring.any():
            continue
        distance = np.linalg.norm(rgb[y0:y0 + _BAND_ROWS][on_ring].astype(np.float32) - background, axis=1)
        faded = np.round(np.clip(distance / (3 * CORNER_TOLERANCE), 0, 1) * 255).astype(np.uint8)
        band = alpha[y0:y0 + _BAND_ROWS]
        band[on_ring] = np.minimum(band[on_ring], faded)
    cleared = rgba.copy()
    cleared.putalpha(Image.fromarray(alpha))
    cleared.info[REMOVED_BACKGROUND] = tuple(float(c) for c in background)  # kept by crop: ink_profile reads it
    return cleared


@_memory_guard
def clean_raster(data: bytes) -> tuple[Image.Image, list[str]]:
    """A PNG or JPG as RGBA cropped to its ink. Transparency is kept; otherwise a uniform background is removed or,
    failing that, the image stays opaque with BG_KEPT. The size is checked from the header, before decoding."""
    try:
        img = open_image(data, ["PNG", "JPEG"])
    except Image.DecompressionBombError:
        raise ArtworkError(TOO_MANY_PIXELS) from None
    except (OSError, SyntaxError, ValueError):
        raise ArtworkError(BAD_IMAGE) from None
    if img.width * img.height > MAX_PIXELS:
        raise ArtworkError(TOO_MANY_PIXELS)
    try:
        rgba = ImageOps.exif_transpose(img).convert("RGBA")
    except (OSError, SyntaxError, ValueError):
        raise ArtworkError(BAD_IMAGE) from None

    notes = []
    if rgba.getchannel("A").getextrema()[0] == 255:
        cleared = remove_background(rgba)
        if cleared is None:
            notes.append(BG_KEPT)
        else:
            rgba = cleared
            notes.append(BG_REMOVED)
    return _crop_to_ink(rgba), notes


def ref_image(rgba: Image.Image) -> Image.Image:
    """Artwork flattened on a contrasting grey and padded 15%: the generator's reference image (it takes no SVG)."""
    rgba = rgba.convert("RGBA")
    arr = np.asarray(rgba).astype(float)
    ink = arr[..., 3] > 128
    ink_l = srgb_to_lab(arr[..., :3][ink]).mean(axis=0)[0] if ink.any() else 50
    bg = (217, 217, 217) if ink_l < 50 else (51, 51, 51)
    flat = Image.new("RGB", rgba.size, bg)
    pad = Image.new("RGB", (int(rgba.width * 1.15), int(rgba.height * 1.15)), bg)
    flat.paste(rgba, (0, 0), rgba)
    pad.paste(flat, ((pad.width - flat.width) // 2, (pad.height - flat.height) // 2))
    return pad


# --- ink ----------------------------------------------------------------------------------------

_LAB_CHUNK = 262_144


def _ink_sample(rgba: Image.Image) -> np.ndarray:
    """RGBA pixels, nearest-neighbour sampled down to at most INK_SAMPLE_PIXELS: exact colours and alpha, no blends."""
    n = rgba.width * rgba.height
    if n > INK_SAMPLE_PIXELS:
        scale = (INK_SAMPLE_PIXELS / n) ** 0.5
        size = (max(1, int(rgba.width * scale)), max(1, int(rgba.height * scale)))
        rgba = rgba.resize(size, Image.Resampling.NEAREST)
    return np.asarray(rgba.convert("RGBA"))


def _lab32(rgb: np.ndarray) -> np.ndarray:
    """sRGB (N, 3) uint8 to Lab float32, in chunks so the float64 maths never spans the whole sample."""
    lab = np.empty((len(rgb), 3), np.float32)
    for i in range(0, len(rgb), _LAB_CHUNK):
        lab[i:i + _LAB_CHUNK] = srgb_to_lab(rgb[i:i + _LAB_CHUNK])
    return lab


def _ink_clusters(rgba: Image.Image) -> list[tuple[str, float, float]]:
    """(hex, share, L*) per ink, largest share first. Only solid pixels count, so a halo or anti-aliased fringe is
    not ink (falls back to every visible pixel only when nothing is solid)."""
    arr = _ink_sample(rgba)
    alpha = arr[..., 3]
    px = arr[..., :3][alpha >= SOLID_ALPHA]
    if not len(px):
        px = arr[..., :3][alpha > 0]
    if not len(px):
        return []
    packed = (px[:, 0].astype(np.uint32) << 16) | (px[:, 1].astype(np.uint32) << 8) | px[:, 2]
    k = min(MAX_COLOURS, len(np.unique(packed)))
    lab = _lab32(px)
    if k == 1:
        labels = np.zeros(len(px), int)
        centres = lab.mean(axis=0, keepdims=True)
    else:
        rng = np.random.default_rng(0)
        fit = lab if len(lab) <= KMEANS_SAMPLE else lab[rng.choice(len(lab), KMEANS_SAMPLE, replace=False)]
        cv2.setRNGSeed(0)
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.1)
        _, _, centres = cv2.kmeans(fit, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
        labels = np.argmin(np.stack([((lab - c) ** 2).sum(axis=1) for c in centres], axis=1), axis=1)

    group = list(range(len(centres)))  # merge clusters within MERGE_DE of each other (single linkage)

    def find(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for i in range(len(centres)):
        for j in range(i + 1, len(centres)):
            if de2000(centres[i], centres[j]) < MERGE_DE:
                group[find(j)] = find(i)
    roots = np.array([find(i) for i in range(len(centres))])[labels]

    inks = []
    for r in np.unique(roots):
        members = px[roots == r]
        share = len(members) / len(px)
        if share < MIN_SHARE:
            continue
        median = np.median(members, axis=0)
        inks.append((rgb_to_hex(median), share, float(srgb_to_lab(np.round(median))[0])))
    return sorted(inks, key=lambda ink: -ink[1])


@_memory_guard
def ink_profile(rgba: Image.Image) -> tuple[list[str], str]:
    """(colours, tone) in one pass. Colours: hex of each solid ink (median of its cluster), largest share first;
    inks under MIN_SHARE are dropped, and so is any ink close to a background remove_background cleared (an enclosed
    counter left opaque in the background colour). Tone, "dark" or "light": the garment tone the ink suits. Light ink
    (share-weighted mean L* >= 50) suits dark; no visible ink at all gives "light"."""
    inks = _ink_clusters(rgba)
    background = rgba.info.get(REMOVED_BACKGROUND)
    if background is not None:
        inks = [ink for ink in inks if not _is_background(ink[0], background)]
    colours = [hex_ for hex_, _, _ in inks]
    if not inks:
        return colours, "light"
    mean_l = sum(share * l for _, share, l in inks) / sum(share for _, share, _ in inks)
    return colours, "dark" if mean_l >= 50 else "light"


def _is_background(hex_: str, background) -> bool:
    """An ink this close to the removed background colour is leftover background, not ink."""
    rgb, bg = np.array(hex_to_rgb(hex_), float), np.array(background, float)
    return bool((np.abs(rgb - bg) <= CORNER_TOLERANCE).all()
                or de2000(srgb_to_lab(rgb), srgb_to_lab(bg)) <= BACKGROUND_INK_DE)


def ink_colours(rgba: Image.Image) -> list[str]:
    return ink_profile(rgba)[0]


def garment_tone(rgba: Image.Image) -> str:
    return ink_profile(rgba)[1]


def ppi_at(width_px: int, size_cm: float) -> float:
    return width_px / (size_cm / 2.54)


def sharp_up_to_cm(width_px: int) -> float:
    """The widest print, in cm, that still has MIN_PPI."""
    return width_px / MIN_PPI * 2.54


# --- PDF ----------------------------------------------------------------------------------------

@dataclass
class PdfArt:
    pages: int
    vector: bool  # page 1 is vector artwork: no picture anywhere on it
    svg: bytes | None  # sanitised SVG of page 1 (vector only)
    raster: bytes | None  # PNG of page 1's picture (a scan) or of the cropped page (raster only)
    page_png: bytes  # the comparison preview
    warnings: list[str] = field(default_factory=list)


_PDF_ERRORS = frozenset({BAD_PDF, PDF_LOCKED, TOO_MANY_PIXELS, NO_ART})
_PDF_NOTES = frozenset({EMBEDDED_PICTURE, LIVE_TEXT})
_PDF_PAGES_NOTE = re.compile(r"This PDF has \d+ pages; only page 1 is used\.\Z")


@_memory_guard
def read_pdf(data: bytes) -> PdfArt:
    """Page 1 of a PDF as artwork: vector (sanitised SVG) or raster (a PNG), plus a PNG preview.

    MuPDF runs in a child process (pipeline/_pdf_child.py) with PDF_TIMEOUT_S, CHILD_MEMORY_MB and no keys in its
    environment: a tiny hostile PDF can keep it busy for minutes or ask it for gigabytes, and inside the studio it
    would hold the whole server. Past the timeout the answer is PDF_SLOW; out of memory, or a reply over
    _reply_cap(), is TOO_MANY_PIXELS; a crash, or anything but our own reply, is BAD_PDF."""
    limits = json.dumps({"max_pixels": MAX_PIXELS, "max_reply": _reply_cap()})
    try:
        run = _run_child(_PDF_CHILD, [_REPO, limits], data, PDF_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise ArtworkError(PDF_SLOW) from None
    if run.overflow or (run.returncode != 0 and run.out_of_memory()):
        raise ArtworkError(TOO_MANY_PIXELS)
    if run.returncode != 0:
        raise ArtworkError(BAD_PDF)
    return _pdf_reply(run.out)


def _pdf_reply(buf: bytearray) -> PdfArt:
    """The child's reply: one JSON line, then the payloads back to back (each copied out once)."""
    newline = buf.find(b"\n")
    try:
        if newline < 0:
            raise ValueError("no reply")
        reply = json.loads(bytes(buf[:newline]))
        if "error" in reply:
            raise ArtworkError(reply["error"] if reply["error"] in _PDF_ERRORS else BAD_PDF)
        with memoryview(buf) as view:
            parts, pos = [], newline + 1
            for size in reply["sizes"]:
                if size < 0:
                    parts.append(None)
                    continue
                parts.append(bytes(view[pos:pos + size]))
                pos += size
        notes = list(reply["warnings"])
        if (pos != len(buf) or len(parts) != 3 or not parts[2]
                or not all(n in _PDF_NOTES or _PDF_PAGES_NOTE.match(n) for n in notes)):
            raise ValueError("unexpected reply")
        for png in parts[1:]:  # defence in depth: the PNGs' own headers, whatever the child counted
            if png is None:
                continue
            pixels = png_pixels(png)
            if pixels is None:
                raise ValueError("not a PNG")
            if pixels > MAX_PIXELS:
                raise ArtworkError(TOO_MANY_PIXELS)
        return PdfArt(int(reply["pages"]), bool(reply["vector"]), parts[0], parts[1], parts[2], notes)
    except ArtworkError:
        raise
    except (ValueError, KeyError, TypeError):
        raise ArtworkError(BAD_PDF) from None

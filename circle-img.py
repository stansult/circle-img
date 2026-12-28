#!/usr/bin/env python3
"""Prepare raster or SVG artwork for circular crops; raster pixels are not resampled."""
import argparse
from collections import Counter, deque
from contextlib import contextmanager, nullcontext
from datetime import datetime
import math
import io
import os
from pathlib import Path
import random
import shlex
import shutil
import sys
import tempfile
import threading
import time


class Reporter:
    """Timestamped CLI messages; animation lives only on an interactive stderr.

    Wall time identifies events. Monotonic time measures durations, independent
    of clock adjustments. A worker updates only the display, never image data.
    """
    ELAPSED_DELAY = 5.0
    DURATION_THRESHOLD = 10.0

    def __init__(self, verbose=False, stdout=None, stderr=None, now=None, monotonic=None):
        self.verbose = verbose
        self.stdout = sys.stdout if stdout is None else stdout
        self.stderr = sys.stderr if stderr is None else stderr
        self.now = now or datetime.now
        self.monotonic = monotonic or time.monotonic
        self.interactive = self.stderr.isatty() and os.environ.get('TERM') != 'dumb'
        self.start_date = None
        self.last_stream = self.stderr
        self.lock = threading.RLock()
        self.line_visible = False

    def _clear(self):
        if self.line_visible:
            self.stderr.write('\r\033[2K')
            self.stderr.flush()
            self.line_visible = False

    def _begin(self, stream, moment):
        if self.start_date is None:
            self.start_date = moment.date()
            print(f'[{self.start_date}]', file=stream, flush=True)
        self.last_stream = stream

    def message(self, text, *, diagnostic=False, moment=None):
        stream = self.stderr if diagnostic else self.stdout
        with self.lock:
            self._clear()
            moment = moment or self.now()
            self._begin(stream, moment)
            prefixed = False
            for line in str(text).split('\n'):
                if line and not prefixed:
                    line = f'[{moment:%H:%M:%S}] {line}'
                    prefixed = True
                print(line, file=stream, flush=True)

    def detail(self, text):
        if self.verbose:
            self.message(text, diagnostic=True)

    def _draw(self, action, started_at, started, frame):
        with self.lock:
            prefix = f'[{started_at:%H:%M:%S}] '
            duration = max(0, self.monotonic()-started)
            elapsed = f" elapsed {int(duration)}s" if duration >= self.ELAPSED_DELAY else ""
            suffix = f'...{elapsed} {"|/-"[frame % 3]}'
            # Keep both clocks visible without wrapping a long stage label.
            try:
                columns = os.get_terminal_size(self.stderr.fileno()).columns or 100
            except (AttributeError, OSError, ValueError):
                columns = shutil.get_terminal_size(fallback=(100, 24)).columns
            available = columns-1-len(prefix)-len(suffix)
            if available < 1:
                self._clear()
                return
            self._begin(self.stderr, started_at)
            label = action if len(action) <= available else action[:max(0,available-1)]+'…'
            self.stderr.write('\r\033[2K'+prefix+label+suffix)
            self.stderr.flush()
            self.line_visible = True

    def _animate(self, stop, action, started_at, started):
        frame = 1
        while not stop.wait(.2):
            self._draw(action, started_at, started, frame)
            frame += 1

    @contextmanager
    def stage(self, action, completed):
        started_at, started = self.now(), self.monotonic()
        stop = threading.Event()
        worker = None
        if self.verbose:
            self.message(action, diagnostic=True, moment=started_at)
        if self.interactive:
            self._draw(action, started_at, started, 0)
            worker = threading.Thread(target=self._animate,
                                      args=(stop,action,started_at,started), daemon=True)
            worker.start()
        outcome = completed
        try:
            yield
        except BaseException as exc:
            outcome = f'{"Interrupted" if isinstance(exc, KeyboardInterrupt) else "Failed"}: {action}'
            raise
        finally:
            stop.set()
            if worker is not None:
                worker.join()
            with self.lock:
                self._clear()
            if self.interactive or self.verbose:
                duration = max(0, self.monotonic()-started)
                timing = f' (took {duration:.1f}s)' if duration >= self.DURATION_THRESHOLD else ''
                self.message(f'{outcome}{timing}', diagnostic=True)

    def finish(self):
        with self.lock:
            self._clear()
            if self.start_date is not None:
                end_date = self.now().date()
                if end_date != self.start_date:
                    print(f'[{end_date}]', file=self.last_stream, flush=True)
                self.start_date = None


class OperationalParser(argparse.ArgumentParser):
    def __init__(self, *args, reporter=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.reporter = reporter

    def error(self, message):
        if self.reporter is None:
            return super().error(message)
        self.print_usage(sys.stderr)
        self.reporter.message(f'error: {message}', diagnostic=True)
        raise SystemExit(2)


def background_label(rgba):
    if rgba[3] == 0:
        return 'transparent'
    channels = rgba[:3] if rgba[3] == 255 else rgba
    return '#'+''.join(f'{channel:02X}' for channel in channels)


try:
    from PIL import Image, ImageColor, ImageDraw, ImageOps, ImageChops, PngImagePlugin
    import resvg_py
except ModuleNotFoundError as exc:
    if exc.name not in ('PIL', 'resvg_py') or __name__ != '__main__':
        raise
    project = Path(__file__).resolve().parent
    environment = project / '.venv'
    python = environment / 'bin' / 'python'
    # Compare prefixes, not executable targets: venv Python is often a symlink
    # to the system interpreter. Never retry an environment already in use.
    if python.is_file() and os.access(python, os.X_OK) and Path(sys.prefix).resolve() != environment.resolve():
        try:
            os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
        except OSError as launch_error:
            reporter = Reporter()
            reporter.message(f'error: could not start project Python: {launch_error}', diagnostic=True)
            reporter.finish()
            sys.exit(1)
    reporter = Reporter()
    missing = 'Pillow' if exc.name == 'PIL' else 'resvg_py (SVG renderer)'
    reporter.message(f'error: {missing} is not installed. Run the one-time setup:\n'
          f'  cd {shlex.quote(str(project))}\n'
          '  python3 -m venv .venv\n'
          '  .venv/bin/python -m pip install -r requirements.txt\n'
          'Then run ./circle-img.py normally; activation is unnecessary.', diagnostic=True)
    reporter.finish()
    sys.exit(1)


def color(value):
    if value.lower() == 'transparent':
        return (0, 0, 0, 0)
    try:
        return ImageColor.getcolor(value, 'RGBA')
    except ValueError as exc:
        raise ValueError(f'invalid color: {value}') from exc


SVG_MIN_SIDE = 1024


def load_svg(path, min_side=SVG_MIN_SIDE, *, markup=None):
    """Render at intrinsic size, rerendering small vectors at the minimum size.

    Let the SVG engine resolve viewBox, CSS units and aspect ratio. The first
    render supplies dimensions only when a larger vector render is required;
    its pixels are never upscaled. Explicit 96 dpi gives CSS physical units.
    """
    path = Path(path)
    if markup is None:
        # Keep missing/unreadable files as ordinary filesystem errors.
        with path.open('rb'):
            pass
        options = dict(svg_path=str(path), resources_dir=str(path.resolve().parent), dpi=96)
    else:
        options = dict(svg_string=markup, dpi=96)
    try:
        data = resvg_py.svg_to_bytes(**options)
        with Image.open(io.BytesIO(data)) as initial:
            width, height = initial.size
            if max(width, height) >= min_side:
                return initial.convert('RGBA'), {}
        dimension = 'width' if width >= height else 'height'
        data = resvg_py.svg_to_bytes(**options, **{dimension: min_side})
        with Image.open(io.BytesIO(data)) as rendered:
            return rendered.convert('RGBA'), {}
    except ValueError as exc:
        raise ValueError(f'invalid SVG or unsupported SVG rendering: {exc}') from exc


def load_image(path):
    if Path(path).suffix.lower() == '.svg':
        return load_svg(path)
    with Image.open(path) as source:
        if getattr(source, 'n_frames', 1) != 1:
            raise ValueError('animated or multi-frame inputs are not supported')
        # Avoid silently reducing precision on inputs outside the supported scope.
        if source.format == 'PNG':
            with open(path, 'rb') as stream:
                header = stream.read(25)
            if len(header) == 25 and header[24] == 16:
                raise ValueError('16-bit PNG inputs are not supported without precision loss')
        if source.mode not in ('1', 'L', 'LA', 'P', 'RGB', 'RGBA'):
            raise ValueError(f'unsupported image mode: {source.mode}; use an 8-bit RGB/RGBA image')
        oriented = ImageOps.exif_transpose(source)
        return oriented.convert('RGBA'), dict(source.info)


BACKGROUND_HINT = 'use --source-background COLOR or --mask FILE'


def foreground(image, source_background=None, tolerance=0, mask=None):
    """Return straight-alpha foreground; infer only a consistent border color."""
    result = image.copy()
    if mask is not None:
        if mask.size != image.size:
            raise ValueError('mask dimensions must match the oriented input')
        from PIL import ImageChops
        result.putalpha(ImageChops.multiply(image.getchannel('A'), mask.convert('L')))
        return result, 'supplied mask'
    if source_background is None and image.getchannel('A').getextrema()[0] < 255:
        return result, 'existing alpha'
    w, h = image.size
    border = [(x, 0) for x in range(w)]
    if h > 1:
        border += [(x, h - 1) for x in range(w)]
    border += [(0, y) for y in range(1, h - 1)]
    if w > 1:
        border += [(w - 1, y) for y in range(1, h - 1)]
    pixels = image.load()
    if source_background is None:
        candidate = Counter(pixels[x, y][:3] for x, y in border).most_common(1)[0][0]
    else:
        rgba = color(source_background)
        if rgba[3] != 255:
            raise ValueError('source background must be opaque')
        candidate = rgba[:3]

    def matches(x, y):
        return max(abs(pixels[x, y][c] - candidate[c]) for c in range(3)) <= tolerance

    if source_background is None and sum(matches(x, y) for x, y in border) / len(border) < .95:
        raise ValueError(f'ambiguous background: {BACKGROUND_HINT}')
    alpha = result.getchannel('A')
    ap = alpha.load()
    seen = bytearray(w * h)
    queue = deque()

    def visit(x, y):
        index = y * w + x
        if not seen[index]:
            seen[index] = 1
            if matches(x, y):
                ap[x, y] = 0
                queue.append((x, y))

    for x, y in border:
        visit(x, y)
    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                visit(nx, ny)
    result.putalpha(alpha)
    return result, f'border-connected RGB {candidate}, tolerance {tolerance}'


def edge_foreground(image, tolerance, *, outer_only=False):
    """Infer a flat tile background and remove four matching corner remnants.

    Corner components are examined AFTER the main-color flood fill. They never
    become traversable seeds for that fill, so enclosed same-colored artwork
    cannot be reached through the main background.
    """
    w, h = image.size
    pixels = image.load()

    def reject(reason):
        raise ValueError(f'ambiguous background: {reason}; {BACKGROUND_HINT}')

    def distance(a, b):
        return max(abs(a[c] - b[c]) for c in range(3))

    if min(w, h) < 8:
        reject('image is too small to sample four edges')
    sides = [[pixels[x, y] for x in range(w // 4, w - w // 4)] for y in (0, h - 1)]
    sides += [[pixels[x, y] for y in range(h // 4, h - h // 4)] for x in (0, w - 1)]
    samples = [pixel[:3] for side in sides for pixel in side if pixel[3] == 255]
    if not samples:
        reject('no opaque edge samples; use normal alpha detection for transparent artwork')
    seed = Counter(samples).most_common(1)[0][0]
    inliers = [rgb for rgb in samples if distance(rgb, seed) <= tolerance]
    candidate = tuple(sorted(rgb[c] for rgb in inliers)[len(inliers) // 2] for c in range(3))
    for side in sides:
        if sum(pixel[3] == 255 and distance(pixel, candidate) <= tolerance for pixel in side) / len(side) < .95:
            reject('the middle half of each edge must agree on one opaque color')

    hex_color = '#{:02x}{:02x}{:02x}'.format(*candidate)
    artwork, _ = foreground(image, hex_color, tolerance)
    alpha = artwork.getchannel('A')
    ap = alpha.load()
    patches = []
    colors = []
    corners = ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))
    limit = min(w, h) // 4
    for sx, sy in corners:
        if not ap[sx, sy]:
            continue
        corner_color = pixels[sx, sy][:3]
        if pixels[sx, sy][3] != 255 or distance(corner_color, candidate) <= 2 * tolerance + 24:
            reject('corner color is not clearly separated from the background')
        component = {(sx, sy)}
        queue = deque(component)
        while queue:
            x, y = queue.popleft()
            if abs(x - sx) >= limit or abs(y - sy) >= limit:
                reject('corner content extends beyond a small corner region')
            for nx, ny in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if 0 <= nx < w and 0 <= ny < h and ap[nx, ny] and (nx, ny) not in component:
                    component.add((nx, ny))
                    queue.append((nx, ny))
        # Accept only a corner-colored patch fading into the inferred background.
        vector = tuple(corner_color[c] - candidate[c] for c in range(3))
        denominator = sum(v*v for v in vector)
        for x, y in component:
            rgb = pixels[x, y]
            amount = max(0, min(1, sum((rgb[c]-candidate[c])*vector[c] for c in range(3)) / denominator))
            if max(abs(rgb[c]-candidate[c]-amount*vector[c]) for c in range(3)) > max(24, tolerance):
                reject('corner contains colors inconsistent with a blended background')
        normalized = {(abs(x-sx), abs(y-sy)) for x, y in component}
        # A rounded-corner remnant narrows inward, allowing two pixels of noise.
        previous = limit
        for y in range(max(y for _, y in normalized) + 1):
            row = [x for x, yy in normalized if yy == y]
            if not row or min(row) > 1 or max(row) > previous + 2:
                reject('corner shape is not a rounded-tile remnant')
            previous = max(row)
        patches.append(component)
        colors.append(corner_color)

    if patches:
        if len(patches) != 4:
            reject('corner remnants must appear at all four corners')
        if any(distance(rgb, colors[0]) > max(8, tolerance) for rgb in colors[1:]):
            reject('corner colors disagree')
        widths = [max(x for x, _ in patch)-min(x for x, _ in patch)+1 for patch in patches]
        heights = [max(y for _, y in patch)-min(y for _, y in patch)+1 for patch in patches]
        for lengths in (widths, heights):
            if max(lengths)-min(lengths) > max(3, max(lengths) / 4):
                reject('corner sizes disagree')
        for patch in patches:
            for x, y in patch:
                ap[x, y] = 0

    # Any other border-connected artwork remains ambiguous; do not discard it.
    if any(ap[x, y] for y in (0, h-1) for x in range(w)) or any(ap[x, y] for x in (0, w-1) for y in range(h)):
        reject('unrecognized foreground touches an edge')
    if outer_only:
        if not patches:
            reject('no separate outer corner background')
        artwork = image.copy()
        alpha = artwork.getchannel('A')
        ap = alpha.load()
        for patch in patches:
            for x, y in patch:
                ap[x, y] = 0
        candidate = colors[0]
    artwork.putalpha(alpha)
    return artwork, candidate + (255,), f'edge RGB {candidate}, tolerance {tolerance}, corner patches {len(patches)}'


def erode_square(mask, radius):
    """Minimum over a square neighborhood, treating pixels outside the mask as 0.

    Each pass combines three overlapping intervals per axis. Their union is
    contiguous, so the radius can grow geometrically without changing the result.
    Zero padding also makes wrapped offset pixels harmless in the final crop.
    """
    if radius == 0:
        return mask.copy()
    w, h = mask.size
    result = Image.new('L', (w+2*radius, h+2*radius))
    result.paste(mask, (radius, radius))
    covered = 0
    while covered < radius:
        step = min(radius-covered, 2*covered+1)
        horizontal = ImageChops.darker(result, ImageChops.offset(result, step, 0))
        horizontal = ImageChops.darker(horizontal, ImageChops.offset(result, -step, 0))
        result = ImageChops.darker(horizontal, ImageChops.offset(horizontal, 0, step))
        result = ImageChops.darker(result, ImageChops.offset(horizontal, 0, -step))
        covered += step
    return result.crop((radius, radius, radius+w, radius+h))


def border_connected(mask):
    """Four-connected border region of a binary L mask, filled one row span at a time."""
    w, h = mask.size
    pending = bytearray(mask.tobytes())
    filled = bytearray(w*h)
    queue = list(range(w)) + list(range((h-1)*w, h*w))
    queue.extend(y*w+x for y in range(1,h-1) for x in (0,w-1))
    while queue:
        index = queue.pop()
        if not pending[index]:
            continue
        row_start = index//w*w
        left = max(row_start, pending.rfind(b'\0', row_start, index)+1)
        right = pending.find(b'\0', index, row_start+w)
        if right < 0:
            right = row_start+w
        length = right-left
        pending[left:right] = b'\0'*length
        filled[left:right] = b'\xff'*length
        for shift in (-w,w):
            start, end = left+shift, right+shift
            if start < 0 or end > len(pending):
                continue
            while start < end:
                seed = pending.find(b'\xff', start, end)
                if seed < 0:
                    break
                queue.append(seed)
                stop = pending.find(b'\0', seed, end)
                if stop < 0:
                    break
                start = stop+1
    return Image.frombytes('L', mask.size, bytes(filled))


def inner_background_region(image, core, candidate, tolerance):
    """Return the removable border region, rejecting reachable contrasting fringe.

    All comparisons have the same per-channel thresholds as the scalar rule.
    Connectivity is kept separate from eligibility to preserve enclosed detail.
    """
    alpha = image.getchannel('A')
    difference = ImageChops.difference(image.convert('RGB'), Image.new('RGB', image.size, candidate))
    red, green, blue = difference.split()
    distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    matching = distance.point(lambda value: 255 if value <= tolerance else 0)
    near_color = distance.point(lambda value: 255 if value <= max(32,tolerance) else 0)
    partial_alpha = alpha.point(lambda value: 255 if value < 255 else 0)
    fringe = ImageChops.invert(core)
    eligible = ImageChops.lighter(matching, ImageChops.darker(fringe, ImageChops.lighter(partial_alpha, near_color)))
    eligible = ImageChops.lighter(eligible, alpha.point(lambda value: 255 if value == 0 else 0))
    # Release full-image comparison buffers before building connectivity masks.
    del difference, red, green, blue, distance, matching, near_color, partial_alpha
    removed = border_connected(eligible)

    # A rejected pixel matters only if reached from the exterior. Four shifted
    # masks preserve four-neighbor semantics; a 3x3 maximum would add diagonals.
    w, h = image.size
    padded = Image.new('L', (w+2,h+2), 255)
    padded.paste(removed, (1,1))
    adjacent = ImageChops.lighter(padded.crop((0,1,w,h+1)), padded.crop((2,1,w+2,h+1)))
    adjacent = ImageChops.lighter(adjacent, padded.crop((1,0,w+1,h)))
    adjacent = ImageChops.lighter(adjacent, padded.crop((1,2,w+1,h+2)))
    blocked_fringe = ImageChops.darker(fringe, ImageChops.invert(eligible))
    if ImageChops.darker(blocked_fringe, adjacent).getbbox() is not None:
        raise ValueError('ambiguous background layer 2: contrasting content touches the outer boundary; use one layer or --mask')
    return removed


def inner_background(image, tolerance):
    """Peel a flat background along the visible silhouette, retaining enclosed detail.

    A narrow exterior band tolerates alpha/compression fringes. Color inference
    uses opaque samples inside that band, separately checked on all four sides.
    This is deliberately a flat-background heuristic, not semantic segmentation.
    """
    alpha = image.getchannel('A')
    bbox = alpha.getbbox()
    def reject(reason):
        raise ValueError(f'ambiguous background layer 2: {reason}; use one layer or --mask')
    if bbox is None:
        reject('no content remains after layer 1')
    left, top, right, bottom = bbox
    if min(right-left, bottom-top) < 12:
        reject('visible shape is too small to sample')
    band = max(2, min(16, min(right-left, bottom-top)//64))
    core = erode_square(alpha.point(lambda a: 255 if a == 255 else 0), band)
    pixels = image.load()
    sides = [[], [], [], []]
    for y, x0, x1 in row_extents(core):
        if top+(bottom-top)//4 <= y < bottom-(bottom-top)//4:
            sides[0].append(pixels[x0,y][:3])
            sides[1].append(pixels[x1,y][:3])
    for x, y0, y1 in row_extents(core.transpose(Image.Transpose.TRANSPOSE)):
        if left+(right-left)//4 <= x < right-(right-left)//4:
            sides[2].append(pixels[x,y0][:3])
            sides[3].append(pixels[x,y1][:3])
    if any(len(side) < 4 for side in sides):
        reject('not enough opaque boundary samples')
    distance = lambda rgb, target: max(abs(rgb[c]-target[c]) for c in range(3))
    samples = [rgb for side in sides for rgb in side]
    seed = Counter(samples).most_common(1)[0][0]
    inliers = [rgb for rgb in samples if distance(rgb, seed) <= tolerance]
    candidate = tuple(sorted(rgb[c] for rgb in inliers)[len(inliers)//2] for c in range(3))
    if any(sum(distance(rgb,candidate) <= tolerance for rgb in side)/len(side) < .95 for side in sides):
        reject('the visible boundary does not agree on one opaque color')

    silhouette_core = erode_square(alpha.point(lambda a: 255 if a else 0), band)
    removed = inner_background_region(image, silhouette_core, candidate, tolerance)
    result = image.copy()
    result.putalpha(ImageChops.subtract(alpha, removed))
    if not result.getchannel('A').getbbox():
        reject('no foreground remains after removing the second background')
    return result, candidate+(255,), f'visible-boundary RGB {candidate}, tolerance {tolerance}'


def outer_background(image, tolerance):
    """Identify the outermost background without changing image geometry."""
    if image.getchannel('A').getextrema()[0] < 255:
        artwork, background, method = image.copy(), (255,255,255,255), 'existing alpha (transparent background becomes white)'
    else:
        try:
            artwork, method = foreground(image, tolerance=tolerance)
        except ValueError:
            artwork, background, method = edge_foreground(image, tolerance, outer_only=True)
        else:
            w,h = image.size
            pixels = image.load()
            border = [pixels[x,y][:3] for y in (0,h-1) for x in range(w)]
            border += [pixels[x,y][:3] for x in (0,w-1) for y in range(1,h-1)]
            background = Counter(border).most_common(1)[0][0]+(255,)
    return artwork, background, method


def layered_foreground(image, layers=1, tolerance=8, reporter=None):
    """Exclude one or two outside-in backgrounds and return the output color."""
    if layers not in (1,2):
        raise ValueError('background-layers must be 1 or 2')
    with reporter.stage('Removing background layer 1', 'Removed background layer 1') if reporter else nullcontext():
        artwork, background, method = outer_background(image, tolerance)
    if reporter:
        reporter.detail(f'layer 1: {method}; output color {background_label(background)}')
    if layers == 2:
        with reporter.stage('Removing background layer 2', 'Removed background layer 2') if reporter else nullcontext():
            artwork, background, inner_method = inner_background(artwork,tolerance)
        method += '; layer 2: '+inner_method
        if reporter:
            reporter.detail(f'layer 2: {inner_method}; output color {background_label(background)}')
    return artwork, background, method


def row_extents(alpha):
    """Extremal occupied pixels per row suffice for distance from any center."""
    data = alpha.tobytes()
    w, h = alpha.size
    extents = []
    for y in range(h):
        row = data[y * w:(y + 1) * w]
        occupied = [x for x, a in enumerate(row) if a]
        if occupied:
            extents.append((y, occupied[0], occupied[-1]))
    return extents


def radius(extents, cx, cy):
    return max(math.hypot(max(abs(left - cx), abs(right + 1 - cx)),
                          max(abs(y - cy), abs(y + 1 - cy)))
               for y, left, right in extents)


def convex_hull(points):
    """Discard interior/collinear points; only hull vertices constrain a circle."""
    points = sorted(set(points))

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def half(sequence):
        result = []
        for point in sequence:
            while len(result) > 1 and cross(result[-2], result[-1], point) <= 0:
                result.pop()
            result.append(point)
        return result

    if len(points) <= 1:
        return points
    return half(points)[:-1] + half(reversed(points))[:-1]


def enclosing_circle(points):
    """Smallest continuous circle, using randomized incremental boundary points.

    A local fixed seed gives repeatable results without changing global RNG state.
    Integer pixel corners keep the orientation/determinant calculations exact.
    """
    points = convex_hull(points)
    random.Random(0).shuffle(points)

    def contains(circle, point):
        cx, cy, r = circle
        return math.hypot(point[0] - cx, point[1] - cy) <= r + 1e-9

    def diameter(a, b):
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2,
                math.hypot(a[0] - b[0], a[1] - b[1]) / 2)

    def through_three(a, b, c):
        # Translate to a to avoid cancellation from large absolute coordinates.
        bx, by = b[0] - a[0], b[1] - a[1]
        cx, cy = c[0] - a[0], c[1] - a[1]
        determinant = 2 * (bx * cy - by * cx)
        if determinant == 0:
            return max((diameter(a, b), diameter(a, c), diameter(b, c)), key=lambda circle: circle[2])
        bb, cc = bx * bx + by * by, cx * cx + cy * cy
        x = (cy * bb - by * cc) / determinant
        y = (bx * cc - cx * bb) / determinant
        return a[0] + x, a[1] + y, math.hypot(x, y)

    circle = None
    for i, a in enumerate(points):
        if circle is not None and contains(circle, a):
            continue
        circle = (a[0], a[1], 0)
        for j, b in enumerate(points[:i]):
            if contains(circle, b):
                continue
            circle = diameter(a, b)
            for c in points[:j]:
                if not contains(circle, c):
                    circle = through_three(a, b, c)
    return circle


def layout(artwork, margin, min_size=256):
    if margin < 0:
        raise ValueError('margin must be nonnegative')
    if min_size < 0:
        raise ValueError('min-size must be nonnegative')
    box = artwork.getchannel('A').getbbox()
    if box is None:
        raise ValueError('no foreground content remains')
    cropped = artwork.crop(box)
    w, h = cropped.size
    extents = row_extents(cropped.getchannel('A'))
    points = [(x, yy) for y, left, right in extents
              for x in (left, right + 1) for yy in (y, y + 1)]
    cx, cy, _ = enclosing_circle(points)
    # Recompute against every occupied row, without the solver's float tolerance.
    side = max(min_size, math.ceil(2 * (radius(extents, cx, cy) + margin)))
    while True:
        # No fractional translation/resampling: try the four adjacent placements.
        # Nearest integer placement needs at most two extra canvas pixels.
        candidates = {(x, y) for x in (math.floor(side / 2 - cx), math.ceil(side / 2 - cx))
                      for y in (math.floor(side / 2 - cy), math.ceil(side / 2 - cy))}
        ranked = sorted((radius(extents, side / 2 - x, side / 2 - y), x, y)
                        for x, y in candidates if 0 <= x <= side - w and 0 <= y <= side - h)
        for r, x, y in ranked:
            if r + margin <= side / 2:
                return cropped, side, (x, y)
        side += 1


def render(artwork, background, margin, min_size=256):
    cropped, side, offset = layout(artwork, margin, min_size)
    layer = Image.new('RGBA', (side, side))
    layer.paste(cropped, offset)  # No mask: preserve straight-alpha values exactly.
    output = Image.alpha_composite(Image.new('RGBA', layer.size, background), layer)
    return output, layer, offset


def preview(image):
    # Preview-only antialiasing; never resample the deliverable artwork.
    scale = 4
    mask = Image.new('L', (image.width * scale, image.height * scale))
    ImageDraw.Draw(mask).ellipse((0, 0, mask.width - 1, mask.height - 1), fill=255)
    mask = mask.resize(image.size, Image.Resampling.LANCZOS)
    from PIL import ImageChops
    result = image.copy()
    result.putalpha(ImageChops.multiply(result.getchannel('A'), mask))
    return result


def save_png(image, path, info, overwrite):
    metadata = PngImagePlugin.PngInfo()
    if 'srgb' in info:
        metadata.add(b'sRGB', bytes([info['srgb']]))
    if 'gamma' in info:
        metadata.add(b'gAMA', round(info['gamma'] * 100000).to_bytes(4, 'big'))
    with atomic_output(path, overwrite) as temporary:
        image.save(temporary, format='PNG', pnginfo=metadata,
                   icc_profile=info.get('icc_profile'), **({'dpi': info['dpi']} if 'dpi' in info else {}))


@contextmanager
def atomic_output(path, overwrite):
    fd, temporary = tempfile.mkstemp(prefix='.circle-img-', suffix=path.suffix, dir=path.parent)
    os.close(fd)
    try:
        yield Path(temporary)
        if overwrite:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)  # Atomic refusal if another process created it.
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def parser(reporter=None):
    p = OperationalParser(
        description=__doc__, reporter=reporter,
        epilog=f'Output is a square lossless PNG; only --preview applies a circular crop. '
               f'SVG inputs render at least {SVG_MIN_SIDE}px on the longer side, preserving proportions and larger sizes; --min-size can increase SVG rendering further. '
               f'Interactive stderr shows progress, with elapsed time from {Reporter.ELAPSED_DELAY:g}s; '
               f'completion durations appear from {Reporter.DURATION_THRESHOLD:g}s. '
               'Redirected output has no animation. See docs/usage.md for detection limits and README.md for examples.')
    p.add_argument('-i', '--input', type=Path, nargs='+', action='extend', required=True,
                   metavar='FILE', help='one or more raster or SVG images; accepts shell-expanded wildcards; repeatable')
    p.add_argument('-o', '--output', type=Path, metavar='FILE|DIR',
                   help='PNG file or existing directory (keeps input name; non-PNG suffix becomes .png); '
                        'default: <input-stem>-circle.png beside each input; multiple inputs require a directory or omitted -o')
    p.add_argument('-b', '--background', metavar='COLOR', help='output color or transparent; when omitted, reuse innermost excluded background; transparency and masks default to white')
    p.add_argument('--background-layers', type=int, choices=(1, 2), default=1,
                   help='backgrounds to exclude, outside inward (default: 1); 2 also excludes an inner flat tile or circle; 2 cannot be combined with --source-background or --mask')
    p.add_argument('--margin', type=int, default=0, help='nonnegative clearance between content and circular crop, in pixels (default: 0)')
    p.add_argument('--min-size', type=int, default=256,
                   help='minimum output side in pixels (default: 256; 0 disables); SVGs rerender larger, raster inputs and fixed masks get padding')
    group = p.add_mutually_exclusive_group()
    group.add_argument('--source-background', metavar='COLOR', help='explicit opaque source color to remove from the border; overrides automatic detection; exclusive with --mask and --background-layers 2')
    group.add_argument('--mask', type=Path, metavar='FILE', help='single-frame grayscale mask matching oriented raster or rendered SVG size; white retains, black removes, gray reduces original alpha; applies to every input')
    p.add_argument('--tolerance', type=int, help='maximum per-channel background difference, 0–255; default 8 for automatic detection, otherwise 0; nonzero values cannot be combined with --mask')
    p.add_argument('--remove-text', action='store_true',
                   help='extract a separate emblem from an SVG before circle fitting (outlined lettering is detected heuristically)')
    p.add_argument('--keep-svg', action='store_true',
                   help='also save the cropped vector emblem as <output-stem>.svg (requires --remove-text)')
    p.add_argument('--preview', action='store_true', help='also save <output-stem>-preview.png with a circular crop and transparent corners; main output stays square')
    p.add_argument('-O', '--overwrite', action='store_true', help='replace existing outputs (never the input or mask)')
    p.add_argument('-v', '--verbose', action='store_true',
                   help='timestamped settings, stages, detected colors, geometry, and timings on stderr')
    return p


def same_path(first, second):
    return (first.resolve() == second.resolve() or
            (first.exists() and second.exists() and os.path.samefile(first, second)))


def plan_outputs(args):
    """Reject destructive or ambiguous batch destinations before any writes."""
    if len(args.input) > 1 and args.output is not None and not args.output.is_dir():
        raise ValueError('multiple inputs require an existing output directory when using -o')
    plans = []
    claimed = []
    protected = args.input + ([args.mask] if args.mask else [])
    for source in args.input:
        output = args.output or source.with_name(source.stem + '-circle.png')
        if args.output is not None and args.output.is_dir():
            filename = source.name if source.suffix.lower() == '.png' else source.stem + '.png'
            output = args.output / filename
        if output.suffix.lower() != '.png':
            raise ValueError(f'{source}: output must have a .png extension for lossless encoding')
        destinations = [output]
        if args.preview:
            destinations.append(output.with_name(output.stem + '-preview.png'))
        if args.keep_svg:
            destinations.append(output.with_suffix('.svg'))
        for dest in destinations:
            conflict = next((path for path in protected if same_path(dest, path)), None)
            if conflict is not None:
                if dest.suffix == '.svg':
                    kind = 'mask' if conflict == args.mask else 'input'
                    hint = 'choose a different output folder with -o'
                    if len(args.input) == 1:
                        example = output.with_name(output.stem + '-icon.png')
                        if not example.exists() and not example.with_suffix('.svg').exists():
                            hint = f'use -o {shlex.quote(str(example))}'
                    raise ValueError(
                        f'--keep-svg cannot replace the {kind} {conflict} with the extracted emblem. '
                        f'To save both files, {hint}. For PNG only, omit --keep-svg.')
                raise ValueError(f'{source}: output cannot replace the input or mask: {dest}')
            for previous, owner in claimed:
                # Reject case-only differences too, for portable batch naming.
                if str(dest.resolve()).casefold() == str(previous.resolve()).casefold() or same_path(dest, previous):
                    raise ValueError(f'output collision: {source} and {owner} both target {dest}')
            claimed.append((dest, source))
        plans.append((source, destinations))
    return plans


def detect_artwork(image, mask, args, reporter):
    if args.source_background is not None or mask is not None:
        action = ('Applying foreground mask', 'Applied foreground mask') if mask is not None else (
            'Removing selected background', 'Removed selected background')
        with reporter.stage(*action):
            artwork, method = foreground(image, args.source_background, args.tolerance, mask)
            detected_background = color(args.source_background) if args.source_background else (255,255,255,255)
        reporter.detail(f'background: {method}')
    else:
        artwork, detected_background, method = layered_foreground(
            image, args.background_layers, args.tolerance, reporter=reporter)
    return artwork, detected_background


def grow_svg(source, image, artwork, detected_background, args, reporter, *, markup=None):
    """Meet the output floor by rerendering vectors, keeping margin in output pixels.

    Background detection is repeated because antialiasing and fringe thresholds
    operate on rendered pixels. Measure the tight layout again after each render;
    whole-pixel geometry can require a small upward correction. Never downscale.
    """
    for attempt in range(8):
        _, tight_side, _ = layout(artwork, args.margin, 0)
        if tight_side >= args.min_size:
            return image, artwork, detected_background
        current = max(image.size)
        target = max(current+1, math.ceil(current *
                     (args.min_size-2*args.margin)/(tight_side-2*args.margin)))
        with reporter.stage('Rerendering SVG for minimum size', 'Rerendered SVG'):
            image, _ = load_svg(source, target, markup=markup)
        reporter.detail(f'SVG rendered: {image.width} × {image.height}; '
                        f'target fitted minimum: {args.min_size}px')
        artwork, detected_background = detect_artwork(image, None, args, reporter)
    # Do not silently fall back to the extra padding this operation avoids.
    _, tight_side, _ = layout(artwork, args.margin, 0)
    if tight_side < args.min_size:
        raise ValueError('SVG sizing did not converge after 8 renders; use --min-size 0 or a fixed mask')
    return image, artwork, detected_background


def process_image(source, destinations, args, background, reporter):
    started = reporter.monotonic()
    output = destinations[0]
    for dest in destinations:
        if dest.exists() and not args.overwrite:
            raise ValueError(f'output exists: {dest}; use --overwrite to replace it')
        if not dest.parent.is_dir():
            raise ValueError(f'output directory does not exist: {dest.parent}')
    markup = None
    if args.remove_text:
        if source.suffix.lower() != '.svg':
            raise ValueError('--remove-text requires SVG input')
        from svg_emblem import extract_emblem
        with reporter.stage('Extracting SVG emblem', 'Extracted SVG emblem'):
            markup = extract_emblem(source, SVG_MIN_SIDE)
    with reporter.stage('Loading image', 'Loaded image'):
        image, info = load_image(source) if markup is None else load_svg(source, markup=markup)
        mask = None
        if args.mask:
            with Image.open(args.mask) as supplied:
                if supplied.mode not in ('1', 'L') or getattr(supplied, 'n_frames', 1) != 1:
                    raise ValueError('mask must be a single-frame grayscale image')
                mask = ImageOps.exif_transpose(supplied).copy()
    source_label = 'SVG rendered' if source.suffix.lower() == '.svg' else 'original'
    reporter.detail(f'{source_label}: {image.width} × {image.height}; destination: {output}')
    artwork, detected_background = detect_artwork(image, mask, args, reporter)
    if source.suffix.lower() == '.svg' and mask is None:
        image, artwork, detected_background = grow_svg(
            source, image, artwork, detected_background, args, reporter, markup=markup)
    elif source.suffix.lower() == '.svg' and mask is not None:
        reporter.detail('SVG mask fixes rendering resolution; minimum size uses padding')
    automatic = background is None
    if automatic:
        background = detected_background
    reporter.detail(f'output background: {background_label(background)} ({"automatic" if automatic else "explicit"})')
    if reporter.verbose:
        box = artwork.getchannel('A').getbbox()
        if box is not None:
            reporter.detail(f'remaining content: {box[2]-box[0]} × {box[3]-box[1]}; bounds: {box}')
    with reporter.stage('Fitting content within circle', 'Fitted content within circle'):
        result, layer, offset = render(artwork, background, args.margin, args.min_size)
    reporter.detail(f'output: {result.width} × {result.height}; placement: {offset}; '
                    f'circular margin: {args.margin}px; minimum side: {args.min_size}px; no resampling')
    with reporter.stage('Saving PNG', 'Saved PNG'):
        save_png(result, output, info, args.overwrite)
    reporter.message(f'Saved {output} ({result.width} × {result.height}); '
                     f'elapsed {reporter.monotonic()-started:.1f}s')
    if args.preview:
        with reporter.stage('Creating and saving preview', 'Created and saved preview'):
            save_png(preview(result), destinations[1], info, args.overwrite)
        reporter.message(f'Saved preview {destinations[1]}; elapsed {reporter.monotonic()-started:.1f}s')
    if args.keep_svg:
        vector = destinations[-1]
        with reporter.stage('Saving SVG emblem', 'Saved SVG emblem'):
            with atomic_output(vector, args.overwrite) as temporary:
                temporary.write_text(markup, encoding='utf-8')
        reporter.message(f'Saved {vector}; elapsed {reporter.monotonic()-started:.1f}s')


def main(argv=None):
    reporter = Reporter()
    try:
        args = parser(reporter).parse_args(argv)
        reporter.verbose = args.verbose
        try:
            if args.keep_svg and not args.remove_text:
                raise ValueError('--keep-svg requires --remove-text')
            if args.min_size < 0:
                raise ValueError('min-size must be nonnegative')
            if args.tolerance is None:
                args.tolerance = 8 if not args.mask and args.source_background is None else 0
            if args.margin < 0 or not 0 <= args.tolerance <= 255:
                raise ValueError('margin must be nonnegative; tolerance must be between 0 and 255')
            if args.mask and args.tolerance:
                raise ValueError('--tolerance cannot be combined with --mask')
            if args.background_layers != 1 and (args.source_background or args.mask):
                raise ValueError('--background-layers 2 cannot be combined with --source-background or --mask')
            if args.source_background is not None and color(args.source_background)[3] != 255:
                raise ValueError('source background must be opaque')
            background = None if args.background is None else color(args.background)
            plans = plan_outputs(args)
        except (ValueError, OSError) as exc:
            reporter.message(f'error: {exc}', diagnostic=True)
            return 1
        detection = f'mask {args.mask}' if args.mask else (
            f'source background {args.source_background}' if args.source_background else f'{args.background_layers} background layer(s)')
        reporter.detail(f'settings: {detection}; tolerance {args.tolerance}; output background {args.background if args.background is not None else "automatic"}; '
                        f'margin {args.margin}px; minimum side {args.min_size}px; '
                        f'preview {"on" if args.preview else "off"}; overwrite {"on" if args.overwrite else "off"}')
        if args.remove_text:
            reporter.detail(f'SVG text removal enabled; keep SVG {"on" if args.keep_svg else "off"}')
        failed = False
        for index, (source, destinations) in enumerate(plans, 1):
            reporter.message(f'processing: {source}')
            reporter.detail(f'file {index} of {len(plans)}')
            try:
                process_image(source, destinations, args, background, reporter)
            except (ValueError, OSError, Image.DecompressionBombError) as exc:
                reporter.message(f'error: {source}: {exc}', diagnostic=True)
                failed = True
        return 1 if failed else 0
    except KeyboardInterrupt:
        reporter.message('error: interrupted', diagnostic=True)
        return 130
    finally:
        reporter.finish()


if __name__ == '__main__':
    sys.exit(main())

"""Extract a separate emblem from a self-contained SVG logo."""
import io
import math
import re
import xml.etree.ElementTree as ET

from PIL import Image
import resvg_py

SVG = '{http://www.w3.org/2000/svg}'
ET.register_namespace('', SVG[1:-1])
ET.register_namespace('xlink', 'http://www.w3.org/1999/xlink')
SHAPES = {'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'use'}
AMBIGUOUS = ('cannot separate the emblem from lettering confidently. '
             'Use an SVG with separate artwork or omit --remove-text.')


def paint(root):
    """Use the SVG renderer for curves, transforms, strokes and clipping."""
    try:
        data = resvg_py.svg_to_bytes(svg_string=ET.tostring(root, encoding='unicode'),
                                     dpi=96, skip_system_fonts=True)
    except ValueError as exc:
        raise ValueError(f'invalid SVG: {exc}') from exc
    with Image.open(io.BytesIO(data)) as image:
        return image.convert('RGBA')


def bounds(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def spans(projection):
    return [m.span() for m in re.finditer(b'\x01+', bytes(projection))]


def lettering(alpha, boxes):
    """Look for a line of glyphs, including compound paths and touching letters."""
    left, top, right, bottom = bounds(boxes)
    if right-left < 1.5*(bottom-top):
        return False
    # Separate glyph paths can overlap along x because of kerning.
    if len(boxes) >= 3:
        heights = sorted(b[3]-b[1] for b in boxes)
        typical = heights[len(heights)//2]
        aligned = [b for b in boxes if b[3]-b[1] >= .55*typical
                   and b[2]-b[0] <= 1.65*typical and abs(b[3]-bottom) < .35*typical]
        if len(aligned) >= 3 and len(aligned) >= .7*len(boxes):
            return True
    # One path can contain a whole word or multiple rows of outlines.
    block = alpha.crop((left,top,right,bottom))
    rows = spans(block.getprojection()[1])
    if not 1 <= len(rows) <= 4:
        return False
    for y0,y1 in rows:
        row = block.crop((0,y0,block.width,y1))
        columns = spans(row.getprojection()[0])
        if len(columns) < 3 or any(x1-x0 > 2*row.height for x0,x1 in columns):
            return False
    return True


def connected_lettering(alpha, box):
    """Look for varied strokes within a single continuous word outline."""
    block = alpha.crop(box)
    w, h = block.size
    # Only reconsider wide paths with no full-height gaps. A tiny rendering
    # cannot provide enough independent horizontal samples.
    if h < 10 or w < 2.5*h or not all(block.getprojection()[0]):
        return False

    counts = []
    for i in range(1, 10):
        y = h*i//10
        strokes = spans(block.crop((0,y,w,y+1)).getprojection()[0])
        # Ignore sparse tips and descenders. Require detail across the word.
        if len(strokes) < 4 or strokes[-1][1]-strokes[0][0] < .7*w:
            continue
        # Regularly spaced teeth or repeated cutouts can resemble strokes.
        starts = [left for left, _ in strokes]
        spacing = [b-a for a,b in zip(starts, starts[1:])]
        if max(spacing)-min(spacing) >= .15*h:
            counts.append(len(strokes))
    # Letter joins and enclosed spaces change the number of strokes by height.
    return len(counts) >= 4 and len(set(counts)) >= 2


def find_mark(alpha, boxes, live):
    """Try both sides of each clear gap. Accept only one distinct partition."""
    if not boxes:
        raise ValueError(AMBIGUOUS)
    choices = set()
    connected_candidates = []
    for axis in (0,1):
        ordered = sorted(boxes, key=lambda e: boxes[e][axis])
        end = 0
        for i,element in enumerate(ordered):
            gap = boxes[element][axis]-end
            end = max(end, boxes[element][axis+2])
            if not i or gap <= 0:
                continue
            before, after = ordered[:i], ordered[i:]
            for mark, word in ((before,after),(after,before)):
                x,y,r,b = bounds([boxes[e] for e in mark])
                w,h = r-x,b-y
                letters = [boxes[e] for e in word]
                l,t,right,bottom = bounds(letters)
                # A compact symbol is typically taller than the letters and
                # separated by more whitespace than normal letter spacing.
                if not .5 <= w/h <= 1.85 or gap < .1*min(w,h):
                    continue
                if h < 1.15*(bottom-t) or right-l < 1.2*w:
                    continue
                if axis == 0 and abs((y+b)-(t+bottom)) > .65*h:
                    continue
                if axis == 1 and abs((x+r)-(l+right)) > .65*w:
                    continue
                if not any(e.tag == SVG+'path' for e in word):
                    continue
                if lettering(alpha, letters):
                    choices.add(frozenset(mark))
                elif len(word) == 1:
                    connected_candidates.append((mark, letters[0]))
    if live and not choices:
        # With real text removed, a compact residual mark can stand alone.
        # A wide residual may still include a name converted to outlines.
        l,t,r,b = bounds(list(boxes.values()))
        if r-l <= 1.85*(b-t):
            return set(boxes)
    # Preserve all decisions from the stronger tests, including ambiguity.
    if not choices:
        choices = {frozenset(mark) for mark, box in connected_candidates
                   if connected_lettering(alpha, box)}
    if len(choices) != 1:
        raise ValueError(AMBIGUOUS)
    return choices.pop()


def shapes_in(group):
    """Leave definitions, gradients, masks and clip paths in their original tree."""
    for child in list(group):
        tag = child.tag.removeprefix(SVG)
        if tag in ('g','a'):
            yield from shapes_in(child)
        elif tag in SHAPES or tag == 'text':
            yield group, child
        elif tag not in ('defs','style','title','desc','metadata','clipPath','mask',
                         'linearGradient','radialGradient','symbol','pattern','marker','filter'):
            if child.tag.startswith(SVG):
                raise ValueError(AMBIGUOUS)


def measure(root, elements):
    """Measure visible shapes in a common coordinate system, regardless of group order."""
    boxes = {}
    # Isolate each shape without changing ancestor transforms or CSS selectors.
    styles = {e:e.get('style') for e in elements}
    for e in elements:
        e.set('style', 'display:none')

    def restore(e, style):
        if style is None:
            del e.attrib['style']
        else:
            e.set('style',style)

    for e,style in styles.items():
        restore(e, style)
        box = paint(root).getbbox()
        if box:
            boxes[e] = box
        e.set('style','display:none')
    for e,style in styles.items():
        restore(e, style)
    return boxes


def extract_emblem(path, min_side):
    """Return an editable cropped SVG. Probes measure geometry only."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, LookupError) as exc:
        raise ValueError(f'invalid SVG: {exc}') from exc
    if root.tag != SVG+'svg':
        raise ValueError('expected an SVG document')
    for e in root.iter():
        if e.tag in (SVG+'image',SVG+'script',SVG+'foreignObject'):
            raise ValueError('use a self-contained vector SVG for --remove-text')
        for key,value in e.attrib.items():
            if key.split('}')[-1] == 'href' and not value.startswith('#'):
                raise ValueError('external SVG references are unsupported with --remove-text')
    elements = {}
    live = False
    for parent,e in shapes_in(root):
        if e.tag == SVG+'text':
            parent.remove(e)
            live = True
        else:
            elements[e] = parent
    if root.find('.//'+SVG+'text') is not None:
        # Referenced text inside definitions may also contribute to the emblem.
        raise ValueError(AMBIGUOUS)
    if not elements:
        raise ValueError(AMBIGUOUS)
    # Use the same CSS pixel dimensions as the normal SVG loader.
    native = paint(root).size
    try:
        if 'viewBox' in root.attrib:
            x,y,w,h = map(float,re.split(r'[\s,]+',root.get('viewBox').strip()))
        else:
            x,y,w,h = 0,0,*native
    except ValueError as exc:
        raise ValueError('invalid SVG viewBox') from exc
    if not all(map(math.isfinite,(x,y,w,h))) or min(w,h) <= 0:
        raise ValueError('invalid SVG viewBox')
    # An integer scale gives exact edges for common integer-coordinate logos.
    scale = 1536/max(w,h)
    if scale >= 1:
        scale = int(scale)
    width,height = max(1,round(w*scale)),max(1,round(h*scale))
    root.set('viewBox',f'{x} {y} {w} {h}')
    root.set('preserveAspectRatio','none')
    root.set('width',str(width))
    root.set('height',str(height))
    boxes = measure(root, elements)
    keep = find_mark(paint(root).getchannel('A'), boxes, live)
    for e,parent in elements.items():
        if e not in keep:
            parent.remove(e)
    # Refine the crop to a fraction of a source unit. Preserve all covered pixels.
    root.set('width',str(3*width))
    root.set('height',str(3*height))
    probe = paint(root)
    box = probe.getbbox()
    if not box:
        raise ValueError(AMBIGUOUS)
    l,t,r,b = box
    cw,ch = (r-l)*w/probe.width,(b-t)*h/probe.height
    left,top = x+l*w/probe.width,y+t*h/probe.height
    root.set('viewBox',' '.join(f'{v:.12g}' for v in (left,top,cw,ch)))
    root.attrib.pop('preserveAspectRatio')
    factor = max(min_side/max(cw,ch),min(native[0]/w,native[1]/h))
    root.set('width',str(max(1,round(cw*factor))))
    root.set('height',str(max(1,round(ch*factor))))
    return ET.tostring(root,encoding='unicode')

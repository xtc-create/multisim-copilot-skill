"""PNG preview of a .ms14 drawing: part symbols, wires, labels. For checking layouts without Multisim."""
import math
import os
import tempfile
from PIL import Image, ImageDraw, ImageFont

from . import container, xmlio
from .writer import font_px

TEXTS = ('CIITSymTextCompName', 'CIITSymTextCompValue', 'CODNodeTextComp')
SHAPES = ('CODLineComp', 'CODMultiLineComp', 'CODPolygonComp', 'CODRectComp', 'CODEllipseComp', 'CIITArcComp')


def _xf(e):
    g = lambda k, d: float(e.get('Transformer-' + k, d))
    return g('M00', 1), g('M01', 0), g('M10', 0), g('M11', 1), g('M20', 0), g('M21', 0)


def _mul(a, b):   # apply a, then b
    a00, a01, a10, a11, a20, a21 = a
    b00, b01, b10, b11, b20, b21 = b
    return (a00 * b00 + a01 * b10, a00 * b01 + a01 * b11, a10 * b00 + a11 * b10, a10 * b01 + a11 * b11,
            a20 * b00 + a21 * b10 + b20, a20 * b01 + a21 * b11 + b21)


def _pt(t, x, y):
    return x * t[0] + y * t[2] + t[4], x * t[1] + y * t[3] + t[5]


def _round(e, t):
    """Circle or arc -> list of points on it (arc: counter-clockwise on screen from Start to End)."""
    v = {k: float(e.get(k, 0)) for k in ('CenterX', 'CenterY', 'Radius1', 'Radius2', 'StartX', 'StartY', 'EndX', 'EndY')}
    rx, ry = v['Radius1'] or 1, v['Radius2'] or 1
    a, b = 0, -2 * math.pi
    if e.get('StartX') is not None:
        a, b = [math.atan2((v[k + 'Y'] - v['CenterY']) / ry, (v[k + 'X'] - v['CenterX']) / rx) for k in ('Start', 'End')]
        if b >= a:
            b -= 2 * math.pi
    return [_pt(t, v['CenterX'] + rx * math.cos(a + (b - a) * i / 32), v['CenterY'] + ry * math.sin(a + (b - a) * i / 32))
            for i in range(33)]


def _font(size):
    for name in ('arialbd.ttf', 'DejaVuSansCondensed-Bold.ttf'):
        try:
            return ImageFont.truetype(name, size), True
        except OSError:
            pass
    return ImageFont.load_default(), False


def _walk(e, t, out):
    cls = e.get('Class')
    inner = e[0] if e.tag == 'Item' and len(e) else e
    if inner is not e:
        cls = inner.get('Class')
    here = _mul(_xf(inner), t) if 'Transformer-M00' in inner.attrib else t
    if cls in SHAPES:
        if inner.get('CenterX') is not None:
            out['round'].append(_round(inner, here))
            return
        if inner.get('pt0X') is not None:
            pts = [(float(inner.get('pt0X')), float(inner.get('pt0Y'))), (float(inner.get('pt1X')), float(inner.get('pt1Y')))]
        else:
            p = inner.find('Points')
            pts = [(float(i.get('X')), float(i.get('Y'))) for i in p] if p is not None else []
        if cls in ('CODRectComp', 'CODEllipseComp') and len(pts) == 2:
            (x0, y0), (x1, y1) = pts
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        if pts:
            out['lines'].append(([_pt(here, *p) for p in pts], cls == 'CODPolygonComp' and inner.get('Brush-Style') == '0'))   # 1 = hollow
    elif cls in TEXTS and inner.get('Output'):
        lines = xmlio.unstr(inner.get('Output')).replace('\ue001', '\n').split('\n')
        color = '#d62828' if cls == 'CODNodeTextComp' else 'black'
        out['text'].append((_pt(here, 0, 0), '\n'.join(l.strip() for l in lines), color, font_px(inner)))
    elif cls == 'CIITLinkComp':
        out['wires'].append([(float(i.get('X')), float(i.get('Y'))) for i in inner.find('Points')])
        return
    for child in (inner.find('Objects') if inner.find('Objects') is not None else []):
        _walk(child, here, out)


def render(path, png=None, scale=3):
    """Draw the .ms14 to a PNG. Default place is a temp folder, so users only see their .ms14."""
    if png is None:
        d = os.path.join(tempfile.gettempdir(), 'multisim-copilot')
        os.makedirs(d, exist_ok=True)
        png = os.path.join(d, os.path.splitext(os.path.basename(path))[0] + '.png')
    root = xmlio.parse(container.read(path))
    objs = next(root.iter('CODComposite')).find('Objects')
    out = dict(lines=[], text=[], wires=[], round=[])
    for item in objs:
        _walk(item, (1, 0, 0, 1, 0, 0), out)
    pts = [p for l, _ in out['lines'] for p in l] + [p for w in out['wires'] for p in w] + [p for l in out['round'] for p in l] + [t[0] for t in out['text']]
    if not pts:
        raise ValueError('nothing drawn')
    x0, y0 = min(p[0] for p in pts) - 30, min(p[1] for p in pts) - 30
    x1, y1 = max(p[0] for p in pts) + 90, max(p[1] for p in pts) + 30
    img = Image.new('RGB', (int((x1 - x0) * scale), int((y1 - y0) * scale)), 'white')
    d = ImageDraw.Draw(img)
    f = lambda p: ((p[0] - x0) * scale, (p[1] - y0) * scale)
    for l, fill in out['lines']:
        if fill and len(l) > 2:
            d.polygon([f(p) for p in l], outline='#1f3a93', fill='#1f3a93')
        else:
            d.line([f(p) for p in l], fill='#1f3a93', width=2)
    for l in out['round']:
        d.line([f(p) for p in l], fill='#1f3a93', width=2)
    for w in out['wires']:
        d.line([f(p) for p in w], fill='#d62828', width=2)
        for p in (w[0], w[-1]):
            q = f(p)
            d.ellipse([q[0] - 3, q[1] - 3, q[0] + 3, q[1] + 3], fill='#d62828')
    for p, t, color, px in out['text']:                # real label size, so clashes show up here too
        font, full = _font(round(px * scale))
        d.text(f(p), t if full else t.replace('\u03a9', 'Ohm'), fill=color, font=font)
    img.save(png)
    return png

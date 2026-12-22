"""Read and write the XML inside .ms14 exactly as Multisim lays it out.

Multisim writes one element per line, no indentation, `<Tag a="1"/>` for empty elements, and sometimes a raw NUL
inside an attribute (standard XML parsers reject it, so it is swapped for a private character while parsed).
Strings in attributes carry a type prefix: `&ASC` + ASCII text, or `&UNI` + text with `_uc1XXXX` escapes.
"""
import unicodedata
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

_KEEP = {'\x00': '\ue000', '\n': '\ue001', '\r': '\ue002', '\t': '\ue003'}   # raw in attributes; parsers drop them
_BACK = {v: k for k, v in _KEEP.items()}


def _protect(text):
    out, tag, quote, start = [], False, False, 0
    for i, c in enumerate(text):          # inside a quoted attribute value, swap raw control chars for private ones
        if quote:
            if c == '"':
                quote = False
            elif c in _KEEP:
                out.append(text[start:i] + _KEEP[c]); start = i + 1
        elif tag:
            if c == '"':
                quote = True
            elif c == '>':
                tag = False
        elif c == '<':
            tag = True
    out.append(text[start:])
    return ''.join(out)


def parse(text):
    body = text[text.index('?>') + 2:] if text.startswith('<?xml') else text   # str input: no encoding juggling
    return ET.fromstring(_protect(body))


def _attr(v):
    v = escape(v, {'"': '&quot;', "'": '&apos;'})
    return '"%s"' % ''.join(_BACK.get(c, c) for c in v)


def _write(e, out):
    attrs = ''.join(' %s=%s' % (k, _attr(v)) for k, v in e.attrib.items())
    kids = list(e)
    text = (e.text or '').strip('\n')
    if not kids and not text:
        out.append('<%s%s/>\n' % (e.tag, attrs))
        return
    out.append('<%s%s>' % (e.tag, attrs) + ('\n' if kids else escape(text)))
    for k in kids:
        _write(k, out)
    out.append('</%s>\n' % e.tag)


def serialize(root, header='<?xml version="1.0" encoding="ASCII"?>\n'):
    out = [header]
    _write(root, out)
    return ''.join(out)


def s(text):
    """Python str -> Multisim attribute string ('' stays '', Multisim shows any prefix as text)."""
    if not text:
        return ''
    if all(32 <= ord(c) < 127 or c in '\n\t' for c in text):
        return '&ASC' + text
    return '&UNI' + ''.join(c if 32 <= ord(c) < 127 or c == '\n' else '_uc1%04x' % ord(c) for c in text)


def plain(text):
    """ASCII only, accents dropped (Pun\u00eb -> Pune): for fields that take no escapes."""
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()


def unstr(value):
    """Multisim attribute string -> Python str."""
    if value.startswith('&ASC'):
        return value[4:]
    if value.startswith('&UNI'):
        import re
        return re.sub(r'_uc1([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), value[4:])
    return value

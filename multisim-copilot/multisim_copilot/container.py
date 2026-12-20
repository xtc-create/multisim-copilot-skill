"""The .ms14 container: magic text, total size, then chunks of DCL-compressed XML.

Layout (little-endian):  b'MSMCompressedElectronicsWorkbenchXML'  u64 total_size
                         repeat: u32 chunk_size  u32 compressed_size  DCL stream
Multisim cuts the XML into chunks of at most 900000 bytes.
"""
import struct
from . import dcl

MAGIC = b'MSMCompressedElectronicsWorkbenchXML'
CHUNK = 900000


def read(path_or_bytes):
    """-> XML text of a .ms14 file."""
    b = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, 'rb').read()
    if not b.startswith(MAGIC):
        raise ValueError('not a Multisim .ms14 file')
    total, = struct.unpack_from('<Q', b, len(MAGIC))
    pos, out = len(MAGIC) + 8, bytearray()
    while len(out) < total:
        usize, csize = struct.unpack_from('<II', b, pos)
        pos += 8
        data, end = dcl.explode(b[pos:pos + csize])
        if len(data) != usize:
            raise ValueError('chunk size mismatch at byte %d' % pos)
        out += data
        pos += csize
    return out.decode('latin-1')


def write(xml, path=None):
    """XML text -> .ms14 bytes (written to path when given)."""
    raw = xml.encode('latin-1') if isinstance(xml, str) else bytes(xml)
    parts = [MAGIC, struct.pack('<Q', len(raw))]
    for i in range(0, len(raw), CHUNK):
        piece = raw[i:i + CHUNK]
        z = dcl.implode(piece)
        parts += [struct.pack('<II', len(piece), len(z)), z]
    b = b''.join(parts)
    if path:
        open(path, 'wb').write(b)
    return b

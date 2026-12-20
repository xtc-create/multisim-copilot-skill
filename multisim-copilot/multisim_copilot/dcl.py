"""PKWARE Data Compression Library (DCL) "implode" format: decoder and encoder.

Multisim compresses the XML inside .ms14 files with it. Written from the published format description:
header byte 0 = literal mode (0 raw, 1 Huffman-coded), byte 1 = dictionary bits (4, 5 or 6 -> 1, 2 or 4 KB);
then an LSB-first bit stream of literals and (length, distance) copies; length 519 ends the stream.
"""

# Fixed Huffman code lengths, run-length packed: each byte = (repeat - 1) << 4 | bit length.
_LIT = bytes([11, 124, 8, 7, 28, 7, 188, 13, 76, 4, 10, 8, 12, 10, 12, 10, 8, 23, 8, 9, 7, 6, 7, 8, 7, 6, 55, 8, 23,
              24, 12, 11, 7, 9, 11, 12, 6, 7, 22, 5, 7, 24, 6, 11, 9, 6, 7, 22, 7, 11, 38, 7, 9, 8, 25, 11, 8, 11, 9,
              12, 8, 12, 5, 38, 5, 38, 5, 11, 7, 5, 6, 21, 6, 10, 53, 8, 7, 24, 10, 27, 44, 253, 253, 253, 252, 252,
              252, 13, 12, 45, 12, 45, 12, 61, 12, 45, 44, 173])
_LEN = bytes([2, 35, 36, 53, 38, 23])
_DIST = bytes([2, 20, 53, 230, 247, 151, 248])
LEN_BASE = (3, 2, 4, 5, 6, 7, 8, 9, 10, 12, 16, 24, 40, 72, 136, 264)
LEN_EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8)
END = 519


def _lengths(packed):
    out = []
    for b in packed:
        out += [b & 15] * ((b >> 4) + 1)
    return out


def _codes(lengths):
    """Canonical codes, as the stream stores them: bit-inverted, first bit = most significant -> {(len, code): sym}
    for decoding and [(len, lsb-first bits)] for encoding."""
    dec, enc, code = {}, [None] * len(lengths), 0
    for n in range(1, 16):
        for sym, l in enumerate(lengths):
            if l == n:
                dec[(n, code)] = sym
                inv = ~code & ((1 << n) - 1)                       # stored inverted ...
                enc[sym] = (n, int(format(inv, '0%db' % n)[::-1], 2))   # ... and read most significant bit first
                code += 1
        code <<= 1
    return dec, enc


LIT_DEC, LIT_ENC = _codes(_lengths(_LIT))
LEN_DEC, LEN_ENC = _codes(_lengths(_LEN))
DIST_DEC, DIST_ENC = _codes(_lengths(_DIST))


class _Bits:
    def __init__(self, data, pos):
        self.data, self.pos, self.buf, self.n = data, pos, 0, 0

    def get(self, k):
        while self.n < k:
            if self.pos >= len(self.data):
                raise ValueError('DCL stream ended early')
            self.buf |= self.data[self.pos] << self.n
            self.pos += 1
            self.n += 8
        v = self.buf & ((1 << k) - 1)
        self.buf >>= k
        self.n -= k
        return v

    def sym(self, table):
        code = 0
        for n in range(1, 14):
            code = (code << 1) | (self.get(1) ^ 1)
            s = table.get((n, code))
            if s is not None:
                return s
        raise ValueError('bad DCL code')


def explode(data, pos=0):
    """Decompress one DCL stream starting at data[pos]. Returns (bytes, position after the stream)."""
    coded, dbits = data[pos], data[pos + 1]
    if coded not in (0, 1) or dbits not in (4, 5, 6):
        raise ValueError('not a DCL stream (header %r)' % data[pos:pos + 2])
    bits, out = _Bits(data, pos + 2), bytearray()
    while True:
        if bits.get(1):
            s = bits.sym(LEN_DEC)
            length = LEN_BASE[s] + bits.get(LEN_EXTRA[s])
            if length == END:
                return bytes(out), bits.pos
            k = 2 if length == 2 else dbits
            dist = (bits.sym(DIST_DEC) << k) + bits.get(k) + 1
            if dist > len(out):
                raise ValueError('DCL distance too far back')
            start = len(out) - dist
            for i in range(length):                       # copies may overlap themselves
                out.append(out[start + i])
        else:
            out.append(bits.sym(LIT_DEC) if coded else bits.get(8))


class _Writer:
    def __init__(self):
        self.out, self.buf, self.n = bytearray(), 0, 0

    def put(self, v, k):
        self.buf |= v << self.n
        self.n += k
        while self.n >= 8:
            self.out.append(self.buf & 255)
            self.buf >>= 8
            self.n -= 8

    def code(self, entry):
        self.put(entry[1], entry[0])

    def flush(self):
        if self.n:
            self.out.append(self.buf & 255)
        return bytes(self.out)


def _put_length(w, length):
    s = 1 if length == 2 else max((i for i in range(16) if i != 1 and LEN_BASE[i] <= length), key=LEN_BASE.__getitem__)
    w.code(LEN_ENC[s])
    w.put(length - LEN_BASE[s], LEN_EXTRA[s])


def implode(data, dbits=6, coded=True):
    """Compress with coded literals and a 4 KB window (what Multisim writes). Greedy LZ77 with hash chains."""
    size, w = 1 << dbits, _Writer()
    w.put(1 if coded else 0, 8)
    w.put(dbits, 8)
    heads, i, n = {}, 0, len(data)
    while i < n:
        best_len = best_dist = 0
        if i + 2 < n:
            key = data[i:i + 3]
            for j in reversed(heads.get(key, ())):
                d = i - j
                if d > size * 64:                       # max distance: 64 high codes x 2**dbits
                    break
                m = 3
                while m < 518 and i + m < n and data[j + m] == data[i + m]:
                    m += 1
                if m > best_len:
                    best_len, best_dist = m, d
                    if m == 518:
                        break
        if best_len >= 3:
            w.put(1, 1)
            _put_length(w, best_len)
            d = best_dist - 1
            w.code(DIST_ENC[d >> dbits])
            w.put(d & (size - 1), dbits)
            step = best_len
        else:
            w.put(0, 1)
            if coded:
                w.code(LIT_ENC[data[i]])
            else:
                w.put(data[i], 8)
            step = 1
        for k in range(i, min(i + step, n - 2)):
            lst = heads.setdefault(data[k:k + 3], [])
            lst.append(k)
            if len(lst) > 32:                            # bounded chain keeps it fast
                del lst[0]
        i += step
    w.put(1, 1)
    _put_length(w, END)
    return w.flush()

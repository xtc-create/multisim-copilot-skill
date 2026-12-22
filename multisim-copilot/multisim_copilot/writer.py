"""Build a .ms14 from parts and wires.

    d = Design('divider')
    r1 = d.add('resistor', 'R1', 10, 5, value='10k')
    v1 = d.add('dc_power', 'V1', 2, 8, value=12)
    g = d.add('ground', '0', 2, 14)
    d.wire(v1['1'], r1['1']); d.wire(r1['2'], ...); d.save('divider.ms14')

Positions are grid cells (1 cell = 9 Multisim units, the sheet's snap grid). Parts are copied from bundles cut out
of files Multisim saved (parts.py) and get fresh IDs and GUIDs; wires are routed with one bend.
"""
import math
import os
import re
import uuid

from . import analyses, container, parts, xmlio

GRID = 9
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
ID_ATTRS = ('ID', 'CiID', 'CiComponent', 'Component', 'PortID', 'SymCompID', 'Connect1', 'Connect2', 'Node', 'NodeText')
ROT = {0: (1, 0, 0, 1), 90: (0, 1, -1, 0), 180: (-1, 0, 0, -1), 270: (0, -1, 1, 0)}   # M00 M01 M10 M11


def _guid():
    return '{%s}' % str(uuid.uuid4()).upper()


def _num(v):
    return ('%g' % v) if v != int(v) else str(int(v))


def _xf(e):
    g = lambda k, d: float(e.get('Transformer-' + k, d))
    return g('M00', 1), g('M01', 0), g('M10', 0), g('M11', 1), g('M20', 0), g('M21', 0)


def _apply(t, x, y):
    m00, m01, m10, m11, m20, m21 = t
    return x * m00 + y * m10 + m20, x * m01 + y * m11 + m21


class Pin:
    def __init__(self, part, name, connector, port_id):
        self.part, self.name, self.connector, self.port_id = part, name, connector, port_id

    @property
    def xy(self):
        sym = self.part.symbol[0]
        pin_sym = self.part.pin_symbols[self.name]
        x, y = float(self.connector.get('ptCenterX')), float(self.connector.get('ptCenterY'))
        x, y = _apply(_xf(pin_sym), x, y)
        x, y = _apply(_xf(sym), x, y)
        return int(round(x)), int(round(y))

    @property
    def out(self):
        """Unit step (dx, dy) pointing away from the part body, from the pin's lead line."""
        sym, ps = _xf(self.part.symbol[0]), _xf(self.part.pin_symbols[self.name])
        lead = next(self.part.pin_symbols[self.name].iter('CODLineComp'), None)
        x, y = self.xy
        if lead is None:
            return (0, -1)
        ends = [_apply(sym, *_apply(ps, float(lead.get(k + 'X')), float(lead.get(k + 'Y')))) for k in ('pt0', 'pt1')]
        inner = max(ends, key=lambda p: abs(p[0] - x) + abs(p[1] - y))
        dx, dy = x - inner[0], y - inner[1]
        return ((1 if dx > 0 else -1), 0) if abs(dx) >= abs(dy) else (0, (1 if dy > 0 else -1))

    @property
    def inner(self):
        """Point where the pin's lead meets the body."""
        dx, dy = self.out
        x, y = self.xy
        lead = next(self.part.pin_symbols[self.name].iter('CODLineComp'), None)
        n = 1 if lead is None else max(1, round(abs(float(lead.get('pt1X')) - float(lead.get('pt0X'))) +
                                              abs(float(lead.get('pt1Y')) - float(lead.get('pt0Y')))) / GRID)
        return x - dx * GRID * n, y - dy * GRID * n

    def __repr__(self):
        return '%s.%s' % (self.part.refdes, self.name)


class Part:
    def __init__(self, refdes, kind, comp_item, ports, symbol):
        self.refdes, self.kind, self.comp_item, self.ports, self.symbol = refdes, kind, comp_item, ports, symbol
        self.pin_symbols, self.pins = {}, {}
        port_name = {p.get('CiID'): xmlio.unstr(p[0].get('LocalName')) for p in ports}
        for ps in symbol.iter('CIITPinSymbolComp'):
            name = xmlio.unstr(ps.get('PinName'))
            self.pin_symbols[name] = ps
            conn = next(ps.iter('CIITPinConnectorComp'))
            self.pins[name] = Pin(self, name, conn, ps.get('PortID'))
            assert port_name.get(ps.get('PortID')) is not None, 'pin %s has no port' % name

    def __getitem__(self, name):
        if name not in self.pins:
            raise KeyError('%s has pins %s, not %r' % (self.refdes, sorted(self.pins), name))
        return self.pins[name]


class Design:
    def __init__(self, title, template=None, library=None):
        self.title = re.sub(r'[^\w\-]', '_', xmlio.plain(title)) or 'circuit'
        self.root = xmlio.parse(container.read(template or os.path.join(DATA, 'empty.ms14')))
        self.lib = parts.load_library(library or default_library())
        self.diagram = next(self.root.iter('CIITDiagram'))
        self.elements = self.diagram.find('Elements')
        self.circuit_item = next(i for i in self.elements if i.get('Class') == 'CiCircuit')
        self.circuit = self.circuit_item[0]
        comp = next(self.diagram.iter('CODComposite'))
        self.objects, self.refs = comp.find('Objects'), comp.find('ReferencedComponents')
        sheet = next(e for e in self.root.iter() if e.get('Class') == 'CSheetComponent')
        sub = next(e for e in self.root.iter() if e.get('DocType') == '&ASCSCH_CAPDESIGN')
        self.tree_guids = '%s/%s/' % (sheet.get('GUID'), sub.get('SheetID'))
        ids = [int(v) for e in self.root.iter() for k, v in e.attrib.items() if k in ID_ATTRS and v.isdigit()]
        self._next = max(ids + [0]) + 1000
        self.parts, self.wires, self.used = [], [], {}
        self.shift = (0, 0)                 # sheet units the whole drawing moved by _center
        self.drawn = []                     # wire pieces, once saved
        self.models, self.show_nets = {}, True     # CiModel entries by name; write net names on the wires?
        self.net_names, self.analyses = {}, []     # pin -> net name the user gave; analyses to save

    def _id(self):
        self._next += 8
        return str(self._next)

    # ---------- parts
    def add(self, kind, refdes, x, y, rot=0, value=None, model=None, freq=None, offset=None, phase=None):
        """Place a part from the library at grid cell (x, y). value: '10k', '100n', 12 ...; model: catalog part
        dict (catalog.Catalog.part) to swap the SPICE model of a transistor/diode bundle."""
        if kind not in self.lib['parts']:
            raise KeyError('no %r in the part library (have %s)' % (kind, sorted(self.lib['parts'])))
        extra = {k: v for k, v in (('freq', freq), ('offset', offset), ('phase', phase)) if v is not None}
        if extra and kind not in SOURCES:
            raise ValueError('%s: %s only work on %s, not %s' % (refdes, '/'.join(extra), ', '.join(SOURCES), kind))
        b = self.lib['parts'][kind]
        comp_item = xmlio.parse(b['component'])
        ports = [xmlio.parse(p) for p in b['ports']]
        symbol = xmlio.parse(b['symbol'])
        pieces = [comp_item] + ports + [symbol]
        for c in symbol.iter('CIITPinConnectorComp'):          # forget the donor's wires
            cl = c.find('ConnectList')
            if cl is not None:
                for k in list(cl):
                    cl.remove(k)
        for p in ports:
            nodes = p[0].find('Nodes')
            for k in list(nodes):
                nodes.remove(k)
        remap = {}
        for piece in pieces:
            for e in piece.iter():
                for k in ('ID', 'CiID'):
                    v = e.get(k)
                    if v and v.isdigit() and v not in remap and (e.tag == 'Item' and len(e) or k == 'CiID' and e.get('Class')):
                        remap[v] = self._id()
        for piece in pieces:
            for e in piece.iter():
                for k in ID_ATTRS:
                    if e.get(k) in remap:
                        e.set(k, remap[e.get(k)])
        comp = comp_item[0]
        comp.set('Circuit', self.circuit_item.get('CiID'))
        for p in ports:
            p[0].set('Component', comp_item.get('CiID'))
        guid = _guid()
        comp.set('InstanceID', guid)
        comp.set('LocalName', xmlio.s(refdes))
        for t in symbol.iter('CIITSymTextCompName'):
            t.set('Output', xmlio.s(refdes if kind != 'ground' else ''))
        for e in symbol.iter('Element'):
            for it in e:
                it.set('Guid', _guid())
                if e.get('NetModifier') == '&ASCNI_EWB_NET_GLOBAL':      # a supply symbol names its net, sheet-wide
                    it.set('Value', xmlio.s(refdes))
        sym = symbol[0]
        rotate_drawing(sym, rot)
        sym.set('Transformer-M20', '0')
        sym.set('Transformer-M21', '0')
        pts = []                                   # centre the pins on the cell; shift in whole grid steps
        for ps in symbol.iter('CIITPinSymbolComp'):
            c = next(ps.iter('CIITPinConnectorComp'))
            pts.append(_apply(_xf(sym), *_apply(_xf(ps), float(c.get('ptCenterX')), float(c.get('ptCenterY')))))
        cx = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2
        cy = (min(p[1] for p in pts) + max(p[1] for p in pts)) / 2
        tx, ty = x * GRID - cx, y * GRID - cy                     # centre on the cell, then snap the pins to the grid
        snap = lambda v: math.floor(v / GRID + 0.5) * GRID       # not round(): it rounds .5 to even
        tx += snap(pts[0][0] + tx) - (pts[0][0] + tx)
        ty += snap(pts[0][1] + ty) - (pts[0][1] + ty)
        sym.set('Transformer-M20', _num(round(tx, 6)))
        sym.set('Transformer-M21', _num(round(ty, 6)))
        place_labels(sym, rot)
        if value is not None or extra:
            self._set_value(refdes, kind, comp, symbol, value, **extra)
        if model is not None:
            self._set_model(refdes, kind, b, comp, symbol, model)
        self._link_model(comp)
        self.elements.insert(list(self.elements).index(self.circuit_item), comp_item)
        for p in ports:
            self.elements.insert(list(self.elements).index(self.circuit_item), p)
        self.objects.append(symbol)
        ET_item(self.circuit.find('Components'), comp_item.get('CiID'))
        part = Part(refdes, kind, comp_item, ports, symbol)
        part.guid, part.bundle, part.at = guid, b, (x, y)
        part.model_name = model['name'] if model is not None else None
        self.parts.append(part)
        return part

    def _set_value(self, ref, kind, comp, symbol, value, freq=None, offset=None, phase=None):
        """Check every field, then write it everywhere the kind keeps it (text fields, parameter list, label)."""
        pl = next(comp.iter('CiaParamList'), None)
        params = pl.find('parameters') if pl is not None else None
        doubles = pl.find('doubles') if pl is not None else None
        if kind not in FIELDS or params is None:
            raise ValueError('%s: setting a value on %s is not supported yet' % (ref, kind))

        def get(i):
            return xmlio.unstr(params[i].get('Value'))

        def put(i, t):
            params[i].set('Value', xmlio.s(t))
            if doubles is not None and len(doubles) > i:
                doubles[i].set('Value', _num(parse_si(t)))

        def chk(field, text, unit):
            return check_value(ref, kind, field, text, unit)
        if kind in SOURCES:                     # never keep what the NI sample circuit happened to use
            freq, offset, phase = ('50' if kind == 'ac_power' else '1k') if freq is None else freq, offset or 0, phase or 0
        if kind in ('resistor', 'capacitor', 'inductor', 'potentiometer'):
            unit = FIELDS[kind][0][2]
            text = chk('value', value, unit)
            cs = list(comp.iter('CiaCString'))
            cs[1].set('String', xmlio.s(text))
            cs[2].set('String', xmlio.s(text + unit))
            put(FIELDS[kind][0][1], text)
            show = text + unit
        elif kind in ('dc_power', 'vcc'):
            text = chk('value', value, 'V')
            put(FIELDS[kind][0][1], text)
            show = text + 'V '
        elif kind in ('ac_voltage', 'ac_power'):
            new = {1: chk('value', value, 'V'), 3: chk('offset', offset, 'V'), 5: chk('freq', freq, 'Hz'),
                   11: chk('phase', phase, '\u00b0')}
            for i, t in new.items():
                if t is not None:
                    put(i, t)
            show = '%sV%s \n%sHz \n%s\u00b0 ' % (get(1), 'pk' if kind == 'ac_voltage' else 'rms', get(5), get(11))
        else:                                   # pulse_voltage: value = pulsed level, offset = initial level
            v2, v1 = chk('value', value, 'V'), chk('offset', offset, 'V')
            f, ph = chk('freq', freq, 'Hz'), chk('phase', phase, '\u00b0')
            period = 1 / parse_si(f)            # 50 % duty square wave, 1 ns edges
            put(1, v1)
            if v2 is not None:
                put(3, v2)
            put(5, fmt_si(parse_si(ph) % 360 / 360 * period))
            for i in (7, 9):
                put(i, fmt_si(min(1e-9, period / 100)))
            put(11, fmt_si(period / 2))
            put(13, fmt_si(period))
            show = '%sV %sV \n%ss %ss ' % (get(1), get(3), get(11), get(13))
        for t in symbol.iter('CIITSymTextCompValue'):
            t.set('Output', xmlio.s(show))

    def _set_model(self, ref, kind, bundle, comp, symbol, part):
        if part['family'] not in FAMILIES.get(kind, ()):
            fits = [k for k, fams in FAMILIES.items() if part['family'] in fams and k in self.lib['parts']]
            raise ValueError('%s: %s is a %s part, it does not fit kind "%s"%s' % (
                ref, part['name'], part['family'], kind, '; use kind "%s"' % fits[0] if fits else ''))
        sec = part['sections'][0]
        inline = '.MODEL' in (sec.get('template') or '').upper()                  # LEDs carry the model in there
        if not sec.get('template') or not (sec.get('model') or inline) or sec.get('model_id') in ('DUMMY', 'EMPTY'):
            raise ValueError('%s: %s has no SPICE model in the database; pick another part' % (ref, part['name']))
        clean = lambda t: xmlio.unstr('&UNI' + (t or '').replace('\r\n', '\n')).rstrip()     # database text, \u00b5 decoded
        template = fit_template(ref, kind, part['name'], clean(sec['template']),
                                {xmlio.unstr(p.get('PinName')) for p in symbol.iter('CIITPinSymbolComp')})
        model = clean(sec['model'])                       # Multisim never saves a blank line at its end
        bare = lambda t: t.strip(' \n\ue001')
        old_tmpl = next((xmlio.unstr(e.get('String')) for e in comp.iter('CiaSpiceTmpltExprt')), None)
        for e in comp.iter('CiaSpiceTmpltExprt'):         # .MODEL and .SUBCKT parts need different templates
            e.set('String', xmlio.s(template + '\n'))
        for c in comp.iter('CiaCollString'):
            strings = list(c.find('strings'))
            for it in strings:
                if old_tmpl and bare(xmlio.unstr(it.get('Value', ''))) == bare(old_tmpl):      # same line, kept twice
                    it.set('Value', xmlio.s(template))
            # 0 family, 1 part name, 3 name of the model, 5 model text
            if len(strings) < 6 or xmlio.unstr(strings[1].get('Value', '')) != bundle['name']:
                continue
            for i, v in ((0, part['family']), (1, part['name']), (3, sec['model_id']), (5, model)):
                strings[i].set('Value', xmlio.s(v))       # the netlist calls the model by 3, so it must match 5
        for t in symbol.iter('CIITSymTextCompValue'):
            t.set('Output', xmlio.s(part['name'] if kind != 'led' else ''))      # Multisim never labels an LED's type

    def _link_model(self, comp):
        """A part with model text points (Model=) to a CiModel entry that defines it as ID__FAMILY__1; parts share it.
        Without the entry Multisim takes the name from the text's first line, and finds none if that is a comment."""
        s = [xmlio.unstr(i.get('Value', '')) for i in next(comp.iter('CiaCollString')).find('strings')]
        text = s[5].replace('\ue001', '\n') if len(s) > 13 else ''
        if not text:
            comp.attrib.pop('Model', None)
            return
        name = '%s__%s__1' % (s[3], s[0])
        if name not in self.models:
            text, n = re.subn(r'(?im)^(\s*\.(?:subckt|model)\s+)%s(?![^\s(])' % re.escape(s[3]), lambda m: m.group(1) + name, text, count=1)
            if not n:
                raise ValueError('the model text of %s does not define %s; pick another part' % (s[1], s[3]))
            id_ = self._id()
            item = ET_sub(self.elements, 'Item', CiID=id_, Class='CiModel')           # after the circuit
            m = ET_sub(item, 'CiModel', Class='CiModel', LocalName=xmlio.s(name), ChangedByUser='0', Scope=self.circuit_item.get('CiID'))
            a = ET_sub(m, 'Attributes')
            ET_sub(a, 'Item')
            ET_sub(ET_sub(a, 'Item'), 'CiaCString', Class='CiaCString', String=xmlio.s(text))
            lists = ET_sub(ET_sub(a, 'Item'), 'CiaParamList', Class='CiaParamList')
            for tag in ('doubles', 'strings', 'parameters', 'paramindicators'):
                ET_sub(lists, tag)
            count = ET_sub(ET_sub(a, 'Item'), 'CiaModelDataRefCount', Class='CiaModelDataRefCount', RefCnt='0')
            strings = ET_sub(ET_sub(ET_sub(a, 'Item'), 'CiaCollString', Class='CiaCollString'), 'strings')
            for v in [''] * 13 + [s[13]]:
                ET_sub(strings, 'Item', Value=xmlio.s(v))
            ET_item(self.circuit.find('Models'), id_)
            self.models[name] = id_, count
        id_, count = self.models[name]
        count.set('RefCnt', str(int(count.get('RefCnt')) + 1))
        comp.set('Model', id_)

    # ---------- named nets and analyses
    def name_net(self, name, pin):
        """Call the net that `pin` is on `name` (Multisim shows it on the wire; analyses plot V(name))."""
        if not isinstance(name, str) or not analyses.NAME_RE.match(name.lower()) or name.lower() in analyses.RESERVED:
            raise ValueError('net name %r: use a letter, then letters, digits or _ (max 16), and not a SPICE word '
                             'like %s' % (name, ', '.join(sorted(analyses.RESERVED))))
        name = name.lower()
        if name in self.net_names.values():
            raise ValueError('net name %r is used twice' % name)
        self.net_names[pin] = name

    def analysis(self, type, **settings):
        """Save an analysis in the file: 'ac' (start, stop, points, sweep, scale), 'tran' (start, stop) or 'op';
        all take plot=[...] and title. Run (F5) in Multisim starts them."""
        self.analyses.append(analyses.check(dict(settings, type=type)))

    def _named_nets(self):
        """[(pins, name)]: ground nets are '0', a supply symbol (vcc) names its net, named nets keep their name, the
        rest are numbered 1, 2, ..."""
        out, n = [], 0
        supplies = {p.refdes.lower() for p in self.parts if p.kind == 'vcc'}
        for group in self._nets():
            names = {self.net_names[p] for p in group if p in self.net_names}
            gnd = any(p.part.kind == 'ground' for p in group)
            vcc = {p.part.refdes for p in group if p.part.kind == 'vcc'}
            if len(names) > 1:
                raise ValueError('net names %s are on the same net; keep one' % ', '.join(sorted(names)))
            if len(vcc) > 1 or gnd and vcc:
                raise ValueError('short circuit: %s on one net' % ' and '.join(sorted(vcc) + ['ground'] * gnd))
            if gnd and names:
                raise ValueError('net %r is the ground net, which is always called 0' % names.pop())
            if vcc and names - {v.lower() for v in vcc}:
                raise ValueError('net %r is already named %s by its supply symbol; use V(%s)'
                                 % (names.pop(), *vcc, *vcc))
            if names & supplies and not vcc:
                raise ValueError('net name %r is taken by a supply symbol' % names.pop())
            if not gnd and not names and not vcc:
                n += 1
            out.append((group, '0' if gnd else vcc.pop() if vcc else names.pop() if names else str(n)))
        used = {name.lower() for _, name in out}
        for pin, name in self.net_names.items():
            if name not in used:
                raise ValueError('net %r: pin %r is not wired to anything' % (name, pin))
        return out

    def _net_label(self, link, name):
        """Mark a wire with the user's net name, the way Multisim's own Net name dialog does."""
        guid = _guid()
        mi = link.find('ElectricalObject').find('ModifierInfo')
        el = ET_sub(mi, 'Element', NetModifier=xmlio.s('NI_EWB_NET_NAME'))
        ET_sub(el, 'Item', Value=xmlio.s(name), Guid=guid)
        labels = next(self.root.iter('NetLabels'))
        item = next((i for i in labels if i.get('TreeInstanceProxy') == xmlio.s(self.tree_guids)), None)
        if item is None:
            item = ET_sub(labels, 'Item', TreeInstanceProxy=xmlio.s(self.tree_guids))
            ET_sub(item, 'Items')
        ET_sub(item.find('Items'), 'CSchDesignNetLabel', Class='CSchDesignNetLabel', Modifier='4', Value='', ID=guid,
               Priority='0', LastOverruleName=xmlio.s(name), LastNetName=xmlio.s(name), LastLocalName=xmlio.s(name))

    # ---------- wires
    def wire(self, *pins):
        """Connect pins in a chain: wire(a, b, c) = a-b and b-c."""
        for a, b in zip(pins, pins[1:]):
            self.wires.append((a, b))

    def _nets(self):
        parent = {}

        def find(p):
            while parent.setdefault(p, p) is not p:
                p = parent[p]
            return p
        for a, b in self.wires:
            parent[find(a)] = find(b)
        groups = {}
        for part in self.parts:
            for pin in part.pins.values():
                groups.setdefault(find(pin), []).append(pin)
        return [g for g in groups.values() if len(g) > 1 or any(p.part.kind == 'ground' for p in g)]

    def _boxes(self):
        """Body box of every part: the box of its pins' inner ends, at least one cell thick."""
        out = []
        for p in self.parts:
            pts = [q.inner for q in p.pins.values()]
            x0, x1 = min(x for x, _ in pts), max(x for x, _ in pts)
            y0, y1 = min(y for _, y in pts), max(y for _, y in pts)
            if x1 - x0 < GRID:
                x0, x1 = x0 - GRID, x1 + GRID
            if y1 - y0 < GRID:
                y0, y1 = y0 - GRID, y1 + GRID
            out.append((p, x0, y0, x1, y1))
        return out

    def _route(self, a, b, taken):
        """Wire a->b: leave each pin outward one cell, then the cheapest of a few orthogonal paths that keeps off
        part bodies, other pins and wires already drawn (taken = list of segments)."""
        (ax, ay), (bx, by) = a.xy, b.xy
        sa = (ax + a.out[0] * GRID, ay + a.out[1] * GRID)
        sb = (bx + b.out[0] * GRID, by + b.out[1] * GRID)
        (x0, y0), (x1, y1) = sa, sb
        xm, ym = (x0 + x1) // 2 // GRID * GRID, (y0 + y1) // 2 // GRID * GRID
        mids = [[(x1, y0)], [(x0, y1)], [(xm, y0), (xm, y1)], [(x0, ym), (x1, ym)]]
        away = lambda p, s, pin: (p[0] - s[0]) * pin.out[0] + (p[1] - s[1]) * pin.out[1] >= 0     # keeps the lead
        for k in (-4, -3, -2, -1, 1, 2, 3, 4):          # detours, for when something is in the way
            for p, q in [((x0, y + k * GRID), (x1, y + k * GRID)) for y in (y0, y1)] + \
                        [((x + k * GRID, y0), (x + k * GRID, y1)) for x in (x0, x1)]:
                if away(p, sa, a) and away(q, sb, b):
                    mids.append([p, q])
        candidates = [[(ax, ay), sa] + m + [sb, (bx, by)] for m in mids]   # always a short straight lead off each pin
        if (ax == bx and a.out[1] == -b.out[1] != 0 and (by - ay) * a.out[1] > 0) or \
           (ay == by and a.out[0] == -b.out[0] != 0 and (bx - ax) * a.out[0] > 0):
            candidates.append([(ax, ay), (bx, by)])                          # pins face each other in line
        boxes = self._boxes()
        labels = [box for p in self.parts for box in label_boxes(p)]
        others = [q.xy for p in self.parts for q in p.pins.values() if q is not a and q is not b]

        def clean(pts):
            out = [pts[0]]
            for p in pts[1:]:
                if p == out[-1]:
                    continue
                if len(out) > 1 and (out[-2][0] == out[-1][0] == p[0] or out[-2][1] == out[-1][1] == p[1]):
                    out[-1] = p
                else:
                    out.append(p)
            return out

        def cost(pts):
            c = 0
            segs = list(zip(pts, pts[1:]))
            for i, ((px, py), (qx, qy)) in enumerate(segs):
                lx, hx, ly, hy = min(px, qx), max(px, qx), min(py, qy), max(py, qy)
                c += abs(qx - px) + abs(qy - py)
                c += sum(5000 for ox, oy in others if lx <= ox <= hx and ly <= oy <= hy)
                for part, x0_, y0_, x1_, y1_ in boxes:
                    if lx < x1_ and hx > x0_ and ly < y1_ and hy > y0_:
                        c += 3000
                c += sum(1000 for lx0, ly0, lx1, ly1 in labels if lx < lx1 and hx > lx0 and ly < ly1 and hy > ly0)
                for (rx, ry), (sx, sy) in taken:   # running on top of another wire (a shared lead off one pin is fine)
                    if {(rx, ry), (sx, sy)} & {(ax, ay), (bx, by)}:
                        continue
                    if px == qx == rx == sx and max(ly, min(ry, sy)) < min(hy, max(ry, sy)):
                        c += 2000
                    if py == qy == ry == sy and max(lx, min(rx, sx)) < min(hx, max(rx, sx)):
                        c += 2000
            if segs:   # first and last step must leave the pin outward
                (p0, p1), (q0, q1) = segs[0], segs[-1]
                if (p1[0] - p0[0]) * a.out[0] < 0 or (p1[1] - p0[1]) * a.out[1] < 0:
                    c += 4000
                if (q0[0] - q1[0]) * b.out[0] < 0 or (q0[1] - q1[1]) * b.out[1] < 0:
                    c += 4000
            return c + 20 * len(pts)
        best = min((clean(c) for c in candidates if len(c) > 1), key=cost)
        return best

    def _bus(self, group):
        """Rail for a net of 3+ pins that all point the same way up or down (a ground net always counts): every pin
        drops straight onto one horizontal rail; ground symbols hang under it. Returns [(a, b, route)] or None."""
        gnd = [q for q in group if q.part.kind == 'ground']
        rest = [q for q in group if q.part.kind != 'ground']
        if len(group) < 3 or not rest or any(q.out[0] for q in rest) or len({q.out[1] for q in rest}) != 1:
            return None
        down = rest[0].out[1] > 0
        if gnd and not down:
            return None
        ys = [q.xy[1] for q in rest]
        bus = (max(ys) + GRID) if down else (min(ys) - GRID)
        for g in gnd:                                  # ground pin two cells under the rail
            sym = g.part.symbol[0]
            sym.set('Transformer-M21', _num(float(sym.get('Transformer-M21')) + bus + 2 * GRID - g.xy[1]))
        pins = sorted(group, key=lambda q: q.xy[0])
        out = []
        for a, b in zip(pins, pins[1:]):
            (ax, ay), (bx, by) = a.xy, b.xy
            route = [(ax, ay), (ax, bus), (bx, bus), (bx, by)]
            clean = [route[0]] + [p for i, p in enumerate(route[1:], 1) if p != route[i - 1]]
            out.append((a, b, clean))
        return out

    def _edges(self, group):
        """Shortest tree over a net's pins (Manhattan distance): which pin pairs get a wire."""
        if len(group) < 2:
            return []
        done, rest, edges = [group[0]], list(group[1:]), []
        dist = lambda p, q: abs(p.xy[0] - q.xy[0]) + abs(p.xy[1] - q.xy[1])
        while rest:
            a, b = min(((a, b) for a in done for b in rest), key=lambda e: dist(*e))
            edges.append((a, b))
            done.append(b)
            rest.remove(b)
        return edges

    def _build_nets(self):
        net_tpl = self.lib['net']
        nodes_list = self.circuit.find('Nodes')
        stubbed = set()
        taken = self.drawn = []                    # every wire piece on the sheet

        def stub(cls, id_):
            if id_ not in stubbed:
                stubbed.add(id_)
                ET_sub(self.refs, 'Item', ID=id_, Class=cls)
        for group, name in self._named_nets():
            node = xmlio.parse(net_tpl['node'])
            node_id = self._id()
            node.set('CiID', node_id)
            ci = node[0]
            ci.set('LocalName', xmlio.s(name))
            ci.set('Circuit', self.circuit_item.get('CiID'))
            pl = ci.find('Ports')
            for k in list(pl):
                pl.remove(k)
            for p in group:
                ET_item(pl, p.port_id)
                port = next(pt for pt in p.part.ports if pt.get('CiID') == p.port_id)
                ET_item(port[0].find('Nodes'), node_id)
            self.elements.insert(list(self.elements).index(self.circuit_item), node)
            ET_item(nodes_list, node_id)
            bus = self._bus(group)
            links = [(a, b) for a, b, _ in bus] if bus else self._edges(group)
            fixed = {(a, b): r for a, b, r in bus} if bus else {}
            if not links:
                continue
            text = xmlio.parse(net_tpl['nodetext'])
            text_id = self._id()
            text.set('ID', text_id)
            x0, y0 = links[0][0].xy
            text[0].set('Transformer-M20', str(x0 + 3))
            text[0].set('Transformer-M21', str(y0 - 14))
            text[0].set('Output', '')
            named = name in self.net_names.values()
            drawn = []
            tl = text[0].find('Links')
            for k in list(tl):
                tl.remove(k)
            for a, b in links:
                link = xmlio.parse(net_tpl['link'])
                link_id = self._id()
                link.set('ID', link_id)
                L = link[0]
                ends = []
                for pin, xy in ((a, a.xy), (b, b.xy)):
                    end = xmlio.parse(net_tpl['end'])
                    end_id = self._id()
                    end.set('ID', end_id)
                    end[0].set('CenterX', str(xy[0]))
                    end[0].set('CenterY', str(xy[1]))
                    cl = end[0].find('ConnectList')
                    for k in list(cl):
                        cl.remove(k)
                    conn_id = pin_connector_id(pin)
                    ET_sub(cl, 'Item', ID=conn_id, Class='CIITPinConnectorComp')
                    ET_sub(pin.connector.find('ConnectList'), 'Item', ID=end_id, Class='CODPinComp')
                    self.refs.append(end)
                    stub('CIITPinConnectorComp', conn_id)
                    ends.append(end_id)
                L.set('Connect1', ends[0])
                L.set('Connect2', ends[1])
                L.set('Node', node_id)
                L.set('NodeText', text_id)
                pts = L.find('Points')
                for k in list(pts):
                    pts.remove(k)
                route = fixed.get((a, b)) or self._route(a, b, taken)
                taken.extend(zip(route, route[1:]))
                drawn.extend(zip(route, route[1:]))
                for x, y in route:
                    ET_sub(pts, 'Item', X=str(int(x)), Y=str(int(y)))
                mi = L.find('ElectricalObject').find('ModifierInfo')
                for k in list(mi):
                    mi.remove(k)
                if named and self.show_nets:
                    L.set('ShowWhenNetSet', '1')           # on every wire of the net, or Multisim hides the name
                if named and (a, b) == links[0]:
                    self._net_label(L, name)
                self.objects.append(link)
                stub('CIITLinkComp', link_id)
                ET_sub(tl, 'Item', ID=link_id, Class='CIITLinkComp')
            if named and self.show_nets:                   # show the name on the wire, clear of parts and labels
                text[0].set('Output', xmlio.s(name))
                x, y = self._label_spot(drawn, len(name))
                text[0].set('Transformer-M20', _num(x))
                text[0].set('Transformer-M21', _num(y))
            self.objects.append(text)
            stub('CODNodeTextComp', text_id)

    def _label_spot(self, segments, chars):
        """Top-left corner for a net name: over the middle of the longest free horizontal wire piece, else right of
        the longest vertical one."""
        w, h = 8 * chars, 13
        boxes = [part_box(p) for p in self.parts]
        spots = []
        for (ax, ay), (bx, by) in segments:
            flat = ay == by
            spot = ((ax + bx - w) / 2, ay - h - 1) if flat else (ax + 3, (ay + by - h) / 2)
            hit = sum(spot[0] < b[2] and b[0] < spot[0] + w and spot[1] < b[3] and b[1] < spot[1] + h for b in boxes)
            spots.append((hit, not flat, -abs(bx - ax) - abs(by - ay), spot))
        return min(spots)[3]

    # ---------- bookkeeping
    def _bookkeeping(self, path):
        base = xmlio.plain(os.path.basename(path))
        file_ = 'C:\\Multisim\\' + base     # Multisim stores a path; not the real one (user name in it)
        cir = next(self.root.iter('CIRToInfoMap'))
        guids = next(self.root.iter('RefDesGUIDsForSave'))
        vpins = next(self.root.iter('ComponentPins'))
        vitem = ET_sub(vpins, 'Item', TreeInstanceProxy=xmlio.s(self.tree_guids))
        vitems = ET_sub(vitem, 'Items')
        prefixes = {}
        for part in self.parts:
            b = part.bundle
            if b['info']:
                info = b['info'].replace('{{FILE}}', file_).replace('{{TITLE}}', self.title)
                e = xmlio.parse(info)
                e.set('CIRKey', xmlio.s(part.refdes))
                prefix = re.sub(r'\d+$', '', part.refdes)
                number = part.refdes[len(prefix):] or '0'
                ri = e.find('RefDesInfo')
                ri.set('IRPrefix', xmlio.s(prefix))
                ri.set('IRNumber', number)
                d = ri.find('RefDesInfoData')
                d.set('RefDes', re.sub(r'(!0!0!0)[^!]*(!0)', lambda m: m.group(1) + part.refdes + m.group(2), d.get('RefDes'), count=1))
                d.set('RefDesStrSize', str(len(xmlio.unstr(d.get('RefDes')).replace('!0', '0')) + 2))
                d.set('Prefix', xmlio.s(prefix))
                d.set('Number', number)
                cir.append(e)
                prefixes.setdefault(prefix, []).append(int(number) if number.isdigit() else 0)
            ET_sub(guids, 'Item', TreeInstancePath=xmlio.s('/%s/%s//%s/1/' % (file_, base, self.title)),
                   TreeInstanceGuidPath=xmlio.s(self.tree_guids), CiCompGUID=xmlio.s(part.guid), InstanceGUID=_guid(),
                   Gateswap='-1', Pinswap='-1', ComponentSpaceing='-1', AnimationState='0', ComponentGroup='')
            for v in b['vpins']:
                e = xmlio.parse(v)
                e.set('GUID', part.guid)
                e.set('lastnet', '')
                vitems.append(e)
        usage = next(self.root.iter('RefDesPrefixUsageMap'))
        for prefix, nums in sorted(prefixes.items()):
            u = ET_sub(usage, 'RefDesPrefixUsage', RefDes=xmlio.s(prefix), Class='CIITRefDesPrefixUsage',
                       Prefix=xmlio.s(prefix), NextNumber='1')
            inner = ET_sub(u, 'RefDesPrefixUsage')
            for k in sorted(nums):
                ET_sub(inner, 'NumbersUsedVTwo', NumberUsed=str(k + 1))
            ET_sub(u, 'MultisectionUsage')

    def _center(self, cx=480, cy=360):
        """Move the whole circuit to the middle of the sheet (border is 960 x 720 units)."""
        pts = [q.xy for p in self.parts for q in p.pins.values()]
        if not pts:
            return
        dx = int(round((cx - (min(x for x, _ in pts) + max(x for x, _ in pts)) / 2) / GRID)) * GRID
        dy = int(round((cy - (min(y for _, y in pts) + max(y for _, y in pts)) / 2) / GRID)) * GRID
        self.shift = (self.shift[0] + dx, self.shift[1] + dy)
        for p in self.parts:
            sym = p.symbol[0]
            sym.set('Transformer-M20', _num(float(sym.get('Transformer-M20')) + dx))
            sym.set('Transformer-M21', _num(float(sym.get('Transformer-M21')) + dy))

    def save(self, path, center=True):
        if center:
            self._center()
        self._check_overlaps()
        if any(a['type'] == 'ac' for a in self.analyses) and not any(p.kind in SOURCES for p in self.parts):
            raise ValueError('an AC sweep needs an AC source (%s) to drive the circuit' % ', '.join(SOURCES))
        freqs = [f for f in map(source_freq, self.parts) if f]
        for a in self.analyses:
            if a['type'] == 'tran':
                analyses.set_timing(a, freqs)
        self._build_nets()
        vsources = {p.refdes.lower() for p in self.parts if p.kind in SOURCES + ('dc_power',)}
        supplies = {p.refdes.lower() for p in self.parts if p.kind == 'vcc'}
        analyses.write(self.root, self.analyses, set(self.net_names.values()) | supplies, vsources)
        self._bookkeeping(path)
        for e in self.root.iter():
            if e.get('Title', '').startswith('&ASC') and e.get('DocType') == '&ASCSCH_CAPDESIGN':
                e.set('Title', xmlio.s(self.title))
            if e.get('Class') == 'CSheetComponent':
                e.set('SheetName', xmlio.s(self.title))
        container.write(xmlio.serialize(self.root), path)
        return path

    def _check_overlaps(self):
        """Fail before writing anything if two parts (drawing, pins or labels) cover each other."""
        boxes = [(p, part_box(p)) for p in self.parts]
        bad = []
        for k, (p, a) in enumerate(boxes):
            for q, b in boxes[k + 1:]:
                if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                    bad.append('%s and %s' % (p.refdes, q.refdes))
        if bad:
            cells = lambda p: '%s at %s' % (p.refdes, ','.join(_num(v) for v in p.at))
            raise ValueError('parts overlap (drawing or labels): %s. Move them further apart; now %s'
                             % ('; '.join(bad), ', '.join(cells(p) for p in self.parts)))

    def report(self):
        """Text summary: every part with the values written into the file, its pins in "at" grid cells, the nets."""
        sx, sy = self.shift
        lines = ['parts (values as written; pins in the same grid cells as "at"):']
        for p in self.parts:
            pins = ' '.join('%s=%s,%s' % (n, _num((q.xy[0] - sx) / GRID), _num((q.xy[1] - sy) / GRID))
                            for n, q in p.pins.items())
            lines.append('  %-6s %-14s at %-7s %s | pins %s' % (p.refdes, p.kind, ','.join(_num(v) for v in p.at),
                                                               ' '.join(fields(p)) or '-', pins))
        lines.append('nets:')
        for g, name in self._named_nets():
            lines.append('  %s: %s' % (name, ' '.join(map(repr, g))))
        wired = {q for g in self._nets() for q in g}
        loose = ['%s.%s' % (p.refdes, n) for p in self.parts if p.kind != 'ground'
                 for n, q in p.pins.items() if q not in wired and not n.startswith('BAL')]
        for p in self.parts:                           # a rail or a crowded layout can still cross a label
            if any(min(ax, bx) < x1 and max(ax, bx) > x0 and min(ay, by) < y1 and max(ay, by) > y0
                   for x0, y0, x1, y1 in label_boxes(p) for (ax, ay), (bx, by) in self.drawn):
                lines.append('WARNING a wire runs through the label of %s: move it or its neighbour' % p.refdes)
        if loose:
            lines.append('WARNING not connected: ' + ' '.join(loose))
        if not any(p.kind == 'ground' for p in self.parts):
            lines.append('WARNING no ground: Multisim cannot simulate this')
        for a in self.analyses:
            if a['type'] == 'ac':
                how = 'AC sweep %sHz..%sHz, %s, %d points%s, scale %s' % (
                    fmt_si(a['start']), fmt_si(a['stop']), a['sweep'], a['points'],
                    '/decade' if a['sweep'] == 'dec' else '/octave' if a['sweep'] == 'oct' else '', a['scale'])
            elif a['type'] == 'tran':
                how = 'transient %ss..%ss, time step up to %ss' % tuple(fmt_si(a[k]) for k in ('start', 'stop', 'step'))
            else:
                how = 'DC operating point'
            lines.append('analysis: %s, plot %s, title %r' % (how, ', '.join(a['plot']), a['title']))
        if self.analyses:
            lines.append('Run (F5) in Multisim runs the analyses in this order; results open in the Grapher.')
        return '\n'.join(lines)


TEXTS = ('CIITSymTextCompName', 'CIITSymTextCompValue', 'CIITSymTextCompLocation')


def _mul(a, b):
    """Transform a, then b (row vectors, Multisim's M00..M21 layout)."""
    a00, a01, a10, a11, a20, a21 = a
    b00, b01, b10, b11, b20, b21 = b
    return (a00 * b00 + a01 * b10, a00 * b01 + a01 * b11, a10 * b00 + a11 * b10, a10 * b01 + a11 * b11,
            a20 * b00 + a21 * b10 + b20, a20 * b01 + a21 * b11 + b21)


def _set_xf(e, t):
    for k, v in zip(('M00', 'M01', 'M10', 'M11', 'M20', 'M21'), t):
        e.set('Transformer-' + k, _num(round(v, 6)))


def rotate_drawing(sym, rot):
    """Rotate a part the way Multisim does: turn the drawing (shapes, pins), keep the labels upright."""
    if not rot % 360:
        return
    r = ROT[rot % 360] + (0, 0)
    for item in sym.find('Objects'):
        child = item[0] if len(item) else None
        if child is None or child.get('Class') in TEXTS:
            continue
        _set_xf(child, _mul(_xf(child), r))


def body_box(sym):
    """Box of a part's drawing (shapes only: no pin leads, no labels), in the symbol's own coordinates."""
    pts = []
    for item in sym.find('Objects'):
        child = item[0] if len(item) else None
        if child is None or child.get('Class') in TEXTS or child.get('Class') in ('CIITPinSymbolComp', 'CIITSymbolBorderRect'):
            continue
        t = _xf(child)
        if child.get('pt0X') is not None:
            raw = [(float(child.get(k + 'X')), float(child.get(k + 'Y'))) for k in ('pt0', 'pt1')]
        elif child.get('CenterX') is not None:                 # circles; an arc counts as its whole circle
            c, r = [[float(child.get(k)) for k in ks] for ks in (('CenterX', 'CenterY'), ('Radius1', 'Radius2'))]
            raw = [(c[0] + i * r[0], c[1] + j * r[1]) for i in (-1, 1) for j in (-1, 1)]
        else:
            p = child.find('Points')
            raw = [(float(i.get('X')), float(i.get('Y'))) for i in p] if p is not None else []
        pts += [_apply(t, x, y) for x, y in raw]
    if not pts:
        return None
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def place_labels(sym, rot):
    """Labels where Multisim puts them. Not rotated: untouched (the part's own spots). Rotated: Multisim's spots for
    the new direction, measured from the drawing - vertical: just right of it, upper half; horizontal: name above,
    value below."""
    if not rot % 360:
        return
    box = body_box(sym)
    if box is None:
        return
    x0, y0, x1, y1 = box
    if (y1 - y0) >= (x1 - x0):     # vertical
        cy = (y0 + y1) / 2
        spots = {'CIITSymTextCompName': (x1 + 1.5, cy - 24), 'CIITSymTextCompValue': (x1 + 1.5, cy - 8),
                 'CIITSymTextCompLocation': (x1 + 1.5, cy)}
    elif rot % 360 == 180 and sum(1 for _ in sym.iter('CIITPinSymbolComp')) == 1:      # supply hanging down: both below
        spots = {'CIITSymTextCompName': (x0 + 5, y1 + 2), 'CIITSymTextCompValue': (x0 + 5, y1 + 16),
                 'CIITSymTextCompLocation': (x0 + 5, y1 + 30)}
    else:                          # horizontal
        spots = {'CIITSymTextCompName': (x0 + 5, y0 - 16), 'CIITSymTextCompValue': (x0 - 2, y1 + 2),
                 'CIITSymTextCompLocation': (x0 - 2, y1 + 10)}
    for item in sym.find('Objects'):
        child = item[0] if len(item) else None
        if child is not None and child.get('Class') in spots:
            _set_xf(child, (1, 0, 0, 1) + tuple(round(v) for v in spots[child.get('Class')]))


def home():
    """Folder for data built from the user's own Multisim (catalog, part library)."""
    return os.environ.get('MULTISIM_COPILOT_HOME') or os.path.join(os.path.expanduser('~'), '.multisim-copilot')


def default_library():
    for p in (os.path.join(DATA, 'donors.json'), os.path.join(home(), 'donors.json')):
        if os.path.exists(p):
            return p
    raise FileNotFoundError('no part library: run  python -m multisim_copilot setup  (needs Multisim installed)')


def default_catalog():
    """Path of the parts database: the user's own (setup) or the bundled one (unpacked on first use)."""
    own = os.path.join(home(), 'msdb.sqlite')
    if os.path.exists(own):
        return own
    packed = os.path.join(DATA, 'msdb.sqlite.gz')
    if os.path.exists(packed):
        import gzip
        import shutil
        os.makedirs(home(), exist_ok=True)
        with gzip.open(packed) as src, open(own + '.part', 'wb') as dst:
            shutil.copyfileobj(src, dst)
        os.replace(own + '.part', own)
        shutil.copy(os.path.join(DATA, 'families.json'), os.path.join(home(), 'families.json'))
        return own
    return None


def pin_connector_id(pin):
    for item in pin.part.symbol.iter('Item'):
        if item.get('Class') == 'CIITPinConnectorComp' and len(item) and item[0] is pin.connector:
            return item.get('ID')
    raise ValueError('pin connector without an ID: %r' % pin)


def ET_sub(parent, tag, **attrs):
    import xml.etree.ElementTree as ET
    return ET.SubElement(parent, tag, attrs)


def ET_item(parent, ciid):
    return ET_sub(parent, 'Item', CiID=ciid)


SOURCES = ('ac_voltage', 'ac_power', 'pulse_voltage')
# kind: database families whose parts have the same polarity and work on the kind's symbol
FAMILIES = {
    'bjt_npn': ('BJT_NPN', 'BJT_NRES', 'DARLINGTON_NPN'), 'bjt_pnp': ('BJT_PNP', 'BJT_PRES', 'DARLINGTON_PNP'),
    'nmos': ('MOS_ENH_N', 'POWER_MOS_N'), 'pmos': ('MOS_ENH_P', 'POWER_MOS_P'),
    'jfet_n': ('JFET_N',), 'jfet_p': ('JFET_P',), 'led': ('LED',), 'opamp': ('OPAMP',),
    'diode': ('DIODE', 'SWITCHING_DIODE', 'SCHOTTKY_DIODE', 'ZENER'), 'zener': ('ZENER',),
}
# kind: [(report name, parameter index, unit)] - indexes follow the part's Value tab in Multisim
FIELDS = {
    'resistor': [('R', 1, '\u03a9')], 'capacitor': [('C', 1, 'F')], 'inductor': [('L', 1, 'H')],
    'potentiometer': [('R', 5, '\u03a9')], 'dc_power': [('V', 1, 'V')], 'vcc': [('V', 0, 'V')],
    'ac_voltage': [('Vpk', 1, 'V'), ('offset', 3, 'V'), ('F', 5, 'Hz'), ('phase', 11, '\u00b0')],
    'ac_power': [('Vrms', 1, 'V'), ('offset', 3, 'V'), ('F', 5, 'Hz'), ('phase', 11, '\u00b0')],
    'pulse_voltage': [('V1', 1, 'V'), ('V2', 3, 'V'), ('delay', 5, 's'), ('width', 11, 's'), ('period', 13, 's')],
}
PREFIX = {'f': 1e-15, 'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, '': 1, 'k': 1e3, 'M': 1e6, 'G': 1e9}
UNIT_SPELLINGS = {'\u03a9': ('\u03a9', 'ohm', 'Ohm', 'ohms', 'R'), 'F': ('F',), 'H': ('H',), 'V': ('V',),
                  'Hz': ('Hz', 'hz', 'HZ'), '\u00b0': ('\u00b0', 'deg'), 's': ('s',)}
_SI = re.compile(r'([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(meg|Meg|MEG|[fpnu\u00b5mkKMG]?)\s*(\S*)$')


def fit_template(ref, kind, name, template, pins):
    """A database part's SPICE line, rewritten for the pins on the kind's symbol. Dual parts call the pins of their
    first half 1IN+, 1D ...; some op-amps say V+, V- or GND. Parts that need other pins (Tj, B2 ...) are refused."""
    missing = []

    def pin(m):
        p = m.group(1)
        for q in (p, p[1:] if p[0] == '1' else None, {'GND': 'VS-', 'V-': 'VS-', 'V+': 'VS+'}.get(p)):
            if q in pins:
                return '%t' + q
        missing.append(p)
        return m.group(0)
    out = re.sub(r'%t(\S+)', pin, template)
    if missing:
        raise ValueError('%s: %s needs pin(s) %s, which the "%s" symbol does not have; pick another part'
                         % (ref, name, ', '.join(missing), kind))
    return out


def source_freq(part):
    """Hz of a signal source, None for other parts."""
    v = dict(f.split('=', 1) for f in fields(part)) if part.kind in SOURCES else {}
    return parse_si(v['F']) if 'F' in v else 1 / parse_si(v['period']) if 'period' in v else None


def split_si(text, unit=None):
    """'1.6k' -> (1600.0, '1.6k'): one number, optional SI prefix, optional unit, nothing else. None if not."""
    m = _SI.match(str(text).strip())
    if not m or (m.group(3) and m.group(3) not in UNIT_SPELLINGS.get(unit, ())):
        return None
    num = float(m.group(1))
    if not math.isfinite(num):
        return None
    pre = {'\u00b5': 'u', 'meg': 'M', 'Meg': 'M', 'MEG': 'M', 'K': 'k'}.get(m.group(2), m.group(2))
    return num * PREFIX[pre], _num(num) + pre


def parse_si(text):
    """Number of a value already checked or read back from a file ('1.6k' -> 1600.0)."""
    r = split_si(text)
    if r is None:
        raise ValueError('bad value %r' % (text,))
    return r[0]


def fmt_si(v):
    """1.2e-08 -> '12n'."""
    for p, m in (('G', 1e9), ('M', 1e6), ('k', 1e3), ('', 1), ('m', 1e-3), ('u', 1e-6), ('n', 1e-9), ('p', 1e-12)):
        if abs(v) >= m * 0.9999999:
            return _num(round(v / m, 6)) + p
    return _num(v)


def check_value(ref, kind, field, text, unit):
    """Normalised text of a part field ('1.6k'), None if not given; ValueError naming the part and field if bad."""
    if text is None:
        return None
    r = split_si(text if isinstance(text, str) else _num(text), unit)
    if r is not None and r[0] <= 0 and (field == 'freq' or field == 'value' and unit in ('\u03a9', 'F', 'H')):
        raise ValueError('%s (%s): "%s" must be more than 0, not %r' % (ref, kind, field, text))
    if r is None:
        hint = ' (frequency goes in "freq", offset in "offset", phase in "phase")' if kind in SOURCES else ''
        raise ValueError('%s (%s): bad "%s" %r: use one number with an optional SI prefix and unit, like "1", '
                         '"4.7k", "100n", "1%s"%s' % (ref, kind, field, text, unit, hint))
    return r[1]


def fields(part):
    """['Vpk=1', 'F=1k', ...]: what the part's parameter list holds now, i.e. what Multisim will use."""
    if part.kind not in FIELDS:
        name = part.model_name or (part.bundle.get('name') if part.kind != 'ground' else None)
        return ['part=%s' % name] if name else []
    pl = next(part.comp_item.iter('CiaParamList'), None)
    params = pl.find('parameters') if pl is not None else None
    return ['%s=%s' % (n, xmlio.unstr(params[i].get('Value'))) for n, i, _ in FIELDS[part.kind]
            if params is not None and len(params) > i]


def font_px(text):
    """Height of a label in sheet units: Multisim stores -13 for 13 pixels, but 9 for 9 points."""
    v = float(text.get('Font-Height', -13))
    return -v if v < 0 else v * 96 / 72


def label_boxes(part):
    """Sheet boxes (x0, y0, x1, y1) of a part's visible labels (Arial, ~0.6 em per char)."""
    sym = part.symbol[0]
    t, out = _xf(sym), []
    for item in sym.find('Objects'):
        c = item[0] if len(item) else None
        if c is None or c.get('Class') not in TEXTS or c.get('Hidden') == '1':
            continue
        lines = [ln.strip() for ln in xmlio.unstr(c.get('Output', '')).replace('\ue001', '\n').split('\n')]
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        h = font_px(c)
        x, y = _apply(t, *_apply(_xf(c), 0, 0))
        out.append((x, y, x + 0.6 * h * max(map(len, lines)), y + h * len(lines)))
    return out


def part_box(part):
    """Sheet box (x0, y0, x1, y1) of a part: drawing, pins and visible labels."""
    pts = [q.xy for q in part.pins.values()]
    b = body_box(part.symbol[0])
    if b:
        t = _xf(part.symbol[0])
        pts += [_apply(t, b[0], b[1]), _apply(t, b[2], b[3])]
    for x0, y0, x1, y1 in label_boxes(part):
        pts += [(x0, y0), (x1, y1)]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

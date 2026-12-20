"""Build a .ms14 from a JSON circuit description.

{
  "title": "divider",
  "parts": [
    {"ref": "V1", "kind": "dc_power", "at": [6, 12], "value": 12},
    {"ref": "R1", "kind": "resistor", "at": [16, 8], "rot": 90, "value": "10k"},
    {"ref": "Q1", "kind": "bjt_npn", "at": [24, 12], "part": "BC547B"},
    {"ref": "GND", "kind": "ground", "at": [6, 22]}
  ],
  "wires": [["V1.1", "R1.1"], ["R1.2", "Q1.C"], ["Q1.E", "GND.1", "V1.2"]]
}

at = grid cell [x, y] (x right, y down); rot = 0/90/180/270; value = text with SI prefix ("4.7k", "100n") or a number
(AC sources: value = amplitude in V peak, freq = "1k");
part = a catalog part name whose SPICE model replaces the kind's default (transistors, diodes).
Every ground symbol is named "0" in Multisim, so ground refs are only labels in this file.
A wire entry with more than two pins chains them: a-b, b-c.
"""
import json

from .writer import Design


def build(spec, out, catalog=None, library=None, template=None):
    if isinstance(spec, str):
        spec = json.load(open(spec))
    d = Design(spec.get('title', 'circuit'), template=template, library=library)
    refs = {}
    for p in spec['parts']:
        kind, ref = p['kind'], p['ref']
        if ref in refs:
            raise ValueError('duplicate ref %s' % ref)
        model = None
        if p.get('part'):
            if catalog is None:
                raise ValueError('%s: "part" needs the catalog (build_catalog first)' % ref)
            model = catalog.part(p['part'])
        x, y = p.get('at', (0, 0))
        refs[ref] = d.add(kind, '0' if kind == 'ground' else ref, x, y, p.get('rot', 0), p.get('value'), model,
                          p.get('freq'))

    def pin(s):
        ref, _, name = s.partition('.')
        if ref not in refs:
            raise KeyError('wire names unknown part %r (parts: %s)' % (ref, ', '.join(refs)))
        return refs[ref][name or '1']
    for w in spec.get('wires', []):
        d.wire(*[pin(s) for s in w])
    d.save(out)
    return d


def kinds(library=None):
    """{kind: [pin names]} of the part library."""
    d = Design('kinds', library=library)
    out = {}
    for i, k in enumerate(sorted(d.lib['parts'])):
        out[k] = list(d.add(k, 'K%d' % i, 0, 0).pins)
    return out

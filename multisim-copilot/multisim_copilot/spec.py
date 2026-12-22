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
(ac_voltage/ac_power/pulse_voltage: value = amplitude, plus optional "freq", "offset", "phase", e.g.
{"value": "1", "freq": "1k"}; a value that is not one number is refused);
part = a catalog part name whose SPICE model replaces the kind's default (transistors, diodes).
Every ground symbol is named "0" in Multisim, so ground refs are only labels in this file.
A wire entry with more than two pins chains them: a-b, b-c.

Optional:
  "nets": {"out": "C1.1", "in": "V1.1"}        name the net a pin is on (letters, digits, _)
  "show_nets": false                           keep those names but don't write them on the wires (default true)
  "analyses": [{"type": "ac", "start": "1", "stop": "1M", "points": 100, "sweep": "dec", "scale": "db",
                "plot": ["V(out)/V(in)"], "title": "Bode"},
               {"type": "tran", "start": "0", "stop": "20m", "step": "10u", "plot": ["V(in)", "V(out)"]},
               {"type": "op", "plot": ["V(out)", "I(V1)"]}]
     saved in the file as Multisim's batched analysis: Run (F5) runs them in order. AC: sweep dec/oct/lin,
     scale db/log/lin/oct. tran: without stop it shows 5 periods of the source; step = longest time step, chosen
     for smooth curves if left out. plot = V(net) of named nets (or of a vcc symbol), an expression of them with + - * / ( ), or I(source).
"""
import json
import math
import re

KEYS = {'ref', 'kind', 'at', 'rot', 'value', 'freq', 'offset', 'phase', 'part'}
TOP = {'title', 'parts', 'wires', 'nets', 'show_nets', 'analyses'}

from .writer import FIELDS, Design


def build(spec, out, catalog=None, library=None, template=None):
    if isinstance(spec, str):
        spec = json.load(open(spec))
    if not isinstance(spec, dict):
        raise ValueError('the circuit must be a JSON object with "parts" and "wires"')
    unknown = set(spec) - TOP
    if unknown:
        raise ValueError('unknown top-level field(s) %s (allowed: %s)' % (', '.join(sorted(unknown)), ', '.join(sorted(TOP))))
    d = Design(spec.get('title', 'circuit'), template=template, library=library)
    refs = {}
    for p in spec['parts']:
        if not isinstance(p, dict) or not isinstance(p.get('ref'), str) or not isinstance(p.get('kind'), str):
            raise ValueError('every part needs "ref" and "kind" as text: %r' % (p,))
        kind, ref = p['kind'], p['ref']
        unknown = set(p) - KEYS
        if unknown:
            raise ValueError('%s: unknown field(s) %s (allowed: %s)' % (ref, ', '.join(sorted(unknown)), ', '.join(sorted(KEYS))))
        if not re.fullmatch(r'[A-Za-z0-9_]{1,16}' if kind in ('ground', 'vcc') else r'[A-Za-z][A-Za-z0-9_]{0,15}', ref):
            raise ValueError('bad ref %r: use a letter, then letters, digits or _ (max 16), like "R1"' % ref)
        if ref.lower() in {r.lower() for r in refs}:              # SPICE does not tell R1 from r1
            raise ValueError('duplicate ref %s' % ref)
        if kind in FIELDS and p.get('value') is None:
            raise ValueError('%s: give the %s a "value"' % (ref, kind))
        model = None
        if p.get('part'):
            if catalog is None:
                raise ValueError('%s: "part" needs the parts database (run  multisim-copilot setup)' % ref)
            model = catalog.part(p['part'])
        at = p.get('at', (0, 0))
        if not (isinstance(at, (list, tuple)) and len(at) == 2 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in at)):
            raise ValueError('%s: "at" must be two numbers [x, y], not %r' % (ref, at))
        if p.get('rot', 0) not in (0, 90, 180, 270):
            raise ValueError('%s: "rot" must be 0, 90, 180 or 270, not %r' % (ref, p['rot']))
        x, y = at
        refs[ref] = d.add(kind, '0' if kind == 'ground' else ref, x, y, p.get('rot', 0), p.get('value'), model,
                          p.get('freq'), p.get('offset'), p.get('phase'))

    def pin(s):
        ref, _, name = s.partition('.')
        if ref not in refs:
            raise KeyError('wire names unknown part %r (parts: %s)' % (ref, ', '.join(refs)))
        return refs[ref][name or '1']
    for w in spec.get('wires', []):
        if not (isinstance(w, list) and len(w) >= 2 and all(isinstance(s, str) for s in w)):
            raise ValueError('each wire is a list of 2+ pins like ["R1.2", "C1.1"], not %r' % (w,))
        d.wire(*[pin(s) for s in w])
    nets = spec.get('nets', {})
    if not isinstance(nets, dict):
        raise ValueError('"nets" maps a name to a pin, like {"out": "C1.1"}')
    for name, p in nets.items():
        if not isinstance(p, str):
            raise ValueError('net %r: give one pin like "C1.1", not %r' % (name, p))
        d.name_net(name, pin(p))
    if not isinstance(spec.get('show_nets', True), bool):
        raise ValueError('"show_nets" is true (net names written on the wires) or false (hidden)')
    d.show_nets = spec.get('show_nets', True)
    an = spec.get('analyses', [])
    if not isinstance(an, list):
        raise ValueError('"analyses" is a list, like [{"type": "ac", "plot": ["V(out)"]}]')
    for a in an:
        if not isinstance(a, dict):
            raise ValueError('each analysis is an object like {"type": "ac", "plot": ["V(out)"]}, not %r' % (a,))
        d.analysis(**a)
    d.save(out)
    return d


def kinds(library=None):
    """{kind: [pin names]} of the part library."""
    d = Design('kinds', library=library)
    out = {}
    for i, k in enumerate(sorted(d.lib['parts'])):
        out[k] = list(d.add(k, 'K%d' % i, 0, 0).pins)
    return out

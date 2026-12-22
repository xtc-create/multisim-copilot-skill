"""Analyses saved inside a .ms14, so the user only presses Run.

Multisim keeps every analysis setting in one text attribute, CIITDiagram/@SimState: `KEY:type{value}` items, one
per line, `list{...}` nested, backslash escapes. ANALYSES holds one settings block per analysis type (OP, AC,
TRAN ...) plus ANALYSIS_LIST, the batch that runs when the circuit's active analysis is "batched". That is how a
student's own Multisim saves a Bode-plot lab, so it is what we write too.

Plot variables: `$net` = voltage of a named net, an expression like `$out/$in` = TYPE 14; GROUP 768 = selected.
"""
import ast
import re
import unicodedata

from . import xmlio

SCALES = {'lin': 0, 'log': 1, 'db': 2, 'oct': 3}           # AC "Vertical scale": Linear, Logarithmic, Decibel, Octave
SWEEPS = ('dec', 'oct', 'lin')
TYPES = {'ac': 'AC Sweep', 'tran': 'Transient', 'op': 'DC Operating Point'}   # type -> default title
SELECTED = '768'
NAME_RE = re.compile(r'[a-z][a-z0-9_]{0,15}$')
# constants of Multisim's expression parser, plus ground; Multisim refuses net names it reads as keywords
RESERVED = {'gnd', 'time', 'temp', 'pi', 'gmin', 'kelvin', 'echarge', 'boltz', 'planck', 'true', 'false', 'yes', 'no'}
MATH = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div,
        ast.UAdd, ast.USub)


def parse(s, i=0):
    """SimState text -> [[key, type, value]], value = nested list for type 'list'. Inverse of dump()."""
    out = []
    while i < len(s) and s[i] != '}':
        j = s.index(':', i)
        k = s.index('{', j)
        key, typ = s[i:j], s[j + 1:k]
        if typ == 'list':
            val, i = parse(s, k + 1)
        else:
            m = k + 1
            while s[m] != '}':
                m += 2 if s[m] == '\\' else 1
            val, i = s[k + 1:m], m
        i += 1                                    # the closing }
        if i < len(s) and s[i] == '\n':
            i += 1
        elif i < len(s) and s[i] != '}':
            raise ValueError('SimState: expected a new line at %d' % i)
        out.append([key, typ, val])
    return out, i


def dump(items, top=False):
    text = ''.join('%s:%s{%s}\n' % (k, t, dump(v) if t == 'list' else v) for k, t, v in items)
    return text[:-1] if top else text                 # the outermost item has no new line after it


def get(items, key):
    for it in items:
        if it[0] == key:
            return it
    raise KeyError('SimState has no %s' % key)


def put(items, key, value):
    """Set every item called key (hrange appears twice: give a list)."""
    hits = [it for it in items if it[0] == key]
    if not hits:
        raise KeyError('SimState has no %s' % key)
    for it, v in zip(hits, value if isinstance(value, list) else [value] * len(hits)):
        it[2] = v


def num(v):
    return '%.12g' % v


def text(t):
    """Plain ASCII for SimState strings (no accents), with the format's own escapes."""
    t = unicodedata.normalize('NFKD', t).encode('ascii', 'ignore').decode()
    return re.sub(r'([\\{}])', r'\\\1', t)


def plot_vars(plot, names, sources=()):
    """['V(out)/V(in)', 'V(out)', 'I(V1)'] -> [('$out/$in', '14'), ('$out', '3'), ('vv1#branch', '4')].
    V() of named nets, + - * / ( ) and numbers; I() of a voltage source on its own."""
    out = []
    for p in plot:
        if not isinstance(p, str) or not p.strip():
            raise ValueError('plot entries are text like "V(out)" or "V(out)/V(in)", not %r' % (p,))
        cur = re.fullmatch(r'\s*I\(\s*([A-Za-z0-9_]+)\s*\)\s*', p, re.I)
        if cur:
            if cur.group(1).lower() not in sources:
                raise ValueError('plot %r: I() works on voltage sources only (here: %s)'
                                 % (p, ', '.join(sorted(sources)) or 'none'))
            out.append(('v%s#branch' % cur.group(1).lower(), '4'))      # Multisim names source V1 "vv1"
            continue
        refs = re.findall(r'V\(\s*([A-Za-z0-9_]+)\s*\)', p, re.I)
        for r in refs:
            if r.lower() not in names:
                raise ValueError('plot %r: no net called %r; name it in "nets" (named: %s)'
                                 % (p, r, ', '.join(sorted(names)) or 'none'))
        expr = re.sub(r'V\(\s*([A-Za-z0-9_]+)\s*\)', lambda m: '$' + m.group(1).lower(), p.strip(), flags=re.I)
        if not refs or not _is_math(expr):
            raise ValueError('plot %r: use V(net), numbers and + - * / ( ) only, e.g. "V(out)/V(in)"' % p)
        out.append((expr.replace(' ', ''), '3' if re.fullmatch(r'\$[a-z0-9_]+', expr) else '14'))
    return out


def _is_math(expr):
    """True for a complete formula of $nets, numbers and + - * / ( )."""
    if re.sub(r'\$[a-z0-9_]+|[\d.eE+\-*/() ]', '', expr):
        return False
    try:
        tree = ast.parse(expr.replace('$', 'net_'), mode='eval')
    except SyntaxError:
        return False
    return all(isinstance(n, MATH) and (not isinstance(n, ast.Name) or n.id.startswith('net_')) for n in ast.walk(tree))


def _node(name, typ):
    return ['NODE', 'list', [['GROUP', 'long', SELECTED], ['PLOTDEVICETYPE', 'long', '0'], ['TYPE', 'long', typ],
                             ['NAME', 'string', name], ['DESCRIPTION', 'string', ''], ['INI_VALUE', 'double', '0']]]


def _fill(block, a, variables, analysis_id):
    nodes = get(get(block, 'NODES')[2], 'Nodes')[2]
    nodes[:] = [_node(n, t) for n, t in variables] + [it for it in nodes if it[0] != 'NODE']
    an = get(block, 'ANALYSIS')[2]
    if a['type'] == 'ac':
        put(an, 'VARIATION', a['sweep'])
        put(an, 'NPOINTS_PER_VARIATION', num(a['points']))
        put(an, 'FSTART', num(a['start']))
        put(an, 'FSTOP', num(a['stop']))
        put(an, 'vscale', str(SCALES[a['scale']]))
        put(an, 'hscale', '0' if a['sweep'] == 'lin' else '1')
        put(an, 'hrange', [num(a['start']), num(a['stop'])])
    elif a['type'] == 'tran':
        put(an, 'TSTART', num(a['start']))
        put(an, 'TSTOP', num(a['stop']))
        get(an, 'TMAX')[1:] = ['double', num(a['step'])]          # was string{calculate}
    put(block, 'ANALYSIS_ID', str(analysis_id))
    put(block, 'PLOT_TITLE', text(a['title']))


def write(root, analyses, names, sources=()):
    """Put the analyses into root's SimState as a batch and make it the active analysis (Run starts it)."""
    if not analyses:
        return
    diagram = next(root.iter('CIITDiagram'))
    raw = xmlio.unstr(diagram.get('SimState'))
    items, _ = parse(raw.replace('\ue001', '\n'))
    tree = get(items, 'SIMULATION_INFO')[2]
    an = get(tree, 'ANALYSES')[2]
    batch = get(an, 'ANALYSIS_LIST')[2]
    counter = get(an, 'CURRENT_ID')
    for a in analyses:
        variables = plot_vars(a['plot'], names, sources)
        template = get(an, a['type'].upper())[2]
        _fill(template, a, variables, 0)              # the analysis' own dialog shows the same settings
        entry = parse(dump(template))[0]              # deep copy
        _fill(entry, a, variables, int(counter[2]))
        counter[2] = str(int(counter[2]) + 1)
        batch.append([a['type'].upper(), 'list', entry])
    out = dump(items, top=True)
    assert all(32 <= ord(c) < 127 or c == '\n' for c in out)
    diagram.set('SimState', '&ASC' + out.replace('\n', '\ue001'))
    ext = next(e for e in root.iter() if e.get('Class') == 'CMultisimExtension')
    ext.set('ActiveAnalysis', xmlio.s('batched'))


def set_timing(a, freqs):
    """Fill in a transient's missing stop and time step from the circuit's source frequencies: 5 periods of the
    slowest source, and steps small enough that the fastest one is drawn as a smooth curve."""
    if a['stop'] is None:
        a['stop'] = a['start'] + (5 / min(freqs) if freqs else 1e-3)
    if a['step'] is None:
        step = min([a['stop'] / 1000] + [1 / f / 50 for f in freqs])
        a['step'] = max(step, a['stop'] / 100000)     # shortcut: at most 100k steps, a long run of a fast source is coarse
    if not a['stop'] / 1e6 <= a['step'] <= a['stop'] / 10:
        raise ValueError('Transient: "step" (%g s) must be between stop/1000000 and stop/10 (stop = %g s)' % (a['step'], a['stop']))


def check(a):
    """Validated copy of an analysis request (raises ValueError naming the bad field)."""
    from .writer import check_value, split_si
    t = a.get('type')
    if t not in TYPES:
        raise ValueError('analysis "type" must be one of %s, not %r' % (', '.join(TYPES), t))
    what = TYPES[t]
    allowed = {'type', 'plot', 'title'} | {'ac': {'start', 'stop', 'points', 'sweep', 'scale'},
                                            'tran': {'start', 'stop', 'step'}, 'op': set()}[t]
    bad = set(a) - allowed
    if bad:
        raise ValueError('%s: unknown field(s) %s (allowed: %s)' % (what, ', '.join(sorted(bad)), ', '.join(sorted(allowed))))
    plot = a.get('plot')
    if not isinstance(plot, list) or not plot:
        raise ValueError('%s: "plot" needs at least one entry, like ["V(out)"]' % what)
    title = a.get('title', what)
    if not isinstance(title, str):
        raise ValueError('%s: "title" must be text' % what)
    out = dict(type=t, plot=plot, title=title)
    if t == 'op':
        return out
    unit, defaults = ('Hz', {'start': '1', 'stop': '1M'}) if t == 'ac' else ('s', {'start': '0', 'stop': None, 'step': None})
    for k, d in defaults.items():                     # None = worked out from the sources by set_timing()
        v = check_value(what, t, k, a.get(k, d), unit)
        out[k] = None if v is None else split_si(v, unit)[0]
    if out['start'] < 0 or t == 'ac' and out['start'] == 0:
        raise ValueError('%s: "start" must be %s' % (what, 'more than 0 Hz' if t == 'ac' else '0 s or later'))
    if out['stop'] is not None and out['stop'] <= out['start']:
        raise ValueError('%s: "stop" (%g %s) must be above "start" (%g %s)' % (what, out['stop'], unit, out['start'], unit))
    if t == 'tran':
        return out
    pts = a.get('points', 100)
    if isinstance(pts, bool) or not isinstance(pts, int) or not 1 <= pts <= 10000:
        raise ValueError('AC Sweep: "points" must be a whole number 1..10000, not %r' % (pts,))
    sweep, scale = a.get('sweep', 'dec'), a.get('scale', 'db')
    if sweep not in SWEEPS:
        raise ValueError('AC Sweep: "sweep" must be one of %s, not %r' % (', '.join(SWEEPS), sweep))
    if scale not in SCALES:
        raise ValueError('AC Sweep: "scale" must be one of %s, not %r' % (', '.join(SCALES), scale))
    out.update(points=pts, sweep=sweep, scale=scale)
    return out

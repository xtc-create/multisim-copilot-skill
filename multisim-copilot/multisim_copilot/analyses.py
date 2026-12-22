"""Analyses saved inside a .ms14, so the user only presses Run.

Multisim keeps every analysis setting in one text attribute, CIITDiagram/@SimState: `KEY:type{value}` items, one
per line, `list{...}` nested, backslash escapes. ANALYSES holds one settings block per analysis type (OP, AC,
TRAN ...) plus ANALYSIS_LIST, the batch that runs when the circuit's active analysis is "batched". That is how a
student's own Multisim saves a Bode-plot lab, so it is what we write too.

Plot variables: `$net` = voltage of a named net, an expression like `$out/$in` = TYPE 14; GROUP 768 = selected.
"""
import re
import unicodedata

from . import xmlio

SCALES = {'lin': 0, 'log': 1, 'db': 2, 'oct': 3}           # AC "Vertical scale": Linear, Logarithmic, Decibel, Octave
SWEEPS = ('dec', 'oct', 'lin')
SELECTED = '768'
NAME_RE = re.compile(r'[a-z][a-z0-9_]{0,15}$')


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
    return '%g' % v                                   # Multisim writes doubles C-style: 1, 100, 1e+06


def text(t):
    """Plain ASCII for SimState strings (no accents), with the format's own escapes."""
    t = unicodedata.normalize('NFKD', t).encode('ascii', 'ignore').decode()
    return re.sub(r'([\\{}])', r'\\\1', t)


def plot_vars(plot, names):
    """['V(out)/V(in)', 'V(out)'] -> [('$out/$in', '14'), ('$out', '3')]. Only named nets; + - * / ( ) and numbers."""
    out = []
    for p in plot:
        if not isinstance(p, str) or not p.strip():
            raise ValueError('plot entries are text like "V(out)" or "V(out)/V(in)", not %r' % (p,))
        refs = re.findall(r'V\(\s*([A-Za-z0-9_]+)\s*\)', p, re.I)
        for r in refs:
            if r.lower() not in names:
                raise ValueError('plot %r: no net called %r; name it in "nets" (named: %s)'
                                 % (p, r, ', '.join(sorted(names)) or 'none'))
        expr = re.sub(r'V\(\s*([A-Za-z0-9_]+)\s*\)', lambda m: '$' + m.group(1).lower(), p.strip(), flags=re.I)
        if not refs or re.sub(r'\$[a-z0-9_]+|[\d.eE+\-*/() ]', '', expr):
            raise ValueError('plot %r: use V(net) and + - * / ( ) only, e.g. "V(out)/V(in)"' % p)
        out.append((expr.replace(' ', ''), '3' if re.fullmatch(r'\$[a-z0-9_]+', expr) else '14'))
    return out


def _node(name, typ):
    return ['NODE', 'list', [['GROUP', 'long', SELECTED], ['PLOTDEVICETYPE', 'long', '0'], ['TYPE', 'long', typ],
                             ['NAME', 'string', name], ['DESCRIPTION', 'string', ''], ['INI_VALUE', 'double', '0']]]


def _set_ac(block, a, variables, analysis_id):
    nodes = get(get(block, 'NODES')[2], 'Nodes')[2]
    nodes[:] = [_node(n, t) for n, t in variables] + [it for it in nodes if it[0] != 'NODE']
    an = get(block, 'ANALYSIS')[2]
    put(an, 'VARIATION', a['sweep'])
    put(an, 'NPOINTS_PER_VARIATION', num(a['points']))
    put(an, 'FSTART', num(a['start']))
    put(an, 'FSTOP', num(a['stop']))
    put(an, 'vscale', str(SCALES[a['scale']]))
    put(an, 'hrange', [num(a['start']), num(a['stop'])])
    put(block, 'ANALYSIS_ID', str(analysis_id))
    put(block, 'PLOT_TITLE', text(a['title']))


def write(root, analyses, names):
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
        variables = plot_vars(a['plot'], names)
        template = get(an, a['type'].upper())[2]
        _set_ac(template, a, variables, 0)            # the AC Sweep dialog shows the same settings
        entry = parse(dump(template))[0]              # deep copy
        _set_ac(entry, a, variables, int(counter[2]))
        counter[2] = str(int(counter[2]) + 1)
        batch.append([a['type'].upper(), 'list', entry])
    out = dump(items, top=True)
    assert all(32 <= ord(c) < 127 or c == '\n' for c in out)
    diagram.set('SimState', '&ASC' + out.replace('\n', '\ue001'))
    ext = next(e for e in root.iter() if e.get('Class') == 'CMultisimExtension')
    ext.set('ActiveAnalysis', xmlio.s('batched'))


def check_ac(a):
    """Validated copy of an AC sweep request (raises ValueError naming the bad field)."""
    from .writer import check_value, split_si
    allowed = {'type', 'start', 'stop', 'points', 'sweep', 'scale', 'plot', 'title'}
    bad = set(a) - allowed
    if bad:
        raise ValueError('AC sweep: unknown field(s) %s (allowed: %s)' % (', '.join(sorted(bad)), ', '.join(sorted(allowed))))
    f = {}
    for k, d in (('start', '1'), ('stop', '1M')):
        f[k] = split_si(check_value('AC sweep', 'ac', k, a.get(k, d), 'Hz'), 'Hz')[0]
        if f[k] <= 0:
            raise ValueError('AC sweep: "%s" must be more than 0 Hz' % k)
    if f['stop'] <= f['start']:
        raise ValueError('AC sweep: "stop" (%g Hz) must be above "start" (%g Hz)' % (f['stop'], f['start']))
    pts = a.get('points', 100)
    if isinstance(pts, bool) or not isinstance(pts, int) or not 1 <= pts <= 10000:
        raise ValueError('AC sweep: "points" must be a whole number 1..10000, not %r' % (pts,))
    sweep, scale = a.get('sweep', 'dec'), a.get('scale', 'db')
    if sweep not in SWEEPS:
        raise ValueError('AC sweep: "sweep" must be one of %s, not %r' % (', '.join(SWEEPS), sweep))
    if scale not in SCALES:
        raise ValueError('AC sweep: "scale" must be one of %s, not %r' % (', '.join(SCALES), scale))
    plot = a.get('plot')
    if not isinstance(plot, list) or not plot:
        raise ValueError('AC sweep: "plot" needs at least one entry, like ["V(out)"] or ["V(out)/V(in)"]')
    title = a.get('title', 'AC Sweep')
    if not isinstance(title, str):
        raise ValueError('AC sweep: "title" must be text')
    return dict(type='ac', start=f['start'], stop=f['stop'], points=pts, sweep=sweep, scale=scale, plot=plot,
                title=title)

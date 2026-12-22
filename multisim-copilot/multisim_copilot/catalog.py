"""Parts from a Multisim master database export (SQLite made by `build_catalog`).

part('BC547B') -> {'name', 'family', 'group', 'refdes', 'manufacturer', 'description', 'sections': [
    {'template', 'model_id', 'model', 'symbol', 'pinout'}]}
symbol(symbol_id) -> {'box': (x0, y0, x1, y1), 'shapes': [...], 'pins': [{'name', 'body': (x, y), 'wire': (x, y)}]}
Coordinates are Multisim symbol units (the database stores them; 9 units = 1 grid step... see NOTES).
"""
import json
import os
import sqlite3
import xml.etree.ElementTree as ET
from functools import lru_cache

from . import dcl

ANSI, DIN = 'ANSI', 'DIN'   # American and European (IEC) symbol sets


class Catalog:
    def __init__(self, db, families=None):
        self.db = sqlite3.connect(db, check_same_thread=False)   # read-only use; MCP may call from worker threads
        self.families, self.groups = {}, {}
        fam = families or os.path.join(os.path.dirname(db), 'families.json')
        if os.path.exists(fam):
            j = json.load(open(fam))
            self.groups = {int(k): v for k, v in j['groups'].items()}
            self.families = {f['id']: f for f in j['families']}

    def q(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def find(self, text, limit=20):
        """Part names containing text (case-insensitive)."""
        return [r[0] for r in self.q("select Component_Name from SYS_COMPONENT where Component_Name like ? "
                                     "order by length(Component_Name) limit ?", '%' + text + '%', limit)]

    def part(self, name, symbols=DIN):
        rows = self.q("select Component_ID, Family_ID, Component_Name, Pin_Number, Sec_Number, Manufacturer, "
                      "Description from SYS_COMPONENT where Component_Name = ? collate nocase", name)
        if not rows:
            raise KeyError('part %r not in the catalog; try find(%r)' % (name, name[:4]))
        cid, fid, cname, npins, nsec, manu, desc = rows[0]
        fam = self.families.get(fid, {})
        sym = {(r[0]): r for r in self.q("select Sec_Order, Symbol_ID_ANSI, Symbol_ID_DIN, Pinout_ANSI, Pinout_DIN, "
                                          "Sec_Name from SYS_MAPPING_COMP_SYMBOL where Component_ID = ?", cid)}
        mod = {r[0]: r for r in self.q("select Sec_Order, Model_ID, Template, Instance_Parameters "
                                        "from SYS_MAPPING_COMP_MODEL where Component_ID = ?", cid)}
        sections = []
        for order in sorted(set(sym) | set(mod)):
            s, m = sym.get(order), mod.get(order)
            sid = s and (s[2] if symbols == DIN and s[2] else s[1])
            pinout = s and (s[4] if symbols == DIN and s[4] else s[3])
            model_id = m and m[1]
            text = self.q("select DATA from SYS_MODEL where MODEL_ID = ?", model_id) if model_id else []
            sections.append(dict(order=order, name=s and s[5] or '', symbol=sid,
                                 pinout=[p for p in (pinout or '').replace('\r', '').split('\n') if p],
                                 template=m and m[2], params=m and m[3], model_id=model_id,
                                 model=text[0][0] if text else None))
        return dict(id=cid, name=cname, family=fam.get('name'), group=self.groups.get(fam.get('group')),
                    refdes=(fam.get('refdes') or 'U%d').replace('%d', ''), pins=npins, manufacturer=manu,
                    description=desc, sections=sections)

    @lru_cache(maxsize=None)
    def symbol(self, symbol_id):
        r = self.q("select Image from SYS_SYMBOL_PICTURE where Symbol_ID = ?", symbol_id)
        if not r:
            raise KeyError('symbol %s missing' % symbol_id)
        return parse_symbol(decode_blob(r[0][0]))


def decode_blob(blob):
    """Database picture blob: 5-byte prefix, then a DCL stream of XML."""
    return dcl.explode(bytes(blob), 5)[0].decode('latin-1')


def _pts(e):
    return [(int(p.get('X')), int(p.get('Y'))) for p in e.find('PtA')]


def parse_symbol(xml):
    root = ET.fromstring(xml.replace('\r', '\n'))
    out = dict(box=None, shapes=[], pins=[])
    for layer in root.find('LrsArr'):
        name = layer.get('LN')
        for obj in layer.find('DS'):
            t = obj.get('Type')
            if t == 'BoundaryBox':
                (x0, y0), (x1, y1) = _pts(obj)
                out['box'] = (x0, y0, x1, y1)
            elif t == 'Pin':
                body, wire = obj.find('CTSP'), obj.find('WCP')
                lines = [_pts(l) for l in obj.find('PD').find('OL') if l.get('Type') == 'Line']
                out['pins'].append(dict(name=obj.find('PNaT').get('Txt'), visible_name=obj.find('PNaT').get('Vis'),
                                        body=(int(body.get('X')), int(body.get('Y'))),
                                        wire=(int(wire.get('X')), int(wire.get('Y'))), lines=lines))
            elif name != 'Pins':
                shape = dict(type=t, points=_pts(obj) if obj.find('PtA') is not None else [],
                             filled=obj.get('BS') == '0', **{k: obj.get(k) for k in ('Txt', 'H', 'SA', 'EA') if obj.get(k)})
                out['shapes'].append(shape)
    return out

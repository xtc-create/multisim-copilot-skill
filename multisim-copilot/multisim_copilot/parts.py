"""Part bundles: everything one placed part puts into a .ms14, cut out of a file Multisim saved.

A bundle = the circuit side (CiComponent + its CiPorts), the drawing (CIITSymbolComp with its pins) and the
refdes bookkeeping. Bundles are stored as XML text in a JSON library; `writer` copies them with fresh IDs.
"""
import json
import re

from . import container, xmlio

PRIVATE = re.compile(r'[A-Za-z]:\\\\?[^"!]*?\.ms14')   # Windows paths of the donor file (user names, folders)


def _items_by_ciid(elements):
    return {i.get('CiID'): i for i in elements}


def cut(path, refdes, kind=None):
    """Bundle for the part named `refdes` (first match) in a Multisim file."""
    root = xmlio.parse(container.read(path))
    diagram = next(root.iter('CIITDiagram'))
    elements = diagram.find('Elements')
    by = _items_by_ciid(elements)
    comp_item = next(i for i in elements if i.get('Class') == 'CiComponent'
                     and xmlio.unstr(i[0].get('LocalName')) == refdes)
    comp = comp_item[0]
    ports = [by[p.get('CiID')] for p in comp.find('Ports')]
    objects = next(diagram.iter('CODComposite')).find('Objects')
    symbol = next(i for i in objects if i.get('Class') == 'CIITSymbolComp' and i[0].get('CiComponent') == comp_item.get('CiID'))
    guid = comp.get('InstanceID')
    info = next((m for m in root.iter('CIRToInfoMapItem') if xmlio.unstr(m.get('CIRKey')) == refdes), None)
    pins = [p for p in root.iter('CSCH_CAPVirtualComponentPin') if p.get('GUID') == guid]
    texts = {c.get('Class'): xmlio.unstr(c.get('Output') or '') for c in symbol.iter() if c.get('Class', '').startswith('CIITSymText')}
    coll = [[xmlio.unstr(v.get('Value', '')) for v in c.find('strings')] for c in comp.iter('CiaCollString')]
    xml = lambda e: xmlio.serialize(e, '')
    b = dict(kind=kind or refdes, refdes=refdes, prefix=re.sub(r'\d+$', '', refdes),
             family=coll[0][0] if coll and coll[0] else '', name=coll[0][1] if coll and len(coll[0]) > 1 else '',
             value=texts.get('CIITSymTextCompValue', ''),
             component=xml(comp_item), ports=[xml(p) for p in ports], symbol=xml(symbol),
             info=xml(info) if info is not None else None, vpins=[xml(p) for p in pins])
    clean = lambda t: re.sub(r'(!0\{\{FILE\}\}!01!0)[^!"]*(!0)', r'\1{{TITLE}}\2', PRIVATE.sub('{{FILE}}', t))
    return {k: (clean(v) if isinstance(v, str) else [clean(t) for t in v] if isinstance(v, list) else v)
            for k, v in b.items()}


def cut_net_pieces(path):
    """One CiNode, CIITLinkComp, CODPinComp (wire end) and CODNodeTextComp to copy for new nets and wires."""
    root = xmlio.parse(container.read(path))
    diagram = next(root.iter('CIITDiagram'))
    comp = next(diagram.iter('CODComposite'))
    objs, refs = comp.find('Objects'), comp.find('ReferencedComponents')
    first = lambda items, cls: next(i for i in items if i.get('Class') == cls and len(i))
    node = next(i for i in diagram.find('Elements') if i.get('Class') == 'CiNode')
    xml = lambda e: xmlio.serialize(e, '')
    return dict(node=xml(node), link=xml(first(objs, 'CIITLinkComp')), end=xml(first(refs, 'CODPinComp')),
                nodetext=xml(first(objs, 'CODNodeTextComp')))


def save_library(lib, path):
    json.dump(lib, open(path, 'w'), indent=0)


def load_library(path):
    return json.load(open(path))

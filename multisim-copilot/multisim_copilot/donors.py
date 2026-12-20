"""Find part bundles in a folder of Multisim-saved files (the NI samples that ship with every Multisim).

Each kind is matched by the family (and optionally the part name) Multisim stores in the component.
"""
import glob
import os

from . import container, parts, xmlio

KINDS = {   # kind: (family, name or None = any)
    'resistor': ('RESISTOR', 'RESISTOR_VIRTUAL'), 'capacitor': ('CAPACITOR', 'CAPACITOR_VIRTUAL'),
    'inductor': ('INDUCTOR', 'INDUCTOR_VIRTUAL'), 'potentiometer': ('POTENTIOMETER', None),
    'dc_power': ('POWER_SOURCES', 'DC_POWER'), 'ground': ('POWER_SOURCES', 'GROUND'),
    'vcc': ('POWER_SOURCES', 'VCC'), 'ac_voltage': ('SIGNAL_VOLTAGE_SOURCES', 'AC_VOLTAGE'),
    'ac_power': ('POWER_SOURCES', 'AC_POWER'), 'pulse_voltage': ('SIGNAL_VOLTAGE_SOURCES', 'PULSE_VOLTAGE'),
    'bjt_npn': ('BJT_NPN', None), 'bjt_pnp': ('BJT_PNP', None), 'jfet_n': ('JFET_N', None), 'jfet_p': ('JFET_P', None),
    'nmos': ('MOS_ENH_N', None), 'pmos': ('MOS_ENH_P', None), 'diode': ('DIODE', None),
    'switching_diode': ('SWITCHING_DIODE', None), 'zener': ('ZENER', None), 'led': ('LED', None),
    'opamp': ('OPAMP', None), 'opamp_virtual': ('ANALOG_VIRTUAL', None), 'switch_spst': ('SWITCH', None),
    'lamp': ('LAMP', None), 'transformer': ('TRANSFORMER', None),
}


def components(path):
    root = xmlio.parse(container.read(path))
    for c in root.iter('CiComponent'):
        coll = next(c.iter('CiaCollString'), None)
        s = [xmlio.unstr(i.get('Value', '')) for i in coll.find('strings')] if coll is not None else []
        if c.get('LocalName') and len(s) > 1:
            yield xmlio.unstr(c.get('LocalName')), s[0], s[1]


def scan(folder, kinds=KINDS, have=()):
    """{kind: bundle} for every kind found in folder's .ms14 files (smallest file first)."""
    found = {}
    files = sorted(glob.glob(os.path.join(folder, '**', '*.ms14'), recursive=True), key=os.path.getsize)
    for f in files:
        try:
            comps = list(components(f))
        except Exception:
            continue
        for refdes, fam, name in comps:
            for kind, (kf, kn) in kinds.items():
                if kind in found or kind in have or fam != kf or (kn and name != kn):
                    continue
                try:
                    found[kind] = parts.cut(f, refdes, kind)
                    found[kind]['source'] = os.path.basename(f)
                except (StopIteration, KeyError, AttributeError):
                    pass
    return found

"""python -m multisim_copilot <command>

  build circuit.json out.ms14                     write a .ms14 (+ a report; preview PNG goes to temp)
  kinds                                           part kinds and their pins
  find TEXT                                       search part names in the Multisim database
  info NAME                                       one part: family, pins, model
  preview file.ms14                               PNG preview of any .ms14
"""
import json
import sys


def main(argv=None):
    try:
        _main(argv)
    except (ValueError, KeyError, OSError) as e:           # user mistakes: say what is wrong, no traceback
        sys.exit('error: %s' % (e.args[0] if isinstance(e, KeyError) and e.args else e))


def _main(argv):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a or a[0] in ('-h', '--help', 'help'):
        print(__doc__)
        return
    cmd, rest = a[0], a[1:]
    need = {'build': 2, 'find': 1, 'info': 1, 'preview': 1}.get(cmd, 0)
    if len(rest) < need:
        sys.exit('%s needs %d argument(s)\n%s' % (cmd, need, __doc__))
    if cmd == 'build':
        from . import render, spec
        from .catalog import Catalog
        from .writer import default_catalog
        db = default_catalog()
        d = spec.build(rest[0], rest[1], catalog=Catalog(db) if db else None)
        png = render.render(rest[1])
        print(d.report())
        print('wrote', rest[1])
        print('preview (temp):', png)
    elif cmd == 'kinds':
        from . import spec
        for k, pins in spec.kinds().items():
            print('%-16s %s' % (k, ' '.join(pins)))
    elif cmd in ('find', 'info'):
        from .catalog import Catalog
        from .writer import default_catalog
        db = default_catalog()
        if not db:
            raise ValueError('the parts database is missing from the skill folder')
        c = Catalog(db)
        print('\n'.join(c.find(rest[0])) if cmd == 'find' else json.dumps(c.part(rest[0]), indent=1, default=str))
    elif cmd == 'preview':
        from . import render
        print(render.render(rest[0]))
    else:
        sys.exit('unknown command %r\n%s' % (cmd, __doc__))


if __name__ == '__main__':
    main()

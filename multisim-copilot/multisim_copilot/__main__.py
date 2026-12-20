"""python -m multisim_copilot <command>

  build circuit.json out.ms14                     write a .ms14 (+ out.png preview and a report)
  kinds                                           part kinds and their pins
  find TEXT                                       search part names in the Multisim database
  info NAME                                       one part: family, pins, model
  preview file.ms14                               PNG preview of any .ms14
"""
import json
import sys


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a or a[0] in ('-h', '--help', 'help'):
        print(__doc__)
        return
    cmd, rest = a[0], a[1:]
    if cmd == 'setup':
        from . import setup_local
        opt = dict(zip(rest[::2], rest[1::2]))
        setup_local.main(opt.get('--db'), opt.get('--samples'))
    elif cmd == 'build':
        from . import render, spec
        from .catalog import Catalog
        from .writer import default_catalog
        db = default_catalog()
        d = spec.build(rest[0], rest[1], catalog=Catalog(db) if db else None)
        render.render(rest[1], rest[1][:-5] + '.png')
        print(d.report())
        print('wrote', rest[1], 'and', rest[1][:-5] + '.png')
    elif cmd == 'kinds':
        from . import spec
        for k, pins in spec.kinds().items():
            print('%-16s %s' % (k, ' '.join(pins)))
    elif cmd in ('find', 'info'):
        from .catalog import Catalog
        from .writer import default_catalog
        c = Catalog(default_catalog())
        print('\n'.join(c.find(rest[0])) if cmd == 'find' else json.dumps(c.part(rest[0]), indent=1, default=str))
    elif cmd == 'preview':
        from . import render
        print(render.render(rest[0], rest[0][:-5] + '.png'))
    elif cmd == 'mcp':
        from .mcp_server import main as m
        m()
    else:
        sys.exit('unknown command %r\n%s' % (cmd, __doc__))


if __name__ == '__main__':
    main()

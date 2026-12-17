import sys

from .rbxgen.rbxgen import cli

if len(sys.argv) > 1:
    sys.exit(cli.main())
else:
    from .gui import main as gui_main
    gui_main()
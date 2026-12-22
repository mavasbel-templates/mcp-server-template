"""mcp-main: composition root entry point. Wires the server and starts stdio."""

from __future__ import annotations

import sys

from mcp_server_template.main.run import main

if __name__ == "__main__":
    sys.exit(main())

"""
Autowser relay entry point.

The relay implementation lives in importable modules under relay_parts/.
"""

from relay_parts.main import main, parse_cli_args
from relay_parts import runtime


if __name__ == "__main__":
    runtime._cli_args = parse_cli_args()
    runtime.asyncio.run(main())

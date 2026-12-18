from pathlib import Path
import sys


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sargon_erp'))
    from sargon_erp.mcp_readonly.registry import main

    main()

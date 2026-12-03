"""Verify reference resolution and follow-up through the workbench against local PostgreSQL."""
import argparse
import os
from smart_cs.settings import PROJECT_ROOT
from verify_auth import main

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', action='store_true', help='Also exercise the built workbench at desktop and phone sizes')
    if parser.parse_args().browser:
        os.environ['BATCH_THREE_LIVE_BROWSER'] = '1'
    raise SystemExit(main('test_batch_three_workbench', PROJECT_ROOT / '.local' / 'batch-three'))

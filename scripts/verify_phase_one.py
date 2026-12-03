"""Run the authenticated workbench scenario using a disposable PostgreSQL role/schema."""
import argparse
import os
from smart_cs.settings import PROJECT_ROOT
from verify_auth import main

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', action='store_true', help='Exercise the built React app in desktop and mobile viewports')
    if parser.parse_args().browser:
        os.environ['PHASE_ONE_LIVE_BROWSER'] = '1'
    raise SystemExit(main('test_phase_one_workbench', PROJECT_ROOT / '.local' / 'phase-one'))

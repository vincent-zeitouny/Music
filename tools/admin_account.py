"""Grant or revoke admin access locally on the backend host."""
import argparse
import os
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import create_app

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('username', help='Existing exact username')
    parser.add_argument('--revoke', action='store_true')
    args = parser.parse_args()
    create_app()  # Apply additive migrations before assigning the role.
    data = Path(os.environ.get('STILL_DATA_DIR', Path.home()/'.still-music'))
    with sqlite3.connect(data/'still.db') as conn:
        row = conn.execute('SELECT id FROM users WHERE username=?',(args.username.lower(),)).fetchone()
        if not row: parser.exit(1, 'Account not found. Create the account and choose its username first.\n')
        conn.execute('UPDATE users SET is_admin=? WHERE id=?',(0 if args.revoke else 1,row[0]))
    print('Administrator access '+('revoked for ' if args.revoke else 'granted to ')+args.username)

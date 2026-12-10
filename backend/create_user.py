"""Operator command: create a username + password account directly in the database.

Use it for the first platform admin (list the username under accounts.admins in the API configuration; sign-up and
Google/GitHub sign-in can never claim a username listed there) or when sign-up is closed.

    RELEASE_CONFIG_FILE=<runtime.json> python -m backend.create_user --username admin --email admin@example.com

The password is read from the RELEASE_NEW_PASSWORD environment variable or prompted for; it is never a command argument.
"""
import argparse
import getpass
import os
import sys

from backend.accounts import AccountService
from backend.config import LOGIN, load_settings
from backend.contracts import EMAIL
from backend.db import Database
from backend.passwords import password_problem
from backend.service import Conflict, StateService


def main():
    parser = argparse.ArgumentParser(description='Create a Release Lab account with a password')
    parser.add_argument('--username', required=True)
    parser.add_argument('--email', required=True)
    parser.add_argument('--name')
    args = parser.parse_args()
    if not LOGIN.match(args.username) or len(args.username) < 3:
        parser.error('username: 3-39 letters, digits or hyphens; not starting or ending with a hyphen')
    if not EMAIL.match(args.email):
        parser.error('email is not valid')
    password = os.environ.get('RELEASE_NEW_PASSWORD') or getpass.getpass('Password for the new account: ')
    problem = password_problem(password, args.username, args.email)
    if problem:
        parser.error('password: ' + problem)
    settings = load_settings()
    db = Database(settings.database_url)
    try:
        user = AccountService(StateService(db, settings)).create_password_user(
            args.username, args.email, password, args.name, actor='operator:create_user')
    except Conflict as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        db.close()
    admin = args.username.lower() in settings.admin_logins
    print(f"Created {user['login']}" + (' (platform admin)' if admin else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())

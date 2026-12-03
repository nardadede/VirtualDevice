"""Local account administration; uses VD_DATABASE and never prints passwords."""

import argparse
import getpass
import os

from .config import Settings
from .store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--role", choices=["operator", "viewer"], required=True)
    create.add_argument("--password-env")
    commands.add_parser("list")
    disable = commands.add_parser("disable")
    disable.add_argument("--email", required=True)
    args = parser.parse_args()
    store = Store(Settings.from_env().database_path)
    try:
        if args.command == "create":
            if not 1 <= len(args.email) <= 254 or "@" not in args.email or not 1 <= len(args.name) <= 128:
                parser.error("Supply a valid email and bounded name")
            if store.user(args.email):
                parser.error("Account already exists; create never overwrites an account")
            password = (
                os.environ.get(args.password_env, "") if args.password_env else getpass.getpass("Password: ")
            )
            if not 8 <= len(password) <= 1024:
                parser.error("Password must be 8 to 1024 characters")
            store.ensure_user(args.email, args.name, args.role, password)
            store.audit("account_created", None, "local administrator", args.email)
            print(f"Created {args.role} account: {args.email.lower()}")
        elif args.command == "disable":
            store.disable_user(args.email)
            store.audit("account_disabled", None, "local administrator", args.email)
            print(f"Disabled account and revoked sessions: {args.email.lower()}")
        else:
            for user in store.users():
                print(
                    f"{user['email']}\t{user['role']}\t{'disabled' if user['disabled'] else 'active'}\t{user['name']}"
                )
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        store.close()


if __name__ == "__main__":
    main()

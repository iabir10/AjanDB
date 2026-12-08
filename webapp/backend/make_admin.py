"""
Makes an admin account from the server's terminal: the first one, or a way
back in when no admin can sign in (a forgotten password, an account turned
off). Only someone who can run commands on the server can use it, which is
the point. On a server with a site password, the website itself never makes
the first admin (see /setup in main.py), so nobody who merely knows the site
password can claim it.

On the Lightsail server (Docker):

    cd ~/AjanDB && docker compose exec -w /app/webapp ajandb python -m backend.make_admin "Your Name" you@example.com

It prints a one-time password: sign in with it on the site, then choose your
own. If the email already has an account, it gets a new one-time password and
is made an admin editor again, turned back on if it was off. Its name stays.
"""
import argparse
import sys

from . import accounts, db


def make_admin(conn, name: str, email: str) -> tuple[dict, str, bool]:
    """(the account, its one-time password, whether it was just made)."""
    existing = accounts.find_by_email(conn, email)
    if existing:
        with db.write_lock(conn):
            conn.execute("UPDATE users SET role = 'editor', is_admin = 1, disabled = 0 WHERE id = ?",
                         (existing["id"],))
        temporary = accounts.reset_password(conn, existing["id"])
        return accounts.public(accounts.get_user(conn, existing["id"])), temporary, False
    user, temporary = accounts.create_user(conn, name, email, "editor", is_admin=True)
    return user, temporary, True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.make_admin",
        description="Make an admin account (or get one back) and print its one-time password.")
    parser.add_argument("name", help='their name, e.g. "Apinya Jip" (in quotes if it has spaces)')
    parser.add_argument("email", help="the email they sign in with")
    args = parser.parse_args(argv)
    conn = db.get_connection()
    try:
        user, temporary, made = make_admin(conn, args.name, args.email)
    except accounts.AccountError as e:
        print(f"Couldn't: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"{'Made' if made else 'Reset'} an admin account for {user['name']} <{user['email']}>.")
    print(f"One-time password: {temporary}")
    print("Sign in with it on the site - you'll choose your own password straight after.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

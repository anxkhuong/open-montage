"""Create or reset a platform administrator, with a second factor. Run on the server:

    python manage_admin.py admin@example.com

The address must be listed in STUDIO_PLATFORM_ADMINS. You type the password; nothing is logged.
"""

from __future__ import annotations

import base64
import getpass
import secrets
import sys
from urllib.parse import quote

import account_security
import admin_console
import tenancy


def main(argv: list[str], ask=getpass.getpass, say=print) -> int:
    email = (argv[0] if argv else "").strip().lower()
    if email not in admin_console.admin_emails():
        say("Usage: python manage_admin.py <email>   (the email must be in STUDIO_PLATFORM_ADMINS)")
        return 2
    store = tenancy.get_store()
    if type(store).__name__ == "MemoryStore" and ask is getpass.getpass:
        say("No database: set DATABASE_URL (load the server's environment file first).")
        return 2
    password = ask("New password: ")
    problem = tenancy.password_problem(password, email)
    if problem or password != ask("Repeat password: "):
        say(problem or "The two passwords differ.")
        return 1

    user = store.get_user_by_email(email)
    if user:
        say("This account exists. Its password and second factor will be replaced.")
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    say("\nAdd this to your authenticator app (Google Authenticator, Authy...):")
    say(f"  Secret key: {secret}")
    say(f"  Or link:    otpauth://totp/Studio:{quote(email)}?secret={secret}&issuer=Studio\n")
    code = ask("6-digit code shown by the app: ").strip()
    if not account_security._valid_code(secret, code):
        say("Wrong code; nothing was changed.")
        return 1

    if not user:
        user, _ = store.register_account(email, tenancy.hash_password(password), "Admin", "Admin")
    else:
        store.set_password(user["id"], tenancy.hash_password(password))  # also signs out old sessions
    store.put_totp(user["id"], account_security._vault(secret, user["id"]), True)
    say("Done. Sign in with this email, the password and a code from the app.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

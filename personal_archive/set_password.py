#!/usr/bin/env python3
import getpass

from archive_personal_common import make_hash, PASSWORD_FILE


def main():
    pw1 = input("New password: ")
    pw2 = input("Repeat password: ")
    if not pw1:
        raise SystemExit("Password can't be empty.")
    if pw1 != pw2:
        raise SystemExit("Passwords don't match.")

    PASSWORD_FILE.parent.mkdir(parents=True, exist_ok=True)
    PASSWORD_FILE.write_text(make_hash(pw1) + "\n")
    PASSWORD_FILE.chmod(0o600)
    print(f"Saved to {PASSWORD_FILE}")


if __name__ == "__main__":
    main()
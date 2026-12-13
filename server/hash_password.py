from getpass import getpass

from server.app import hash_password


if __name__ == "__main__":
    password = getpass("Portfolio password: ")
    confirmation = getpass("Confirm password: ")
    if not password or password != confirmation:
        raise SystemExit("Passwords do not match")
    print(hash_password(password))


from cryptography.fernet import Fernet

KEY = b"MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="


def main() -> int:
    fernet = Fernet(KEY)
    token = fernet.encrypt(b"backend receipt")
    print(fernet.decrypt(token).decode("utf-8"))
    return 0


main()

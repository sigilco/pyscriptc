"""str.encode and bytes.decode over ascii: round trips and the strict raises."""


def run() -> None:
    print("abc".encode("ascii").decode("ascii"))
    try:
        "héllo".encode("ascii")
    except UnicodeEncodeError as e:
        print(e)
    try:
        b"\xe9".decode("ascii")
    except UnicodeDecodeError as e2:
        print(e2)

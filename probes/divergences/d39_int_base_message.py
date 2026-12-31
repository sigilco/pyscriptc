try:
    print(int(b"1x", 10))
except ValueError as e:
    print(str(e))

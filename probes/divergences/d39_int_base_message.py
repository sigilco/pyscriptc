try:
    print(int("0", base=37))
    print("raise-miss")
except ValueError:
    print("raise-hit")

import re


def pick(m: re.Match[str] | None) -> str:
    if m is None:
        return "none"
    return m.group(0)


print(pick(re.search(r"(?m)^b", "a\nb")))
print(pick(re.search(r"(?i)ABC", "xxabc")))
print(pick(re.search(r"(?s)a.b", "a\nb")))
print(pick(re.search(r"(?im)^abc$", "xx\nABC\nyy")))
print(re.findall(r"(?m)^\w+", "one\ntwo"))
print(re.search(r"(?m)^b", "ab") is None)
try:
    print(pick(re.search(r"x(?i)y", "xY")))
except Exception:
    print("caught mid-pattern flags")
print(re.search(r"[(?m)]", "(") is not None)
print(re.search(r"\(\?m\)", "(?m)") is not None)

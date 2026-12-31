print(bool([]), bool({}))
print(not [], not {})
print(len([]), len({}))
print(str([]), str({}))
print(repr([]), repr({}))
print([], {})
print([] is [], [] is not [], {} is {}, {} is not {})  # noqa: F632
print([] is {}, [] is not {})  # noqa: F632

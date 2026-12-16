"""str.encode outside the lowered encodings is still a fence, so this workload is not timed."""


def clean(name: str) -> bytes:
    return name.encode("utf-16")

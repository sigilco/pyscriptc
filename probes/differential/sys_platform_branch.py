import sys

if sys.platform == "win32":
    print("windows")
elif sys.platform.startswith("linux"):
    print("linux")
else:
    print("other")

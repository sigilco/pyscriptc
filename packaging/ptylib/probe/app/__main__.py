import sys

from ptylib import Screen, Stream

screen = Screen(80, 24)
stream = Stream(screen)
stream.feed("sam\nis \x1b[1;32mfoo\x1b[0m\n")
for line in screen.display:
    print(line)
print("cursor:", screen.cursor.y, screen.cursor.x)

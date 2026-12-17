# Issue #2059: `xs[a:b] = [v] * k` lowers as a direct fill instead of
# materializing the multiply. The probe runs on the pinned CPython oracle
# and on the compiled program: stdout, stderr and the exit code must match
# byte for byte. The payloads cover grow, shrink, zero and negative counts,
# both operand orders, open bounds, str elements, insert at an empty slice
# and a count with side effects (the binop evaluation order is observable).

xs: list[int] = [1, 2, 3, 4, 5, 6, 7, 8]
xs[2:4] = [9] * 3
print(xs)
xs = [1, 2, 3, 4, 5, 6, 7, 8]
xs[2:6] = [0] * 2
print(xs)
xs = [1, 2, 3]
xs[1:2] = [7] * 0
print(xs)
xs = [1, 2, 3]
xs[1:2] = [7] * -2
print(xs)
xs = [1, 2, 3, 4]
xs[1:3] = 2 * [8]
print(xs)
xs = [1, 2, 3]
xs[:2] = [5] * 4
print(xs)
xs = [1, 2, 3]
xs[1:] = [6] * 1
print(xs)
xs = [1, 2, 3]
xs[:] = [0] * 3
print(xs)
ss: list[str] = ["a", "b", "c"]
ss[0:2] = ["xy"] * 2
print(ss)
xs = [1, 2, 3]
xs[0:0] = [4] * 2
print(xs)
big: list[int] = [0] * 100
big[10:20] = [1] * 10
print(len(big), big[9], big[10], big[19], big[20])

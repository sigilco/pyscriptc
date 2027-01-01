def probe_main() -> None:
    xs = [1, 2, 3]
    it = iter(xs)
    for _ in it:
        pass
    xs.append(4)
    print(list(it))

    xs = [1]
    it = iter(xs)
    print(next(it))
    xs.append(2)
    print(list(it))

    xs = [1]
    it = iter(xs)
    print(next(it))
    try:
        next(it)
    except StopIteration:
        print("stop")
    xs.append(2)
    print(list(it))

    xs = [1]
    it = iter(xs)
    print(next(it))
    print(next(it, 9))
    xs.append(2)
    print(list(it))

    xs = [1, 2]
    it = iter(xs)
    for x in it:
        print(x)
        break
    xs.append(3)
    print(list(it))

    xs = [1]
    it = iter(xs)
    print(list(it))
    xs.append(2)
    print(list(it))

    xs = [1, 2]
    it = iter(xs)
    for x in it:
        if x == 99:
            break
    else:
        print("else")
    xs.append(3)
    print(list(it))

    xs = [1, 2]
    it = iter(xs)
    print([x for x in it])
    xs.append(3)
    print(list(it))


probe_main()

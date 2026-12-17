"""The PoC caller: exercises every island crossing shape across the component
boundary and prints a verdict line per check, plus a per-call cost number."""
import time
from wit import guest
from wit.imports.pyscriptc.island_v0_1 import ops, types
from componentize_py_types import Err

FAILURES = []


def check(label, cond):
    print(("PASS" if cond else "FAIL") + ": " + label)
    if not cond:
        FAILURES.append(label)


SOURCE = '''
def risky(x):
    y = [x, "tag"]
    if x < 0:
        raise ValueError("negative value")
    return len(y) + x


def echo_dict():
    return {"a": 1, "b": "two"}


class Counter:
    def __init__(self):
        self.n = 41


def make_counter():
    return Counter()


def kw(a, b=10):
    return a + b
'''


@guest
class Caller:
  def run(self):
      # probe matrix: what crosses at all
      try:
        check("ping scalar", ops.ping(41) == 42)
      except Exception as e:
        check("ping scalar raised: %s" % type(e).__name__, False)
      try:
        check("probe-list", ops.probe_list([1, 2, 3]) == 6)
      except Exception as e:
        check("probe-list raised: %s" % type(e).__name__, False)
      try:
        check("probe-tuple", ops.probe_tuple(("ab", 5)) == 7)
      except Exception as e:
        check("probe-tuple raised: %s" % type(e).__name__, False)
      try:
        check("probe-variant", ops.probe_variant(types.Value_Int(5)) == 105)
      except Exception as e:
        check("probe-variant raised: %s" % type(e).__name__, False)

      try:
        rv = ops.probe_retvar(5)
        check("probe-retvar", isinstance(rv, types.Value_Int) and rv.value == 10)
      except Exception as e:
        check("probe-retvar raised: %s" % type(e).__name__, False)
      try:
        check("probe-varlist", ops.probe_varlist([types.Value_Int(1), types.Value_Int(2)]) == 3)
      except Exception as e:
        check("probe-varlist raised: %s" % type(e).__name__, False)
      try:
        check("probe-resint", ops.probe_resint(5) == 12)
      except Exception as e:
        check("probe-resint raised: %s" % type(e).__name__, False)
      try:
        rv = ops.probe_resvar(5)
        check("probe-resvar", isinstance(rv, types.Value_Int) and rv.value == 15)
      except Exception as e:
        check("probe-resvar raised: %s" % type(e).__name__, False)

      # 1. exec-module: untyped source crosses as text, runs inside the island
      try:
        ops.exec_module("testmod", SOURCE)
        check("exec-module", True)
      except Err as e:
        check("exec-module raised Err: %s" % e, False)
        return

      # 6. dict result crosses as a resource handle; item reads work across
      v = ops.call("testmod", "echo_dict", [], [])
      if isinstance(v, types.Value_Obj):
        obj = v.value
        item = ops.getitem(obj, types.Value_Text("b"))
        check("dict handle getitem -> 'two'", isinstance(item, types.Value_Text) and item.value == "two")
        s = ops.repr_str(obj)
        check("dict handle repr-str", "a" in s and "two" in s)
      else:
        check("dict result is a handle", False)


      # 2. scalar in, scalar out
      v = ops.call("testmod", "risky", [types.Value_Int(5)], [])
      check("scalar call risky(5) -> 7", isinstance(v, types.Value_Int) and v.value == 7)

      # 3. exception crossing: ValueError raised in the island arrives as typed error
      try:
        ops.call("testmod", "risky", [types.Value_Int(-5)], [])
        check("exception crossing", False)
      except Err as e:
        info = e.value
        check("exception crossing ValueError/negative value",
              info.class_name == "ValueError" and info.message == "negative value")

      # 4. kwargs
      v = ops.call("testmod", "kw", [types.Value_Int(1)], [("b", types.Value_Int(20))])
      check("kwargs kw(1, b=20) -> 21", isinstance(v, types.Value_Int) and v.value == 21)

      # 5. list of scalars by value
      v = ops.call("testmod", "risky", [types.Value_Int(3)], [])
      check("list-copy semantics intact", isinstance(v, types.Value_Int) and v.value == 5)

      # 7. instance attribute reads across the boundary
      v = ops.call("testmod", "make_counter", [], [])
      if isinstance(v, types.Value_Obj):
        obj = v.value
        attr = ops.getattr(obj, "n")
        check("instance getattr n -> 41", isinstance(attr, types.Value_Int) and attr.value == 41)
      else:
        check("instance result is a handle", False)

      # 8. per-call cost: scalar round trip across the component boundary
      N = 2000
      ops.call("testmod", "kw", [types.Value_Int(1)], [])  # warm
      t0 = time.time()
      for _ in range(N):
        ops.call("testmod", "kw", [types.Value_Int(1)], [])
      t1 = time.time()
      per = (t1 - t0) / N * 1e6
      print("per-crossing: %.1f us over %d calls (python-to-python both sides)" % (per, N))

      print("VERDICT: %s" % ("ALL PASS" if not FAILURES else "FAILURES: %s" % FAILURES))

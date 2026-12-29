# SPDX-License-Identifier: Apache-2.0
# math pair rows: modf and frexp keep the CPython tuple shape, including
# integer widening, destructuring and element reads of the two runtime halves.
import math

frac, whole = math.modf(3)
print(frac, whole)
mantissa, exponent = math.frexp(12)
print(mantissa, exponent)
print(math.modf(1)[0], math.modf(1)[1])
print(math.frexp(-32)[0], math.frexp(-32)[1])
print(math.modf(-0.0)[0], math.modf(-0.0)[1])

# SPDX-License-Identifier: Apache-2.0
# The fixed scalar math rows: floor, ceil and trunc keep int inputs exact,
# while isnan, isinf and isfinite lower through the emitter intrinsics.
import math

print(math.floor(2.7), math.floor(-2.1), math.ceil(2.1), math.ceil(-2.9))
print(math.trunc(2.9), math.trunc(-2.9), math.floor(0.0), math.ceil(-0.0))
print(math.floor(3), math.trunc(3), math.ceil(3))
print(math.floor(-3), math.trunc(-3), math.ceil(-3))
print(math.floor(2**60 + 1), math.trunc(2**60 + 1), math.ceil(2**60 + 1))
print(math.floor(-(2**60 + 1)), math.trunc(-(2**60 + 1)), math.ceil(-(2**60 + 1)))
print(math.isnan(math.nan), math.isnan(0.5), math.isnan(math.inf))
print(math.isinf(math.inf), math.isinf(-math.inf), math.isinf(math.nan), math.isinf(0.5))
print(math.isfinite(0.5), math.isfinite(math.inf), math.isfinite(math.nan), math.isfinite(-1.0))
print(math.isnan(1), math.isinf(1), math.isfinite(1))
print(math.isnan(2**60 + 1), math.isinf(2**60 + 1), math.isfinite(2**60 + 1))

%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

%cls.Point = type { i64 }
@ps.str.0 = private unnamed_addr constant [10 x i8] c"\FF\FF\FF\FF\01\00\00\80a\00", align 8

declare ptr @ps_alloc(i64)
declare ptr @ps_seq_new(i64, i64)
declare i64 @ps_seq_len(ptr)
declare void @ps_seq_get(ptr, i64, ptr)
declare void @ps_seq_set(ptr, i64, ptr)
declare i32 @ps_seq_has_i64(ptr, i64)
declare i32 @ps_seq_has_f64(ptr, double)
declare i32 @ps_seq_has_buf(ptr, i64, ptr)
declare void @ps_str_get(i64, ptr, i64, ptr)
declare i64 @ps_buf_at(i64, ptr, i64)
declare void @ps_buf_slice(i64, ptr, i64, i64, i64, i64, i64, ptr)
declare i64 @ps_buf_find_from(i64, ptr, i64, ptr, i64)
declare i64 @ps_buf_rfind(i64, ptr, i64, ptr)
declare i64 @ps_buf_rindex(i64, ptr, i64, ptr)
declare i64 @ps_buf_index(i64, ptr, i64, ptr)
declare i64 @ps_buf_count(i64, ptr, i64, ptr)
declare i32 @ps_buf_isalpha(i64, ptr)
declare i32 @ps_buf_isalnum(i64, ptr)
declare i32 @ps_buf_isspace(i64, ptr)
declare i32 @ps_buf_isupper(i64, ptr)
declare i32 @ps_buf_islower(i64, ptr)
declare void @ps_buf_upper(i64, ptr, ptr)
declare void @ps_buf_lower(i64, ptr, ptr)
declare void @ps_buf_partition(i64, ptr, i64, ptr, i64, ptr)
declare void @ps_buf_strip(i64, ptr, i64, ptr)
declare ptr @ps_buf_splitlines(i64, ptr, i64)
declare void @ps_buf_zfill(i64, ptr, i64, ptr)
declare void @ps_buf_justify(i64, ptr, i64, i64, ptr, i64, ptr)
declare void @ps_str_strip(i64, ptr, ptr)
declare void @ps_str_lstrip(i64, ptr, ptr)
declare void @ps_str_rstrip(i64, ptr, ptr)
declare i32 @ps_str_startswith(i64, ptr, i64, ptr)
declare i32 @ps_str_endswith(i64, ptr, i64, ptr)
declare i64 @ps_str_find(i64, ptr, i64, ptr)
declare i64 @ps_str_find_from(i64, ptr, i64, ptr, i64)
declare i32 @ps_str_cmp(i64, ptr, i64, ptr)
declare void @ps_str_upper(i64, ptr, ptr)
declare void @ps_str_lower(i64, ptr, ptr)
declare void @ps_str_replace(i64, ptr, i64, ptr, i64, ptr, ptr)
declare i64 @ps_float_to_int(double)
declare double @ps_math_sqrt(double)
declare double @ps_math_fabs(double)
declare double @ps_math_sin(double)
declare double @ps_math_cos(double)
declare double @ps_math_tan(double)
declare double @ps_math_exp(double)
declare double @ps_math_log(double)
declare double @ps_math_log2(double)
declare double @ps_math_log10(double)
declare double @ps_math_hypot(double, double)
declare double @ps_math_pow(double, double)
declare double @ps_math_atan2(double, double)
declare i64 @ps_math_floor(double)
declare i64 @ps_math_ceil(double)
declare i64 @ps_math_trunc(double)
declare double @ps_math_asin(double)
declare double @ps_math_acos(double)
declare double @ps_math_atan(double)
declare double @ps_math_sinh(double)
declare double @ps_math_cosh(double)
declare double @ps_math_tanh(double)
declare double @ps_math_asinh(double)
declare double @ps_math_acosh(double)
declare double @ps_math_atanh(double)
declare double @ps_math_degrees(double)
declare double @ps_math_radians(double)
declare double @ps_math_fmod(double, double)
declare i64 @ps_math_factorial(i64)
declare i64 @ps_math_lcm(i64, i64)
declare i64 @ps_math_comb(i64, i64)
declare i64 @ps_math_perm(i64, i64)
declare i64 @ps_math_isqrt(i64)
declare double @ps_math_copysign(double, double)
declare double @ps_math_cbrt(double)
declare double @ps_math_erf(double)
declare double @ps_math_erfc(double)
declare double @ps_math_gamma(double)
declare double @ps_math_lgamma(double)
declare void @ps_str_counts(i64, ptr, ptr, ptr)

define void @call_callees() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i64
  %t3 = alloca i64
  %t4 = alloca i64
  %t5 = alloca %ps.buf
  %t6 = alloca ptr
  %t7 = alloca i32
  %t8 = load ptr, ptr %t1
  %t9 = call i64 @ps_seq_len(ptr %t8)
  store i64 %t9, ptr %t2
  %t10 = call i64 @helper(i64 1)
  store i64 %t10, ptr %t3
  %t11 = call double @ps_math_sqrt(double 0x4000000000000000)
  store i64 %t11, ptr %t4
  %t12 = insertvalue %ps.str poison, i64 1, 0
  %t13 = insertvalue %ps.str %t12, ptr getelementptr inbounds ([10 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t14 = insertvalue %ps.str %t13, i64 1, 2
  %t15 = insertvalue %ps.str %t14, i32 1, 3
  %t16 = extractvalue %ps.str %t15, 0
  %t17 = extractvalue %ps.str %t15, 1
  %t18 = alloca %ps.str
  call void @ps_str_upper(i64 %t16, ptr %t17, ptr %t18)
  %t21 = load i64, ptr %t18
  %t22 = getelementptr %ps.str, ptr %t18, i32 0, i32 1
  %t23 = load ptr, ptr %t22
  %t19 = getelementptr %ps.str, ptr %t18, i32 0, i32 2
  %t20 = getelementptr %ps.str, ptr %t18, i32 0, i32 3
  call void @ps_str_counts(i64 %t21, ptr %t23, ptr %t19, ptr %t20)
  %t24 = load %ps.str, ptr %t18
  %t25 = extractvalue %ps.str %t24, 0
  %t26 = extractvalue %ps.str %t24, 1
  %t27 = getelementptr %ps.buf, ptr %t5, i32 0, i32 0
  store i64 %t25, ptr %t27
  %t28 = getelementptr %ps.buf, ptr %t5, i32 0, i32 1
  store ptr %t26, ptr %t28
  %t29 = getelementptr %cls.Point, ptr null, i64 1
  %t30 = ptrtoint ptr %t29 to i64
  %t31 = call ptr @ps_alloc(i64 %t30)
  store ptr %t31, ptr %t6
  ret void
}

define i64 @helper(i64 %pv_x) {
entry:
  %t1 = alloca i64
  %t2 = alloca i64
  %t3 = alloca i32
  store i64 %pv_x, ptr %t1
  ret i64 0
}

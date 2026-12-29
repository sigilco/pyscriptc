%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

%cls.Point = type { i64, i64 }
@ps.str.0 = private unnamed_addr constant [10 x i8] c"\FF\FF\FF\FF\01\00\00\80a\00", align 8

declare ptr @ps_alloc(i64)
declare ptr @ps_seq_new(i64, i64)
declare i64 @ps_seq_len(ptr)
declare void @ps_seq_get(ptr, i64, ptr)
declare void @ps_seq_index_error() noreturn
declare void @ps_seq_set(ptr, i64, ptr)
declare void @ps_seq_set_str(ptr, i64, ptr)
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
declare i64 @ps_buf_isalpha(i64, ptr)
declare i64 @ps_buf_isalnum(i64, ptr)
declare i64 @ps_buf_isspace(i64, ptr)
declare i64 @ps_buf_isupper(i64, ptr)
declare i64 @ps_buf_islower(i64, ptr)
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
declare void @ps_rt_str_release(ptr)

define void @call_callees() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i64
  %t3 = alloca i64
  %t4 = alloca i64
  %t5 = alloca %ps.buf
  %t6 = getelementptr %ps.buf, ptr %t5, i32 0, i32 0
  store i64 0, ptr %t6
  %t7 = getelementptr %ps.buf, ptr %t5, i32 0, i32 1
  store ptr null, ptr %t7
  %t8 = alloca ptr
  %t9 = alloca i32
  %t10 = load ptr, ptr %t1
  %t11 = call i64 @ps_seq_len(ptr %t10)
  store i64 %t11, ptr %t2
  %t12 = call i64 @helper(i64 1)
  store i64 %t12, ptr %t3
  %t13 = call double @ps_math_sqrt(double 0x4000000000000000)
  store i64 %t13, ptr %t4
  %t14 = insertvalue %ps.str poison, i64 1, 0
  %t15 = insertvalue %ps.str %t14, ptr getelementptr inbounds ([10 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t16 = insertvalue %ps.str %t15, i64 1, 2
  %t17 = insertvalue %ps.str %t16, i32 1, 3
  %t18 = extractvalue %ps.str %t17, 0
  %t19 = extractvalue %ps.str %t17, 1
  %t20 = alloca %ps.str
  call void @ps_str_upper(i64 %t18, ptr %t19, ptr %t20)
  %t23 = load i64, ptr %t20
  %t24 = getelementptr %ps.str, ptr %t20, i32 0, i32 1
  %t25 = load ptr, ptr %t24
  %t21 = getelementptr %ps.str, ptr %t20, i32 0, i32 2
  %t22 = getelementptr %ps.str, ptr %t20, i32 0, i32 3
  call void @ps_str_counts(i64 %t23, ptr %t25, ptr %t21, ptr %t22)
  %t26 = load %ps.str, ptr %t20
  %t27 = extractvalue %ps.str %t26, 0
  %t28 = extractvalue %ps.str %t26, 1
  %t29 = getelementptr %ps.buf, ptr %t5, i32 0, i32 0
  %t30 = getelementptr %ps.buf, ptr %t5, i32 0, i32 1
  %t31 = load ptr, ptr %t30
  store i64 %t27, ptr %t29
  store ptr %t28, ptr %t30
  call void @ps_rt_str_release(ptr %t31)
  %t32 = getelementptr %cls.Point, ptr null, i64 1
  %t33 = ptrtoint ptr %t32 to i64
  %t34 = call ptr @ps_alloc(i64 %t33)
  store i64 68719476737, ptr %t34
  store ptr %t34, ptr %t8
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

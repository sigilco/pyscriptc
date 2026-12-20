%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

@ps.str.0 = private unnamed_addr constant [11 x i8] c"\FF\FF\FF\FF\01\00\00\80hi\00", align 8
@ps.str.1 = private unnamed_addr constant [11 x i8] c"\FF\FF\FF\FF\08\00\00\80ab\00", align 8

declare void @ps_rt_str_release(ptr)

define void @const_types() {
entry:
  %t1 = alloca i64
  %t2 = alloca i1
  %t3 = alloca double
  %t4 = alloca %ps.buf
  %t5 = getelementptr %ps.buf, ptr %t4, i32 0, i32 0
  store i64 0, ptr %t5
  %t6 = getelementptr %ps.buf, ptr %t4, i32 0, i32 1
  store ptr null, ptr %t6
  %t7 = alloca %ps.buf
  %t8 = getelementptr %ps.buf, ptr %t7, i32 0, i32 0
  store i64 0, ptr %t8
  %t9 = getelementptr %ps.buf, ptr %t7, i32 0, i32 1
  store ptr null, ptr %t9
  %t10 = alloca i32
  store i64 7, ptr %t1
  store i1 true, ptr %t2
  store double 0x3FF8000000000000, ptr %t3
  %t11 = insertvalue %ps.str poison, i64 2, 0
  %t12 = insertvalue %ps.str %t11, ptr getelementptr inbounds ([11 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t13 = insertvalue %ps.str %t12, i64 2, 2
  %t14 = insertvalue %ps.str %t13, i32 1, 3
  %t15 = extractvalue %ps.str %t14, 0
  %t16 = extractvalue %ps.str %t14, 1
  %t17 = getelementptr %ps.buf, ptr %t4, i32 0, i32 0
  %t18 = getelementptr %ps.buf, ptr %t4, i32 0, i32 1
  %t19 = load ptr, ptr %t18
  store i64 %t15, ptr %t17
  store ptr %t16, ptr %t18
  call void @ps_rt_str_release(ptr %t19)
  %t20 = insertvalue %ps.str poison, i64 2, 0
  %t21 = insertvalue %ps.str %t20, ptr getelementptr inbounds ([11 x i8], ptr @ps.str.1, i64 0, i64 8), 1
  %t22 = insertvalue %ps.str %t21, i64 2, 2
  %t23 = insertvalue %ps.str %t22, i32 1, 3
  %t24 = extractvalue %ps.str %t23, 0
  %t25 = extractvalue %ps.str %t23, 1
  %t26 = getelementptr %ps.buf, ptr %t7, i32 0, i32 0
  %t27 = getelementptr %ps.buf, ptr %t7, i32 0, i32 1
  %t28 = load ptr, ptr %t27
  store i64 %t24, ptr %t26
  store ptr %t25, ptr %t27
  call void @ps_rt_str_release(ptr %t28)
  ret void
}

%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

@ps.str.0 = private unnamed_addr constant [10 x i8] c"\FF\FF\FF\FF\01\00\00\80k\00", align 8

declare ptr @ps_map_new(i32, i64, i64, i64)
declare i64 @ps_map_len(ptr)
declare void @ps_map_put(ptr, ptr, ptr)
declare void @ps_map_put_owning(ptr, ptr, ptr)
declare void @ps_map_get(ptr, ptr, ptr)
declare i32 @ps_map_has(ptr, ptr)
declare ptr @ps_tuple_key_new(i64, ptr)
declare ptr @ps_tuple_key_data(ptr)
declare void @ps_rt_str_retain(ptr)
declare void @ps_rt_str_release(ptr)

define void @dict_expr() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i32
  %t3 = insertvalue %ps.str poison, i64 1, 0
  %t4 = insertvalue %ps.str %t3, ptr getelementptr inbounds ([10 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t5 = insertvalue %ps.str %t4, i64 1, 2
  %t6 = insertvalue %ps.str %t5, i32 1, 3
  %t7 = call ptr @ps_map_new(i32 2, i64 16, i64 8, i64 1)
  %t8 = extractvalue %ps.str %t6, 1
  call void @ps_rt_str_retain(ptr %t8)
  %t9 = alloca %ps.buf
  %t10 = extractvalue %ps.str %t6, 0
  %t11 = extractvalue %ps.str %t6, 1
  %t12 = getelementptr %ps.buf, ptr %t9, i32 0, i32 0
  store i64 %t10, ptr %t12
  %t13 = getelementptr %ps.buf, ptr %t9, i32 0, i32 1
  store ptr %t11, ptr %t13
  %t14 = alloca i64
  store i64 1, ptr %t14
  call void @ps_map_put_owning(ptr %t7, ptr %t9, ptr %t14)
  %t15 = extractvalue %ps.str %t6, 1
  call void @ps_rt_str_release(ptr %t15)
  store ptr %t7, ptr %t1
  ret void
}

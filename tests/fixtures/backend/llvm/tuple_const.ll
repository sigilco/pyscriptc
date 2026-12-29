%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

%cls.tuple_2_int_int = type { i64, i64, i64 }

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

define void @tuple_const_expr() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i32
  %t3 = getelementptr %cls.tuple_2_int_int, ptr null, i64 1
  %t4 = ptrtoint ptr %t3 to i64
  %t5 = call ptr @ps_alloc(i64 %t4)
  store i64 68719476737, ptr %t5
  %t6 = getelementptr %cls.tuple_2_int_int, ptr %t5, i32 0, i32 1
  store i64 1, ptr %t6
  %t7 = getelementptr %cls.tuple_2_int_int, ptr %t5, i32 0, i32 2
  store i64 2, ptr %t7
  %t8 = getelementptr %cls.tuple_2_int_int, ptr null, i64 1
  %t9 = ptrtoint ptr %t8 to i64
  %t10 = call ptr @ps_alloc(i64 %t9)
  store i64 68719476737, ptr %t10
  %t11 = getelementptr %cls.tuple_2_int_int, ptr %t10, i32 0, i32 1
  store i64 3, ptr %t11
  %t12 = getelementptr %cls.tuple_2_int_int, ptr %t10, i32 0, i32 2
  store i64 4, ptr %t12
  %t13 = call ptr @ps_seq_new(i64 8, i64 2)
  %t14 = alloca ptr
  store ptr %t5, ptr %t14
  call void @ps_seq_set(ptr %t13, i64 0, ptr %t14)
  %t15 = alloca ptr
  store ptr %t10, ptr %t15
  call void @ps_seq_set(ptr %t13, i64 1, ptr %t15)
  store ptr %t13, ptr %t1
  ret void
}

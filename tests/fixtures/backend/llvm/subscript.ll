%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

declare ptr @ps_seq_new(i64, i64)
declare i64 @ps_seq_len(ptr)
declare void @ps_seq_get(ptr, i64, ptr)
declare void @ps_seq_index_error() noreturn
declare void @ps_seq_set(ptr, i64, ptr)
declare void @ps_seq_set_str(ptr, i64, ptr)
declare i32 @ps_seq_has_i64(ptr, i64)
declare i32 @ps_seq_has_f64(ptr, double)
declare i32 @ps_seq_has_buf(ptr, i64, ptr)

define void @subscript_expr() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i64
  %t3 = alloca i32
  %t4 = load ptr, ptr %t1
  %t5 = getelementptr i8, ptr %t4, i64 8
  %t6 = load i64, ptr %t5
  %t7 = icmp slt i64 0, 0
  %t8 = select i1 %t7, i64 %t6, i64 0
  %t9 = add i64 0, %t8
  %t10 = icmp ult i64 %t9, %t6
  br i1 %t10, label %L2.seq.index.ok, label %L1.seq.index.bad
L1.seq.index.bad:
  call void @ps_seq_index_error() noreturn
  unreachable
L2.seq.index.ok:
  %t11 = getelementptr i8, ptr %t4, i64 24
  %t12 = load ptr, ptr %t11
  %t13 = getelementptr i64, ptr %t12, i64 %t9
  %t14 = load i64, ptr %t13
  store i64 %t14, ptr %t2
  ret void
}

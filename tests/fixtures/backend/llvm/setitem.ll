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
declare void @ps_seq_index_invalidate(ptr)

define void @setitem_stmt() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i32
  %t3 = load ptr, ptr %t1
  %t4 = getelementptr i8, ptr %t3, i64 8
  %t5 = load i64, ptr %t4
  %t6 = icmp slt i64 0, 0
  %t7 = select i1 %t6, i64 %t5, i64 0
  %t8 = add i64 0, %t7
  %t9 = icmp ult i64 %t8, %t5
  br i1 %t9, label %L2.seq.set.ok, label %L1.seq.set.bad
L1.seq.set.bad:
  call void @ps_seq_index_error() noreturn
  unreachable
L2.seq.set.ok:
  %t10 = getelementptr i8, ptr %t3, i64 24
  %t11 = load ptr, ptr %t10
  %t12 = getelementptr i64, ptr %t11, i64 %t8
  store i64 1, ptr %t12
  %t13 = getelementptr i8, ptr %t3, i64 40
  %t14 = load ptr, ptr %t13
  %t15 = icmp ne ptr %t14, null
  br i1 %t15, label %L3.seq.set.invalidate, label %L4.seq.set.done
L3.seq.set.invalidate:
  call void @ps_seq_index_invalidate(ptr %t3)
  br label %L4.seq.set.done
L4.seq.set.done:
  ret void
}

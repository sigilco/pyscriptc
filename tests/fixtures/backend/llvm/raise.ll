%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

@ps.str.0 = private unnamed_addr constant [12 x i8] c"\FF\FF\FF\FF\01\00\00\80bad\00", align 8

declare i32 @ps_try_call(ptr, ptr, ptr)
declare void @ps_raise(i32) noreturn
declare void @ps_raise_code(i32) noreturn
declare void @ps_raise_msg(i32, i64, ptr) noreturn
declare void @ps_reraise() noreturn
declare i32 @ps_exc_code()
declare i32 @ps_exc_isa(i32, i32)

define void @raise_stmt() {
entry:
  %t1 = alloca i32
  %t2 = insertvalue %ps.str poison, i64 3, 0
  %t3 = insertvalue %ps.str %t2, ptr getelementptr inbounds ([12 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t4 = insertvalue %ps.str %t3, i64 3, 2
  %t5 = insertvalue %ps.str %t4, i32 1, 3
  %t6 = extractvalue %ps.str %t5, 0
  %t7 = extractvalue %ps.str %t5, 1
  call void @ps_raise_msg(i32 51, i64 %t6, ptr %t7) noreturn
  unreachable
}

%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

@ps.str.0 = private unnamed_addr constant [13 x i8] c"\FF\FF\FF\FF\01\00\00\80boom\00", align 8

declare i32 @ps_try_call(ptr, ptr, ptr)
declare void @ps_raise(i32) noreturn
declare void @ps_raise_code(i32) noreturn
declare void @ps_raise_msg(i32, i64, ptr) noreturn
declare void @ps_reraise() noreturn
declare i32 @ps_exc_code()
declare i32 @ps_exc_isa(i32, i32)
declare ptr @ps_exc_make(i32, i64, ptr)

define void @excmake_value() {
entry:
  %t1 = alloca ptr
  %t2 = alloca i32
  %t3 = call ptr @ps_exc_make(i32 51, i64 0, ptr null)
  %t4 = insertvalue %ps.str poison, i64 4, 0
  %t5 = insertvalue %ps.str %t4, ptr getelementptr inbounds ([13 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t6 = insertvalue %ps.str %t5, i64 4, 2
  %t7 = insertvalue %ps.str %t6, i32 1, 3
  %t8 = extractvalue %ps.str %t7, 0
  %t9 = extractvalue %ps.str %t7, 1
  %t10 = call ptr @ps_exc_make(i32 51, i64 %t8, ptr %t9)
  store ptr %t10, ptr %t1
  ret void
}

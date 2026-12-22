%ps.str = type { i64, ptr, i64, i32 }
%ps.buf = type { i64, ptr }

%cls.MyError = type { i64 }
@ps.str.0 = private unnamed_addr constant [16 x i8] c"\FF\FF\FF\FF\01\00\00\80MyError\00", align 8

declare i32 @ps_try_call(ptr, ptr, ptr)
declare void @ps_raise(i32) noreturn
declare void @ps_raise_code(i32) noreturn
declare void @ps_raise_msg(i32, i64, ptr) noreturn
declare void @ps_reraise() noreturn
declare i32 @ps_exc_code()
declare i32 @ps_exc_isa(i32, i32)
declare void @ps_argv_init(i32, ptr)
declare void @ps_exc_register(i32, i32, ptr)
declare void @ps_layout_register(i32, i32, ptr, ptr)
declare void @ps_thread_join_nondaemon()

define void @raises_custom() {
entry:
  %t1 = alloca i32
  call void @ps_raise_code(i32 900) noreturn
  unreachable
}

define i32 @main(i32 %argc, ptr %argv) {
entry:
  call void @ps_argv_init(i32 %argc, ptr %argv)
  %t1 = insertvalue %ps.str poison, i64 7, 0
  %t2 = insertvalue %ps.str %t1, ptr getelementptr inbounds ([16 x i8], ptr @ps.str.0, i64 0, i64 8), 1
  %t3 = insertvalue %ps.str %t2, i64 7, 2
  %t4 = insertvalue %ps.str %t3, i32 1, 3
  %t5 = extractvalue %ps.str %t4, 0
  %t6 = extractvalue %ps.str %t4, 1
  call void @ps_exc_register(i32 900, i32 0, ptr %t6)
  call void @raises_custom()
  call void @ps_thread_join_nondaemon()
  ret i32 0
}

//%attributes = {"invisible":true,"preemptive":"capable"}
// _CaptureError — installed as a local ON ERR CALL handler to capture errors
// into a process variable without halting execution.
// The caller reads CLI_LastErrors immediately after restoring the previous handler.

var CLI_LastErrors : Collection

CLI_LastErrors:=Last errors

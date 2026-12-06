//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_statusChanged — receives status notifications on the main process.
//
// Called via CALL WORKER from MLLP_onStatus.
// Update your UI or supervisor state here.

#DECLARE($status : Object)

var $kind; $status_text : Text
$kind:=String($status.kind)
$status_text:=String($status.status)

Case of
	: ($kind="ready")
		// Listener is up; update UI.
	: ($kind="restarting")
		// CLI restarted; log the reason.
	: ($kind="failed")
		// Non-recoverable error; alert the operator.
		ALERT("MLLP error: "+String($status.error))
	: ($kind="stopped")
		// Clean shutdown.
	: ($kind="connected")
		// A remote MLLP system connected.
	: ($kind="disconnected")
		// Remote MLLP system disconnected.
End case

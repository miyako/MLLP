//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_onStatus — host callback for connection and lifecycle status events.
//
// $1 is a status object with at minimum:
//   kind      Text    "ready", "restarting", "failed", "stopped", or a connection event
//   status    Text    current agent status
//   address   Text    bound address (listen mode) or remote address (connect mode)
//   error     Text    non-empty on failure
//   restarts  Real    number of restarts so far
//   finished  Boolean true when the agent has stopped permanently

#DECLARE($status : Object)

MLLP_audit("onStatus"; String($status.kind)+": "+String($status.status); $status)

// Notify the main process so the UI or supervisor can react.
CALL WORKER("main"; "MLLP_statusChanged"; $status)

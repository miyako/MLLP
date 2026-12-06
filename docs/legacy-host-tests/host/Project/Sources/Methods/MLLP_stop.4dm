//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_stop — gracefully stops the MLLP listener.
//
// Sends "shutdown" to the CLI, closes stdin, and waits for the CLI to exit.
// Call from onExit or from a supervisor method.

var $shared : Object
var $server : cs.MLLPServer

$shared:=Storage.mllp
If ($shared=Null)
	return
End if

$server:=$shared.server
If ($server=Null)
	return
End if

$server.stop()

// Clear the shared reference.
Use (Storage.mllp)
	Storage.mllp.server:=Null
End use

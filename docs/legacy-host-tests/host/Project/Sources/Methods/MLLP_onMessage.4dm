//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_onMessage — host callback for inbound HL7 messages.
//
// $1 is the Protocol 1 "message" object from the CLI.
//
// This method demonstrates the persistence-before-ACK pattern:
//   1. Extract the HL7 payload and metadata.
//   2. Persist to the HL7_Messages table (or any durable store).
//   3. Only then call .ack() with "AA".
//   4. On any error, call .ack() with "AE".
//
// Threading: runs on MLLP.callbacks.<epoch>. Do not manipulate forms here.
// Use CALL WORKER or Use...End use to communicate with the main process.

#DECLARE($msg : Object)

var $server : cs.MLLPServer
var $id; $controlId; $messageType; $raw : Text
var $record : cs.HL7_Messages

$id:=String($msg.id)
$controlId:=String($msg.hl7.controlId)
$messageType:=String($msg.hl7.messageType)
$raw:=String($msg.hl7.raw)

// Guard: id and raw are required.
If (($id="") | ($raw=""))
	// Cannot ACK without an id; log and return.
	MLLP_audit("onMessage"; "missing id or raw in message event"; $msg)
	return
End if

// Persist the message before acknowledging.
// Replace this block with your actual persistence logic.
var $ok : Boolean
$ok:=MLLP_persist($id; $controlId; $messageType; $raw; $msg)

// Retrieve the server instance from shared storage to send the ACK.
// The host stores the server in a shared object at startup.
var $shared : Object
$shared:=Storage.mllp
If ($shared=Null)
	MLLP_audit("onMessage"; "no MLLP server in Storage"; $msg)
	return
End if

$server:=$shared.server
If ($server=Null)
	MLLP_audit("onMessage"; "MLLP server reference is null"; $msg)
	return
End if

If ($ok)
	$server.ack($id; "AA"; ""; "")
	MLLP_audit("onMessage"; "AA sent for "+$controlId; $msg)
Else
	// Persistence failed: send AE so the sender can retry.
	$server.ack($id; "AE"; "PERSIST_FAILED"; "Message could not be persisted")
	MLLP_audit("onMessage"; "AE sent for "+$controlId; $msg)
End if

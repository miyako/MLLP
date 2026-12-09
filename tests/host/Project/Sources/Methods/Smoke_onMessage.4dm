//%attributes = {"invisible":true}
// Smoke_onMessage — server callback: record the inbound message, then ACK it.
// Persistence-before-ACK: a real host persists first; the smoke acks directly.
// Runs on MLLP.callbacks.<epoch>.
#DECLARE($msg : Object)

var $server : cs.MLLP.MLLPServer

<>smokeMessageReceived:=True
<>smokeMessageId:=String($msg.id)
<>smokeMessageControlId:=String($msg.hl7.controlId)
$server:=<>smokeServer
If ($server#Null)
	$server.ack(String($msg.id); "AA"; ""; "")
End if

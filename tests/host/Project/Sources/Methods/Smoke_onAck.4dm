//%attributes = {"invisible":true}
// Smoke_onAck — client callback: record the remote ACK.
// Runs on MLLP.callbacks.<epoch>.
#DECLARE($msg : Object)

<>smokeAckReceived:=True
<>smokeAckCode:=String($msg.ackCode)
<>smokeAckControlId:=String($msg.controlId)

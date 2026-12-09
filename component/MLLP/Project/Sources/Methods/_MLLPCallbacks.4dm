//%attributes = {"invisible":true}
// Cooperative on purpose: this worker invokes host-supplied callback
// formulas, which may be interpreted code that cannot run preemptively.
// _MLLPCallbacks — receives forwarded events from _MLLPAgent and dispatches them
// to host-supplied formula callbacks.
//
// Worker name: "MLLP.callbacks.<baseEpoch>"
//
// This runs on a separate worker from _MLLPWorker so host callback code
// (which may access forms, records, or slow operations) never blocks the CLI pipe.
//
// Operations:
//   message  — inbound HL7 message from the CLI; call event.onMessage
//   status   — connection/lifecycle status; call event.onStatus
//   ack      — remote ACK received in connect mode; call event.onAck
//   error    — structured CLI error; call event.onError

#DECLARE($operation : Text; $baseEpoch : Text; $payload : Object)

var MLLP_Event : Object
var MLLP_Epoch : Text

Case of

	: ($operation="register")
		// Called once at startup to store the event callbacks for this epoch.
		MLLP_Event:=$payload
		MLLP_Epoch:=$baseEpoch

	: ($operation="message")
		If (MLLP_Event#Null)
			If (Value type(MLLP_Event.onMessage)=Is object)
				If (OB Instance of(MLLP_Event.onMessage; 4D.Function))
					MLLP_Event.onMessage.call(Null; $payload)
				End if
			End if
		End if

	: ($operation="status")
		If (MLLP_Event#Null)
			If (Value type(MLLP_Event.onStatus)=Is object)
				If (OB Instance of(MLLP_Event.onStatus; 4D.Function))
					MLLP_Event.onStatus.call(Null; $payload)
				End if
			End if
		End if

	: ($operation="ack")
		If (MLLP_Event#Null)
			If (Value type(MLLP_Event.onAck)=Is object)
				If (OB Instance of(MLLP_Event.onAck; 4D.Function))
					MLLP_Event.onAck.call(Null; $payload)
				End if
			End if
		End if

	: ($operation="error")
		If (MLLP_Event#Null)
			If (Value type(MLLP_Event.onError)=Is object)
				If (OB Instance of(MLLP_Event.onError; 4D.Function))
					MLLP_Event.onError.call(Null; $payload)
				End if
			End if
		End if

End case
